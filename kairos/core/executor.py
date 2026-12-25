"""交易执行器：把汇总后的目标仓位落实到账户上。

回测用 BacktestExecutor，操作虚拟账户；实盘用 LiveExecutor（还没写）。
执行器由环境创建，交给 Trade 持有。策略拿不到执行器，只能通过 Trade 提交目标仓位。
"""
import math
import numbers

from kairos.data import api


class BacktestExecutor:
    """回测执行器：核验目标仓位，然后让虚拟账户的仓位达到目标。

    目标仓位 targets 的格式是 {(exchange, market, symbol): 比例}。
    比例是该品种的目标金额占账户总权益的比例：正数做多，负数做空。
    targets 里没有出现的品种按 0 处理，也就是要平掉。

    Attributes:
        account: 虚拟账户（VirtualAccount）。
        leverage: 每个市场的杠杆倍数，{(exchange, market): L}。
        min_notional: 差值金额小于它的不下单。
    """

    def __init__(self, account, leverage=None, min_notional=10.0):
        """初始化回测执行器。

        Args:
            account: 虚拟账户。
            leverage: 每个市场的杠杆倍数，{(exchange, market): L}；没配置的市场
                按 1 倍。它同时说明支持哪些市场。
            min_notional: 差值金额小于它的不下单，默认 10 U。
        """
        self.account = account
        # 默认支持币安的 U 本位和现货，都是 1 倍
        self.leverage = leverage if leverage is not None else {
            ('binance', 'um'): 1.0,
            ('binance', 'spot'): 1.0,
        }
        self.min_notional = min_notional

    def _has_fill_price(self, key):
        """当前时刻 key 有没有成交价。

        本地没有这个品种的数据，或者没有以当前时刻开盘的 K 线时，返回 False。

        Args:
            key: 品种，(exchange, market, symbol)。

        Returns:
            bool: 能取到成交价时为 True。
        """
        exchange, market, symbol = key

        try:
            # 成交价是以当前时刻为开盘时间的那根 K 线的开盘价
            return api.get_open_at(
                symbol, self.account.interval, self.account.clock.now(),
                exchange, market) is not None
        except FileNotFoundError:
            # 本地没有这个品种的数据
            return False

    def validate(self, targets):
        """核验汇总后的目标仓位；不下单。

        结果分两类：

        - 硬错误（格式不对、比例不是有限数值、市场不支持、现货做空、资金不足）：
          说明策略或配置有问题。只要有一条，调用方就不应该执行，账户仓位保持原状。
        - 跳过的品种：当前时刻取不到成交价的币。它本次不交易、持仓保持原样，
          其余品种照常执行。单个币缺数据不应该让整个组合不换仓。

        Args:
            targets: 目标仓位，{(exchange, market, symbol): 比例}。

        Returns:
            tuple[list[tuple], list]: (硬错误, 跳过的品种)，每条是 (品种, 原因)。
                硬错误为空表示可以执行；资金不足是整体问题，品种位置为 None。
        """
        problems = []
        skipped = []

        # 先让账户补算到当前时刻，这样持仓是最新状态
        # （补算只处理资金费和停止交易，不下单）
        self.account.equity()

        # 需要的保证金倍数：Σ|比例| ÷ L，累加完再判断是否超过 1
        need = 0.0

        for key, fraction in targets.items():
            # 规则 1：key 必须是三个字符串
            if not (isinstance(key, tuple) and len(key) == 3
                    and all(isinstance(part, str) for part in key)):
                problems.append((key, '品种格式应为 (exchange, market, symbol)'))
                continue

            # symbol 用不到，用下划线占位
            exchange, market, _ = key

            # 规则 2：比例必须是有限数值。
            # bool 是 int 的子类，要单独排除；NaN 和 inf 不是有限数值
            if (isinstance(fraction, bool)
                    or not isinstance(fraction, numbers.Real)
                    or not math.isfinite(fraction)):
                problems.append((key, f'比例不是有限数值: {fraction!r}'))
                continue

            # 转成 float，后面统一按 float 计算
            fraction = float(fraction)

            # 规则 3：市场要有杠杆配置，没配置的市场不支持
            leverage = self.leverage.get((exchange, market))
            if leverage is None:
                problems.append((key, f'不支持的市场: {(exchange, market)}'))
                continue

            # 规则 4：现货不能做空
            if market == 'spot' and fraction < 0:
                problems.append((key, '现货不能做空'))
                continue

            # 规则 5：当前时刻取不到成交价：跳过这个币，不影响其他品种
            if not self._has_fill_price(key):
                skipped.append((key, '当前时刻取不到成交价，跳过本次交易'))
                continue

            # 这个品种占用的保证金倍数
            need += abs(fraction) / leverage

        # 目标里没有、但当前有持仓的品种要平掉，平仓同样需要成交价；
        # 取不到就保持原仓，不强行平仓
        for key in self.account.positions:
            if key not in targets and not self._has_fill_price(key):
                skipped.append((key, '要平仓但当前时刻取不到成交价，保持原仓'))

        # 规则 6：资金够不够。留一点浮点余量，避免刚好等于 1 时被误判
        if need > 1 + 1e-9:
            problems.append((None, f'资金不足：需要 {need:.2f} 倍权益'))

        return problems, skipped

    def execute(self, targets, skip=()):
        """让账户的仓位达到目标仓位。调用前应先核验（validate）。

        Args:
            targets: 目标仓位，{(exchange, market, symbol): 比例}。
            skip: 本次不处理的品种，即 validate 返回的跳过的品种；它们的持仓保持原样。

        Returns:
            None: 直接修改账户，不返回内容。
        """
        # 目标金额按执行前的权益计算
        equity = self.account.equity()

        # 要处理的品种：当前有持仓的，加上目标里出现的，去掉本次跳过的
        # 排序是为了每次运行的顺序一致
        keys = sorted((set(self.account.positions) | set(targets)) - set(skip))

        for key in keys:
            # 目标金额；目标里没有的品种按 0 处理，也就是要平掉
            target_value = targets.get(key, 0.0) * equity

            # 当前持仓金额
            current_value = self.account.position_value(key)

            # 差额：正数买入，负数卖出
            delta = target_value - current_value

            # 差额太小不下单
            if abs(delta) < self.min_notional:
                continue

            # 按金额下单，账户内部换算成数量
            self.account.order(key, delta)


class LiveExecutor:
    def __init__(self, clock):
        self.clock = clock

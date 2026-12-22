"""虚拟账户：模拟一个交易账户的现金和持仓。

记账约定：

    权益 = cash + Σ 数量 × 现价

买入时 cash 减少成交金额，卖出时增加；持仓只记数量，正数多头，负数空头。
现货和合约用同一套公式。杠杆只影响保证金占用，这里不模拟强平。

账户自己查价格（通过 kairos.data.api），时间来自传入的 clock。

每次对外方法被调用时，先补算上次调用到现在之间发生的事：资金费和停止交易。
"""
import pandas as pd

from kairos.data import api


class VirtualAccount:
    """虚拟账户：现金加一组持仓。

    Attributes:
        cash: 现金余额（USDT）。
        positions: 持仓，{key: 数量}，key 为 (exchange, market, symbol)。
        interval: 查 K 线用的粒度。
        fee_rate: 手续费率，按成交金额收取。
    """

    def __init__(self, initial_cash: float,
                 clock,
                 interval: str = '5m',
                 fee_rate: float = 0.0,
                 delist_grace: str = '1D'):
        """初始化虚拟账户。

        Args:
            initial_cash: 初始余额（USDT）。
            clock: 时钟对象，提供 now()。
            interval: 查 K 线用的粒度，默认 '5m'。
            fee_rate: 手续费率，默认 0。
            delist_grace: 多久没有新 K 线算停止交易，默认 '1D'。
        """
        self.cash = initial_cash
        self.clock = clock
        self.interval = interval
        self.fee_rate = fee_rate
        self.positions = {}                 # key -> 数量，正多负空
        self.events = []                    # 补算时发生的事，由调用方取走记录
        # 以下是从账户创建起累计的统计值，供回测报告读取；提交目标仓位不会改变它们。

        # 模拟成交笔数：每笔成功成交的非零金额订单计 1 笔，不是调仓轮数。
        # 一轮调仓可能成交多个品种；没有成交时不增加，也不计退市时的系统结算。
        self.order_count = 0

        # 双边累计成交额（USDT）：每笔买入和卖出都按成交金额的绝对值累加。
        # 例如先买入 100 U，再卖出 40 U，累计成交额是 140 U，用于计算换手率。
        self.traded_notional = 0.0

        # 累计交易手续费（USDT）：每次成交累加 |成交金额| × 手续费率。
        # 手续费已经从现金扣除，这里只记账，不会再扣一次，也不包含资金费。
        self.fees_paid = 0.0

        # U 本位资金费净支出（USDT）：支付记正，收到记负，不是各笔费用绝对值之和。
        # 例如支付 3 U、收到 5 U，净支出是 -2 U，表示账户净收到 2 U。
        self.funding_paid = 0.0
        self._last_update = clock.now()
        self._step = pd.Timedelta(interval)
        self._grace = pd.Timedelta(delist_grace)
        self._price_memo = {}               # (品种, 时刻) -> 成交价

    def _open_price(self, key: tuple[str, str, str]) -> float | None:
        """返回 key 在当前时刻的成交价；同一时刻同一品种只查一次。

        成交价是以当前时刻为开盘时间的那根 K 线的开盘价。一次再平衡里账户会
        多次用到同一个价格（权益、持仓金额、下单），记下来避免重复查询。

        Args:
            key: 品种，(exchange, market, symbol)。

        Returns:
            float | None: 成交价；没有这根 K 线时返回 None。

        Raises:
            FileNotFoundError: 本地没有这个品种的数据。
        """
        now = self.clock.now()
        memo_key = (key, now)

        if memo_key not in self._price_memo:
            exchange, market, symbol = key
            self._price_memo[memo_key] = api.get_open_at(
                symbol, self.interval, now, exchange, market)

        return self._price_memo[memo_key]

    def _fill_price(self, key: tuple[str, str, str]) -> float:
        """返回 key 的成交价：以当前时刻为开盘时间的那根 K 线的开盘价。

        Args:
            key: 品种，(exchange, market, symbol)。

        Returns:
            float: 成交价。

        Raises:
            ValueError: 没有这根 K 线。
            FileNotFoundError: 本地没有这个品种的数据。
        """
        now = self.clock.now()

        price = self._open_price(key)
        if price is None:
            raise ValueError(f'{key} 在 {now} 没有成交价')

        return price

    def _value_price(self, key: tuple[str, str, str]) -> float:
        """返回 key 用于估值的当前价格。

        先取成交价；没有以当前时刻开盘的 K 线时，取最近一根已收盘 K 线的
        收盘价，向前找的时间窗盖住停止交易的宽限期。

        Args:
            key: 品种，(exchange, market, symbol)。

        Returns:
            float: 当前价格。

        Raises:
            ValueError: 成交价和上一根的收盘价都取不到。
            FileNotFoundError: 本地没有这个品种的数据。
        """
        exchange, market, symbol = key
        now = self.clock.now()

        price = self._open_price(key)
        if price is None:
            # 没有以 now 开盘的 K 线：用最近一根已收盘 K 线的收盘价，
            # 向前找的时间窗要盖住停止交易的宽限期
            price = api.get_close_at(symbol, self.interval, now, exchange, market,
                                     lookback=self._grace + self._step)
        if price is None:
            raise ValueError(f'{key} 在 {now} 没有价格')

        return price

    def position_value(self, key: tuple[str, str, str]) -> float:
        """返回 key 当前持仓的金额（数量 × 当前价格）；没有持仓返回 0。

        Args:
            key: 品种，(exchange, market, symbol)。

        Returns:
            float: 持仓金额（USDT）。
        """
        self._catch_up()

        qty = self.positions.get(key, 0)
        if qty == 0:
            return 0.0

        return qty * self._value_price(key)

    def equity(self) -> float:
        """返回账户权益：cash + Σ 数量 × 当前价格。

        Returns:
            float: 账户权益（USDT）。
        """
        self._catch_up()

        total = self.cash

        for key, qty in self.positions.items():
            total += qty * self._value_price(key)

        return total

    def order(self, key: tuple[str, str, str], usdt_amount: float) -> None:
        """按金额下单：正数买入，负数卖出。

        成交价取以当前时刻为开盘时间的那根 K 线的开盘价，金额按这个价格
        换算成数量。买入时 cash 减少成交金额，卖出时增加，另扣手续费。

        Args:
            key: 品种，(exchange, market, symbol)。
            usdt_amount: 成交金额（USDT），正数买入，负数卖出；为 0 时不做任何事。

        Returns:
            None: 直接修改账户状态，不返回内容。

        Raises:
            ValueError: 没有成交价，或现货卖出后持仓为负。
            FileNotFoundError: 本地没有这个品种的数据。
        """
        self._catch_up()

        if usdt_amount == 0:
            return

        exchange, market, symbol = key
        price = self._fill_price(key)

        current_qty = self.positions.get(key, 0)
        new_qty = current_qty + usdt_amount / price

        # 卖光时 (数量 × 价格) ÷ 价格 可能不精确等于原数量，剩下极小的残渣，当作已卖光
        if current_qty != 0 and abs(new_qty) <= abs(current_qty) * 1e-12:
            new_qty = 0

        # 现货账户不能做空
        if market == 'spot' and new_qty < 0:
            raise ValueError(f'现货不能做空: {key}')

        # 买入时 cash 减少，卖出时增加
        self.cash -= usdt_amount
        # 手续费按成交金额收，多空一样
        fee = abs(usdt_amount) * self.fee_rate
        self.cash -= fee
        self.fees_paid += fee
        self.traded_notional += abs(usdt_amount)
        self.order_count += 1

        if new_qty == 0:
            del self.positions[key]
        else:
            self.positions[key] = new_qty

    def _catch_up(self) -> None:
        """补算上次更新到现在之间账户经历的事：资金费和停止交易。

        每次对外方法被调用时先执行一次。两次调用之间没有下单，所以这段
        时间里持仓数量不变，资金费按当前数量补算。
        """
        now = self.clock.now()

        # 时间变了，之前查过的价格作废
        if now != self._last_update:
            self._price_memo.clear()

        if now <= self._last_update:
            return

        # 遍历过程中会删除持仓，所以先取出所有 key
        for key in list(self.positions):
            exchange, market, symbol = key
            qty = self.positions[key]

            last = api.get_last_bar(symbol, self.interval, exchange, market)

            # 本地完全没有这个品种的数据：持仓作废，不返还现金
            if last is None:
                del self.positions[key]
                self.events.append(f'{now} 作废持仓 {key}：本地没有数据')
                continue

            last_open, last_close = last
            # 最后一根 K 线的收盘时间，也就是这个品种最后一次有数据的时间
            stopped_at = last_open + self._step

            if stopped_at <= now - self._grace:
                # 很久没有新 K 线：已停止交易。先补资金费到停止时刻，再按最后价格平掉
                self._charge_funding(key, stopped_at)
                self.cash += qty * last_close
                del self.positions[key]
                self.events.append(
                    f'{now} 停止交易平仓 {key}：数量 {qty}，价格 {last_close}，金额 {qty * last_close}'
                )
                continue

            self._charge_funding(key, now)

        self._last_update = now

    def _charge_funding(self, key: tuple[str, str, str], until: pd.Timestamp) -> None:
        """补算 key 在 (上次更新, until] 之间发生的资金费。只有 U 本位有资金费。

        Args:
            key: 品种，(exchange, market, symbol)。
            until: 补算到哪个时刻（包含这一刻的结算记录）。

        Returns:
            None: 直接修改 cash，不返回内容。
        """
        exchange, market, symbol = key
        if market != 'um':
            return

        qty = self.positions[key]

        # 区间是 (上次更新, until]。api 的资金费区间左闭右开，
        # 起点加 1ms 是为了排除上次更新那一刻的结算记录：
        # 那一刻的记录要么已经扣过，要么发生在建仓之前
        start = self._last_update + pd.Timedelta('1ms')
        end = until + pd.Timedelta('1ms')

        try:
            # 大多数时候窗口里没有结算记录，先问有没有，避免白切一个空表
            if not api.has_funding(symbol, start, end, exchange, market):
                return

            records = api.get_funding(symbol, start, end, exchange, market)
        except FileNotFoundError:
            # 本地没有这个品种的资金费数据，无从补算
            return

        # 同时遍历结算时间和费率；用 zip 而不是 Series.items()，是因为后者
        # 在编辑器的类型检查里把时间标成 Hashable，会误报类型错误
        for settle_time, rate in zip(records.index, records['funding_rate']):
            # 结算时刻的价格：收盘时间等于结算时刻的那根 K 线的收盘价
            price = api.get_close_at(symbol, self.interval, settle_time, exchange, market)
            if price is None:
                price = self._value_price(key)
            # 多头在费率为正时付，空头收
            cost = qty * price * rate
            self.cash -= cost
            self.funding_paid += cost

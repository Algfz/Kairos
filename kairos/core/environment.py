import pandas as pd
from kairos.core.clock import BacktestClock, LiveClock
from kairos.core.context import Context
from kairos.core.account import VirtualAccount
import kairos.data.api as data_api
from kairos.data import store
from kairos.core.executor import BacktestExecutor, LiveExecutor

class BacktestData:
    def __init__(self, clock):
        self.clock = clock

    def get_bars(self, symbol, interval, start,
                 exchange='binance', market='um', fields=None):
        """读取单个币种从 start 到当前模拟时间的 K 线数据。

        只返回已经收盘的 K 线：开盘时间为 T 的 K 线在 T + interval 不晚于
        当前模拟时间时才可见，因此策略读不到尚未收盘的 K 线。

        Args:
            symbol: 币种标识，例如 'BTCUSDT'。
            interval: K 线粒度，例如 '5m'、'1h'。
            start: 区间开始时间（包含）。字符串按 UTC 解释，
                带时区时间会转换为 UTC。
            exchange: 交易所名称，默认 'binance'。
            market: 市场类型，默认 'um'。
            fields: 可选列名列表；为 None 时返回全部列。

        Returns:
            pd.DataFrame: index 为 UTC 开盘时间、按时间升序排列的已收盘 K 线；
            区间内没有已收盘 K 线时返回空表。

        Raises:
            FileNotFoundError: 该币种在所有可用源粒度下都没有数据文件。
            ValueError: 目标粒度无法由数据库已有粒度生成，
                或 fields 中包含未知列。
        """
        now = self.clock.now()
        bars = data_api.get_bars(
            symbol=symbol,
            interval=interval,
            start=start,
            end=now,
            exchange=exchange,
            market=market,
            fields=fields,
        )
        return self._closed_before(bars, interval, now)

    def get_panel(self, interval, field, start, symbol, exchange, market):
        """读取多个币种从 start 到当前模拟时间的某个字段宽表。

        只返回已经收盘的 K 线所在的时间行：开盘时间为 T 的 K 线在
        T + interval 不晚于当前模拟时间时才可见，因此策略读不到尚未
        收盘的 K 线。

        Args:
            interval: K 线粒度，例如 '5m'、'1h'。
            field: 要读取的 K 线字段名，例如 'close'、'volume'、'trade_num'。
            start: 区间开始时间（包含）。字符串按 UTC 解释，
                带时区时间会转换为 UTC。
            symbol: 币种列表；为 None 时返回全部币种，数据量可能很大。
            exchange: 交易所名称。
            market: 市场类型。

        Returns:
            pd.DataFrame: index 为 UTC 时间、columns 为币种的宽表，
            只包含已收盘 K 线的时间行；没有数据时返回空表。

        Raises:
            FileNotFoundError: 显式指定的某个币种没有对应的 K 线数据文件。
            ValueError: 目标粒度无法由数据库已有粒度生成，或 field 不存在。
        """
        now = self.clock.now()
        panel = data_api.get_panel(
            interval = interval,
            field = field,
            start = start,
            end = now,
            symbol = symbol,
            exchange = exchange,
            market = market)
        return self._closed_before(panel, interval, now)

    def _closed_before(self, df, interval, now):
        """筛选出在 now 时刻已经收盘的 K 线。

        开盘时间为 T 的 K 线，只有在 T + interval 不晚于 now 时才算已收盘。
        单币 K 线和多币宽表都适用，df 的 index 必须是 K 线开盘时间。

        Args:
            df: index 为 K 线开盘时间的 DataFrame。
            interval: K 线粒度，例如 '5m'、'1h'。
            now: 当前时间。

        Returns:
            pd.DataFrame: 只包含已收盘 K 线的 df。
        """
        return df.loc[df.index + pd.Timedelta(interval) <= now]

    def get_funding(self, symbol, exchange, market):
        now = self.clock.now()
        return data_api.get_latest_funding(symbol, now, exchange, market)

class LiveData:
    def __init__(self, clock):
        self.clock = clock

    def get_bars(self, symbol, interval, start,
                 exchange='binance', market='um', fields=None):
        """读取单个币种从 start 到当前时间的 K 线数据。

        只返回已经收盘的 K 线：开盘时间为 T 的 K 线在 T + interval 不晚于
        当前时间时才可见，因此策略读不到尚未收盘的 K 线。

        Args:
            symbol: 币种标识，例如 'BTCUSDT'。
            interval: K 线粒度，例如 '5m'、'1h'。
            start: 区间开始时间（包含）。字符串按 UTC 解释，
                带时区时间会转换为 UTC。
            exchange: 交易所名称，默认 'binance'。
            market: 市场类型，默认 'um'。
            fields: 可选列名列表；为 None 时返回全部列。

        Returns:
            pd.DataFrame: index 为 UTC 开盘时间、按时间升序排列的已收盘 K 线；
            区间内没有已收盘 K 线时返回空表。

        Raises:
            FileNotFoundError: 该币种在所有可用源粒度下都没有数据文件。
            ValueError: 目标粒度无法由数据库已有粒度生成，
                或 fields 中包含未知列。
        """
        now = self.clock.now()
        bars = data_api.get_bars(
            symbol=symbol,
            interval=interval,
            start=start,
            end=now,
            exchange=exchange,
            market=market,
            fields=fields,
        )
        return self._closed_before(bars, interval, now)

    def get_panel(self, interval, field, start, symbol, exchange, market):
        """读取多个币种从 start 到当前时间的某个字段宽表。

        只返回已经收盘的 K 线所在的时间行：开盘时间为 T 的 K 线在
        T + interval 不晚于当前时间时才可见，因此策略读不到尚未
        收盘的 K 线。

        Args:
            interval: K 线粒度，例如 '5m'、'1h'。
            field: 要读取的 K 线字段名，例如 'close'、'volume'、'trade_num'。
            start: 区间开始时间（包含）。字符串按 UTC 解释，
                带时区时间会转换为 UTC。
            symbol: 币种列表；为 None 时返回全部币种，数据量可能很大。
            exchange: 交易所名称。
            market: 市场类型。

        Returns:
            pd.DataFrame: index 为 UTC 时间、columns 为币种的宽表，
            只包含已收盘 K 线的时间行；没有数据时返回空表。

        Raises:
            FileNotFoundError: 显式指定的某个币种没有对应的 K 线数据文件。
            ValueError: 目标粒度无法由数据库已有粒度生成，或 field 不存在。
        """
        now = self.clock.now()
        panel = data_api.get_panel(
            interval = interval,
            field = field,
            start = start,
            end = now,
            symbol = symbol,
            exchange = exchange,
            market = market)
        return self._closed_before(panel, interval, now)

    def _closed_before(self, df, interval, now):
        """筛选出在 now 时刻已经收盘的 K 线。

        开盘时间为 T 的 K 线，只有在 T + interval 不晚于 now 时才算已收盘。
        单币 K 线和多币宽表都适用，df 的 index 必须是 K 线开盘时间。

        Args:
            df: index 为 K 线开盘时间的 DataFrame。
            interval: K 线粒度，例如 '5m'、'1h'。
            now: 当前时间。

        Returns:
            pd.DataFrame: 只包含已收盘 K 线的 df。
        """
        return df.loc[df.index + pd.Timedelta(interval) <= now]

    def get_funding(self, symbol, exchange, market):
        now = self.clock.now()
        return data_api.get_latest_funding(symbol, now, exchange, market)


class TradeFacade:
    def __init__(self, trade, strategy_id):
        self._trade = trade
        self._strategy_id = strategy_id

    def set_target_positions(self, targets):
        self._trade.submit(
            strategy_id = self._strategy_id,
            targets = targets
            )

class Trade:
    def __init__(self, executor):
        self.executor = executor
        self._weights = {}
        self._targets = {}
        self._facades = {}

    def register_strategy(self, strategy_id, weight):
        if strategy_id in self._facades:
            raise ValueError("策略已经注册")
        
        self._weights[strategy_id] = weight
        facade = TradeFacade(self, strategy_id)
        self._facades[strategy_id] = facade

        return facade

    def submit(self, strategy_id, targets):
        self._targets[strategy_id] = dict(targets)
    
    def aggregate(self):
        missing = set(self._weights) - set(self._targets)
        if missing:
            raise ValueError(f"以下策略尚未提交仓位: {sorted(missing)}")

        final = {}

        for strategy_id, weight in self._weights.items():
            for key, fraction in self._targets[strategy_id].items():
                final[key] = final.get(key, 0.0) + weight * fraction

        return final

    def execute(self):
        # 没有任何已注册策略时什么都不做：空目标等于清仓
        if not self._weights:
            return [], []

        final = self.aggregate()

        # 核验结果分两类：硬错误要整轮拒绝；取不到成交价的币只跳过自己
        problems, skipped = self.executor.validate(final)
        if problems:
            # 有硬错误：整轮不交易，持仓保持原状
            return problems, []

        # 跳过的币从目标里剔除，执行器不会动它们的持仓
        skip_keys = [key for key, _ in skipped]
        if skip_keys:
            skip = set(skip_keys)
            final = {key: value for key, value in final.items() if key not in skip}

        self.executor.execute(final, skip=skip_keys)
        return [], skipped
    


class BacktestEnvironment:
    """回测环境：组装时钟、数据服务、账户、执行器和 Trade。

    Attributes:
        clock: 回测时钟，时间由引擎推进。
        data: 数据服务，策略通过它读 K 线，只能看到已经收盘的数据。
        account: 虚拟账户。
        executor: 回测执行器，持有账户。
        trade: 汇总各策略的目标仓位，交给执行器。
    """

    def __init__(self, config):
        """初始化回测环境。

        Args:
            config: 配置字典。必填 'start'（回测起始时间）和
                'initial_cash'（初始资金，USDT）。选填：
                'interval'（K 线粒度，默认 '5m'）、
                'fee_rate'（手续费率，默认 0.0）、
                'delist_grace'（多久没有新 K 线算停止交易，默认 '1D'）、
                'leverage'（每个市场的杠杆倍数，默认 None）、
                'min_notional'（最小下单金额，默认 10.0）、
                'cache_files'（K 线最多缓存多少个文件，默认沿用 store 的 256）。
        """
        self.clock = BacktestClock(config['start'])
        self.data = BacktestData(self.clock)

        # 账户由环境创建，执行器持有账户
        self.account = VirtualAccount(
            config['initial_cash'],
            self.clock,
            interval=config.get('interval', '5m'),
            fee_rate=config.get('fee_rate', 0.0),
            delist_grace=config.get('delist_grace', '1D'),
        )
        self.executor = BacktestExecutor(
            self.account,
            leverage=config.get('leverage'),
            min_notional=config.get('min_notional', 10.0),
        )
        self.trade = Trade(self.executor)

        # 回测期间数据文件不变，打开缓存：读过的文件留在内存里
        # cache_files 不填时沿用 store 的上限；填了就按配置改
        store.enable_cache(config.get('cache_files'))

    def advance_to(self, time):
        """把回测时钟推进到指定时刻。

        Args:
            time: 目标时刻。字符串按 UTC 解释，带时区时间会转换为 UTC。
        """
        self.clock.advance_to(time)

    def create_context(self, strategy_id, weight):
        """为顶层策略创建 Context，同时把它注册到 Trade。

        Args:
            strategy_id: 策略的唯一标识。
            weight: 分配给这个策略的资金比例。

        Returns:
            Context: 策略使用的上下文，其中 trade 是这个策略专用的门面。
        """
        facade = self.trade.register_strategy(strategy_id, weight)
        return Context(data=self.data, trade=facade, clock=self.clock)

    def close(self):
        """回测结束：清空数据缓存，释放内存。"""
        store.clear_cache()


class LiveEnvironment:
    def __init__(self, config):
        self.clock = LiveClock()
        self.data = None

    def close(self):
        """实盘环境目前没有需要释放的资源。"""


def create_environment(mode: str, config):
    if mode == 'backtest':
        return BacktestEnvironment(config)

    if mode == 'live':
        return LiveEnvironment(config)

    raise ValueError(f"unknown environment mode: {mode!r}")
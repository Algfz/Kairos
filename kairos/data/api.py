import pandas as pd
from datetime import datetime
from kairos.data import store
from kairos.data.resample import resample_bars

def _interval_to_pandas_freq(interval: str) -> str:
    """把币安格式的 K 线粒度转换为 pandas 频率字符串。

    支持分钟、小时、天粒度，例如 '5m' 转为 '5min'、'1h' 保持 '1h'、
    '1d' 保持 '1d'。pandas 中 'm' 可能被解释为月末，因此分钟必须写成 'min'。

    Args:
        interval: 币安格式的 K 线粒度，例如 '5m'。

    Returns:
        str: 可用于 pandas resample/date_range 的频率字符串。

    Raises:
        ValueError: interval 不是支持的分钟、小时或天粒度。
    """
    if interval.endswith("m"):
        return interval[:-1] + "min"
    if interval.endswith(("h", "d")):
        return interval
    raise ValueError(f"unsupported interval for get_panel: {interval!r}")

def _interval_to_ms(interval: str) -> int:
    """把 K 线粒度字符串转换为对应的毫秒数。

    Args:
        interval: K 线粒度字符串，例如 '5m'、'1h'。

    Returns:
        int: 粒度对应的毫秒数，例如 '5m' 返回 300000。

    Raises:
        ValueError: interval 无法解析或时长不是正数。
    """
    try:
        ms = int(pd.Timedelta(interval).total_seconds() * 1000)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid interval: {interval!r}") from exc

    if ms <= 0:
        raise ValueError(f"interval duration must be positive: {interval!r}")

    return ms

def _candidate_bar_intervals(interval: str,
                             exchange: str = "binance",
                             market: str = "um") -> list[str]:
    """返回可以用来生成目标粒度的已存储粒度候选列表。

    候选来自数据库中实际存在的粒度：
    - 目标粒度自身存在时优先级最高，可直接读取；
    - 否则列出时长不大于目标粒度且能整除目标时长的更细粒度；
    - 多个候选优先使用较粗的源粒度，以减少重采样数据量。

    调用方仍需按顺序尝试，以处理某个币种在部分粒度下缺少文件的情况。

    Args:
        interval: 目标 K 线粒度，例如 '1h'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        list[str]: 按优先级排序的候选源粒度列表；没有可用粒度时返回空列表。

    Raises:
        ValueError: interval 无法解析，或 exchange/market 包含非法路径字符。
    """
    available = store.list_bar_intervals(exchange, market)
    target_ms = _interval_to_ms(interval)

    candidates = []
    for source_interval in available:
        try:
            source_ms = _interval_to_ms(source_interval)
        except ValueError:
            # 忽略名字不是合法粒度的目录
            continue

        if source_interval == interval:
            candidates.append((0, source_interval))
        elif source_ms <= target_ms and target_ms % source_ms == 0:
            candidates.append((1, source_interval))

    candidates.sort(key=lambda item: (item[0], -_interval_to_ms(item[1])))
    return [source_interval for _, source_interval in candidates]

def _get_bars_from_candidates(
    symbol: str,
    interval: str,
    candidates: list[str],
    start: str | datetime,
    end: str | datetime,
    exchange: str = "binance",
    market: str = "um",
    fields: list[str] | None = None,
) -> pd.DataFrame:
    """按已解析的候选源粒度顺序，尝试读取并返回目标粒度 K 线。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: 目标 K 线粒度。
        candidates: 由 _candidate_bar_intervals 返回的候选源粒度列表。
        start: 区间开始时间（包含）。
        end: 区间结束时间（不包含）。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。
        fields: 可选列名列表；为 None 时返回全部列。

    Returns:
        pd.DataFrame: 目标粒度的 K 线数据。

    Raises:
        FileNotFoundError: 所有候选粒度下都没有该币种的数据文件。
        ValueError: candidates 为空，或 fields 中包含未知列。
    """
    if not candidates:
        raise ValueError(f"no candidate intervals for {interval!r}")

    # 保存最后一次“币种文件不存在”的错误，所有候选都失败后抛出
    last_error = None

    for source_interval in candidates:
        try:
            # 尝试从当前候选粒度读取该币种数据
            df = store.get_bars(
                symbol=symbol,
                interval=source_interval,
                start=start,
                end=end,
                exchange=exchange,
                market=market,
                fields=fields,
            )
        except FileNotFoundError as exc:
            # 该粒度下没有这个币种的文件，继续尝试下一个候选
            last_error = exc
            continue

        # 直接读取到的就是目标粒度，不需要重采样
        if source_interval == interval:
            return df

        # 源粒度更细，重采样成目标粒度
        return resample_bars(df, source_interval, interval)

    # 所有候选粒度下都找不到该币种的文件
    raise last_error

def get_bars(symbol: str,
             interval: str,
             start: str | datetime,
             end: str | datetime,
             exchange: str = "binance",
             market: str = "um",
             fields: list[str] | None = None) -> pd.DataFrame:
    """获取单个币种在指定时间区间内的 K 线数据。

    时间区间为左闭右开 [start, end)，按 K 线开盘时间过滤。开盘时间早于 end
    但收盘时间晚于 end 的 K 线也会返回；需要'某时刻已可见'数据的调用方
    应自行按收盘时间筛选。
    如果数据库中已有目标粒度，则直接读取；否则自动选择可以整除目标粒度的
    更细粒度数据并重采样。重采样时只返回完整的低粒度 K 线，
    不完整的桶会被丢弃。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: 目标 K 线粒度，例如 '5m'、'1h'、'4h'。
        start: 区间开始时间（包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        end: 区间结束时间（不包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。
        fields: 可选列名列表；为 None 时返回全部列。

    Returns:
        pd.DataFrame: index 为 UTC 开盘时间、按时间升序排列的 K 线数据；
        没有数据时返回同结构的空 DataFrame。

    Raises:
        FileNotFoundError: 该币种在所有可用源粒度下都没有对应的数据文件。
        ValueError: 目标粒度无法由数据库已有粒度生成，或 fields 中包含未知列。
    """
    # 找出所有可能提供目标粒度的已存粒度，按优先级排列
    candidates = _candidate_bar_intervals(interval, exchange, market)
    if not candidates:
        available = store.list_bar_intervals(exchange, market)
        raise ValueError(
            f"cannot provide interval {interval!r} "
            f"from available intervals: {available!r}"
        )

    return _get_bars_from_candidates(
        symbol=symbol,
        interval=interval,
        candidates=candidates,
        start=start,
        end=end,
        exchange=exchange,
        market=market,
        fields=fields,
    )

def get_open_at(symbol: str,
                interval: str,
                at: str | datetime,
                exchange: str = 'binance',
                market: str = 'um') -> float | None:
    """返回开盘时间不早于 at 的第一根 K 线的开盘价。

    at 在 K 线边界上时，就是以 at 为开盘时间的那根 K 线；不在边界上时，
    取 at 之后最近的一根。回测里用它取成交价：t 时刻提交的申请按以 t
    为开盘时间的那根 K 线的开盘价成交。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        at: 查询时刻。字符串按 UTC 解释，带时区时间会转换为 UTC。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        float | None: 开盘价；这根 K 线不存在时返回 None。

    Raises:
        FileNotFoundError: 对应币种的数据文件不存在。
    """
    # at 向上取到 K 线边界：10:00 还是 10:00，10:03 变成 10:05
    start = store._to_utc_timestamp(at).ceil(pd.Timedelta(interval))

    # 开盘时间等于 start 的那根 K 线的开盘价
    return store.get_value_at(symbol, interval, start, 'open', exchange, market)

def get_close_at(symbol: str,
                 interval: str,
                 at: str | datetime,
                 exchange: str = 'binance',
                 market: str = 'um',
                 lookback: str | pd.Timedelta | None = None) -> float | None:
    """返回 at 时刻之前最后一根已收盘 K 线的收盘价。

    在 at 之前的 lookback 时间窗内查找，取最后一根已收盘 K 线的 close。
    lookback 为 None 时只看一根：收盘时间等于 at 的那根（at 不在 K 线边界上
    时，取 at 所在 K 线之前的那根）。账户用它在停止交易后的宽限期内给持仓估值。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        at: 查询时刻。字符串按 UTC 解释，带时区时间会转换为 UTC。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。
        lookback: 向前查找的时间窗，例如 '2D'；默认只看一根。

    Returns:
        float | None: 收盘价；时间窗内没有已收盘 K 线时返回 None。

    Raises:
        FileNotFoundError: 对应币种的数据文件不存在。
    """
    step = pd.Timedelta(interval)
    # at 向下取到 K 线边界：10:00 还是 10:00，10:03 变成 10:00
    end = store._to_utc_timestamp(at).floor(step)

    if lookback is None:
        # 只看收盘时间等于 at 的那根：开盘时间是 end - step
        return store.get_value_at(symbol, interval, end - step, 'close', exchange, market)

    # 带时间窗：找 [end - window, end) 里最后一根 K 线
    bars = store.get_bars(
        symbol=symbol,
        interval=interval,
        start=end - pd.Timedelta(lookback),
        end=end,
        exchange=exchange,
        market=market,
        fields=['close'],
    )

    if bars.empty:
        return None

    return float(bars['close'].iloc[-1])

def get_panel(interval: str,
              field: str,
              start: str | datetime,
              end: str | datetime,
              symbol: list[str] | None = None,
              exchange: str = "binance",
              market: str = "um") -> pd.DataFrame:
    """获取多个币种在指定时间区间内同一字段的宽表数据。

    返回 DataFrame 的 index 为 UTC 时间，columns 为币种名称，
    值为每个币种在对应时间的指定字段值。时间区间为左闭右开 [start, end)，
    返回区间内按 interval 对齐的完整时间网格，不同币种缺少数据的位置
    以及尚未完整收盘的低粒度 K 线位置都会以 NaN 表示。

    Args:
        interval: K 线粒度，例如 '5m'、'1h'。
        field: 要读取的 K 线字段名，例如 'close'、'volume'、'trade_num'。
        start: 区间开始时间（包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        end: 区间结束时间（不包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        symbol: 币种列表；为 None 或空列表时返回所有可由候选源粒度提供数据的
            币种（去重并按字母排序）。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        pd.DataFrame: index 为 UTC 时间的宽表，每一列对应一个币种，
        columns 的名称为 'symbol'。没有可用币种时返回空 DataFrame。

    Raises:
        TypeError: symbol 不是列表、元组或 None。
        FileNotFoundError: 显式指定的某个币种没有对应的 K 线数据文件。
        ValueError: 目标粒度无法由数据库已有粒度生成、field 不存在，
            或交易对参数包含非法路径字符。
    """
    if symbol is not None and not isinstance(symbol, (list, tuple)):
        raise TypeError("symbol must be a list/tuple of strings, or None")

    # 只解析一次候选粒度，后续所有币种共享
    candidates = _candidate_bar_intervals(interval, exchange, market)
    if not candidates:
        available = store.list_bar_intervals(exchange, market)
        raise ValueError(
            f"cannot provide interval {interval!r} "
            f"from available intervals: {available!r}"
        )

    if not symbol:
        symbol_set = set()
        for source_interval in candidates:
            symbol_set.update(
                store.list_bar_symbols(source_interval, exchange, market)
            )
        symbols = sorted(symbol_set)
    else:
        symbols = symbol

    if not symbols:
        empty_index = pd.DatetimeIndex([], tz='UTC', name = 'candle_begin_time')
        empty = pd.DataFrame(index=empty_index)
        empty.columns.name = 'symbol'
        return empty

    series_list = []

    for sym in symbols:
        df = _get_bars_from_candidates(
            symbol=sym,
            interval=interval,
            candidates=candidates,
            start=start,
            end=end,
            exchange=exchange,
            market=market,
            fields=[field],
        )
        series_list.append(df[field].rename(sym))

    panel = pd.concat(series_list, axis = 1)
    panel.columns.name = 'symbol'

    start_ts = store._to_utc_timestamp(start)
    end_ts = store._to_utc_timestamp(end)
    freq = _interval_to_pandas_freq(interval)

    # 第一个不早于 start 的对齐时间点
    aligned_start = start_ts.ceil(freq)

    full_index = pd.date_range(start = aligned_start,
                               end = end_ts,
                               freq = freq,
                               inclusive = 'left',
                               name = 'candle_begin_time',)

    panel = panel.reindex(full_index)
    return panel


def get_latest_funding(symbol: str,
                       at: str | datetime | None = None,
                       exchange: str = 'binance',
                       market: str = 'um')  -> float | None:
    """查询单个币种在指定时刻之前最近一次资金费率结算的费率。

    返回结算时间小于或等于 at 的最近一条资金费率记录的 funding_rate。
    如果 at 之前没有任何记录，返回 None。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        at: 查询时刻。字符串按 UTC 解释，带时区时间会转换为 UTC；
            为 None 时使用当前 UTC 时间，仅适合实盘便捷查询，
            回测中应显式传入策略当前模拟时间。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        float | None: 最近一次资金费率；没有历史记录时返回 None。

    Raises:
        FileNotFoundError: 对应币种的资金费率数据文件不存在。
        ValueError: 路径参数包含非法字符。
    """
    if at is None:
        at_ts = pd.Timestamp.now(tz='UTC')
    else:
        at_ts = store._to_utc_timestamp(at)

    funding = store.get_funding(symbol = symbol,
                          start = '1970-01-01',
                          end = at_ts + pd.Timedelta('1ms'),
                          exchange = exchange,
                          market = market)

    if funding.empty:
        return None

    return float(funding['funding_rate'].iloc[-1])

def get_funding(symbol: str,
                start: str | datetime,
                end: str | datetime,
                exchange: str = 'binance',
                market: str = 'um') -> pd.DataFrame:
    """返回单个币种在指定时间区间内的资金费率结算记录。

    时间区间为左闭右开 [start, end)，按结算时间过滤。账户用它补算两次调用
    之间发生的资金费；要包含 end 这一刻的结算记录时，调用方传 end + 1ms。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        start: 区间开始时间（包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        end: 区间结束时间（不包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        pd.DataFrame: index 为 UTC 结算时间，包含 funding_rate 列；
        区间内没有记录时返回空表。

    Raises:
        FileNotFoundError: 对应币种的资金费率数据文件不存在。
    """
    return store.get_funding(
        symbol=symbol,
        start=start,
        end=end,
        exchange=exchange,
        market=market,
    )

def has_funding(symbol: str,
                start: str | datetime,
                end: str | datetime,
                exchange: str = 'binance',
                market: str = 'um') -> bool:
    """返回 [start, end) 内有没有资金费结算记录。

    只比较位置，不取数据。账户在补算资金费前先用它判断窗口里有没有记录，
    窗口为空时就不用再取一遍数据。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        start: 区间开始时间（包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        end: 区间结束时间（不包含）。字符串按 UTC 解释，带时区时间会转换为 UTC。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        bool: 区间内有结算记录时为 True。

    Raises:
        FileNotFoundError: 对应币种的资金费率数据文件不存在。
    """
    return store.has_funding(symbol, start, end, exchange, market)

def get_last_bar(symbol: str,
                 interval: str,
                 exchange: str = 'binance',
                 market: str = 'um') -> tuple[pd.Timestamp, float] | None:
    """返回数据库中该币种最后一根 K 线的开盘时间和收盘价。

    账户用它判断某个品种是否已经停止交易，并取停止交易前的最后价格。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        tuple[pd.Timestamp, float] | None: (开盘时间, 收盘价)；
        数据文件不存在或没有数据时返回 None。
    """
    last_open = store.get_last_bar_timestamp(symbol, interval, exchange, market)
    if last_open is None:
        return None

    close = store.get_value_at(symbol, interval, last_open, 'close', exchange, market)
    if close is None:
        return None

    return last_open, close
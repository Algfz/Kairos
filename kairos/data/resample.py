"""K 线重采样工具：把较细粒度 K 线聚合为较低固定粒度。"""
import pandas as pd

def resample_bars(df: pd.DataFrame,
                  source_interval: str,
                  target_interval: str) -> pd.DataFrame:
    """把 K 线数据聚合到更低的时间粒度。

    按 UTC 时间分桶，每根目标 K 线使用该桶内第一根的 open、
    最高 high、最低 low、最后一根的 close；成交量、成交额和成交笔数求和。
    只有桶内源 K 线数量等于目标粒度与源粒度之比时才保留该 K 线，
    数量不足的不完整桶会被丢弃。

    Args:
        df: 源 K 线 DataFrame，index 为带 UTC 时区的 DatetimeIndex，
            包含至少一列标准 K 线列；不要求九列全部存在。
        source_interval: 源 K 线粒度，例如 '5m'。
        target_interval: 目标 K 线粒度，例如 '1h'；
            必须是固定时长且能被源粒度整除的更低粒度。

    Returns:
        pd.DataFrame: 聚合后的 K 线数据，index 为目标 K 线的 UTC 开盘时间，
        列与输入 df 的列保持一致；输入为空或没有完整桶时返回同结构的空 DataFrame。

    Raises:
        TypeError: df 的 index 不是 DatetimeIndex。
        ValueError: df 的 index 不带时区、包含未知列、没有任何 K 线列，
        或粒度无法用于重采样。
    """
    # index 必须是 DatetimeIndex
    index = df.index
    if not isinstance(index, pd.DatetimeIndex):
        raise TypeError(
            f"df.index must be DatetimeIndex, got {type(index).__name__}"
        )

    # 时间必须带时区，否则无法正确按 UTC 分桶
    if index.tz is None:
        raise ValueError("df.index must be timezone-aware; use UTC")

    # 标准 K 线字段及对应的聚合方式
    agg_map = {
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
        "quote_volume": "sum",
        "taker_buy_base_asset_volume": "sum",
        "taker_buy_quote_asset_volume": "sum",
        "trade_num": "sum",
    }

    # 不认识的列直接报错，避免静默忽略
    unknown = set(df.columns) - set(agg_map)
    if unknown:
        raise ValueError(f"unknown kline columns: {sorted(unknown)}")

    # 至少要有一列可聚合的 K 线字段
    if len(df.columns) == 0:
        raise ValueError("df must contain at least one kline column")

    # 复制一份，避免修改调用方传入的 DataFrame
    df = df.copy()
    # 统一转换为 UTC，保证分桶边界一致
    df.index = index.tz_convert("UTC")

    # 把两个粒度字符串解析成毫秒数，计算目标桶应包含多少根源 K 线
    try:
        source_ms = int(pd.Timedelta(source_interval).total_seconds() * 1000)
        target_ms = int(pd.Timedelta(target_interval).total_seconds() * 1000)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"invalid interval: source={source_interval!r}, target={target_interval!r}"
        ) from exc

    if source_ms <= 0 or target_ms <= 0:
        raise ValueError("interval duration must be positive")

    # 目标粒度不能比源粒度更细
    if target_ms < source_ms:
        raise ValueError("target_interval must be no finer than source_interval")

    # 目标时长必须能被源时长整除，否则无法组成完整的目标 K 线
    if target_ms % source_ms != 0:
        raise ValueError(
            f"target_interval {target_interval!r} is not a multiple of "
            f"source_interval {source_interval!r}"
        )

    # 每个目标 K 线桶应包含的源 K 线数量
    expected_count = target_ms // source_ms

    # 把币安格式的粒度转换成 pandas 的 freq 字符串
    # 注意 '5m' 在 pandas 中不是 5 分钟，必须写成 '5min'
    if target_interval.endswith("m"):
        freq = target_interval[:-1] + "min"
    elif target_interval.endswith(("h", "d")):
        freq = target_interval
    else:
        raise ValueError(
            f"unsupported target_interval for resampling: {target_interval!r}"
        )

    # 空输入无法生成任何 K 线，返回同结构的空 DataFrame
    if df.empty:
        return df.iloc[0:0].copy()

    # 只为实际存在的列生成聚合规则，保持输入列顺序
    agg = {col: agg_map[col] for col in df.columns}

    # 按目标粒度分桶聚合
    resampled = df.resample(
        freq,
        label="left",
        closed="left",
        origin="epoch",
    ).agg(agg)

    # 统计每个目标桶里实际有多少根源 K 线
    counts = df.resample(
        freq,
        label="left",
        closed="left",
        origin="epoch",
    ).size()

    # 只保留源 K 线数量符合预期的完整桶
    complete = counts == expected_count
    resampled = resampled.loc[complete]

    return resampled
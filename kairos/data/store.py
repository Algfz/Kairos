import pandas as pd
from pathlib import Path
from datetime import datetime

STORE_ROOT = Path(__file__).resolve().parents[2] / 'data' / 'store'


def _bars_path(symbol, interval, exchange, market):
    """根据交易所、市场、粒度和币种生成 K 线 Parquet 文件路径。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'、'1h'。
        exchange: 交易所名称，例如 'binance'。
        market: 市场类型，例如 'um'（USDT 本位永续）或 'spot'。

    Returns:
        Path: 对应的 K 线 Parquet 文件路径。

    Raises:
        ValueError: 任一路径片段为空或包含非法路径字符。
    """
    # 路径安全检查
    for value in (exchange, market, interval, symbol):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    # 拼出路径
    path = STORE_ROOT / exchange / market / interval / f'{symbol}.parquet'
    return path


def _funding_path(symbol, exchange='binance', market='um'):
    """根据交易所、市场和币种生成资金费率 Parquet 文件路径。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        exchange: 交易所名称，例如 'binance'。
        market: 市场类型，例如 'um'。

    Returns:
        Path: 对应的资金费率 Parquet 文件路径。

    Raises:
        ValueError: 任一路径片段为空或包含非法路径字符。
    """
    # 路径安全检查
    for value in (exchange, market, symbol):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    # 拼出路径
    return STORE_ROOT / exchange / market / 'funding' / f'{symbol}.parquet'


def _to_utc_timestamp(value: str | datetime) -> pd.Timestamp:
    """把时间输入统一转换为带 UTC 时区的 Timestamp。

    Args:
        value: 时间字符串或 datetime 对象。无时区的输入按 UTC 解释；
            带其他时区的输入会换算为 UTC。

    Returns:
        pd.Timestamp: 带 UTC 时区的 Timestamp。
    """
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize('UTC')
    return ts.tz_convert('UTC')


def upsert_bars(df: pd.DataFrame,
                symbol: str,
                interval: str,
                exchange: str = 'binance',
                market: str = 'um') -> None:
    """写入或更新单个币种的 K 线数据。

    要求 df 的 index 为带时区的 DatetimeIndex，且包含 open/high/low/close/volume
    列。函数会将新数据与已存数据合并，按时间索引去重（保留新值）、排序，
    并以临时文件替换的方式原子写入 Parquet 文件。重复调用是幂等的。

    Args:
        df: 待写入的 K 线 DataFrame，index 为 UTC 开盘时间。
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        None: 写入成功不返回内容；空 DataFrame 会直接返回。

    Raises:
        TypeError: index 不是 DatetimeIndex。
        ValueError: index 不带时区、缺少必需列、index 存在重复时间或路径非法。
    """
    # 检查空数据
    if df.empty:
        return
    # 检查 index 必须是 DatetimeIndex
    if not isinstance(df.index, pd.DatetimeIndex):
        raise TypeError(f'df.index must be DatetimeIndex, got {type(df.index).__name__}')
    # 检查是否带时区
    if df.index.tz is None:
        raise ValueError('df.index must be timezone-aware; use UTC')
    # 必须列
    required_column = {'open', 'high', 'low', 'close', 'volume'}
    missing = required_column - set(df.columns)

    if missing:
        raise ValueError(f'missing required columns: {sorted(missing)}')

    # 重复时间：拒绝
    if df.index.has_duplicates:
        raise ValueError('df.index contains duplicate timestamps')

    path = _bars_path(symbol, interval, exchange, market)

    # 统一时区为 UTC
    df = df.copy()
    df.index = df.index.tz_convert('UTC')

    # 读取旧数据并合并
    if path.exists():
        old = pd.read_parquet(path)
        combined = pd.concat([old, df])
    else:
        combined = df

    # 去重并排序
    combined = combined.loc[
        ~combined.index.duplicated(keep='last')
        ].sort_index()

    # 原子写入
    path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = path.with_name(f'{path.name}.tmp.parquet')
    combined.to_parquet(temp_path, engine='pyarrow')
    temp_path.replace(path)


def upsert_funding(df: pd.DataFrame,
                   symbol: str,
                   exchange: str = 'binance',
                   market: str = 'um') -> None:
    """写入或更新单个币种的资金费率数据。

    要求 df 的 index 为带时区的 DatetimeIndex，且包含 funding_rate 列。
    新数据会与已存数据合并、按时间索引去重（保留新值）、排序后原子写入。
    重复调用是幂等的。

    Args:
        df: 待写入的资金费率 DataFrame，index 为 UTC 结算时间。
        symbol: 币种标识，例如 'BTCUSDT'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        None: 写入成功不返回内容；空 DataFrame 会直接返回。

    Raises:
        TypeError: index 不是 DatetimeIndex。
        ValueError: index 不带时区、缺少 funding_rate 列、index 存在重复时间或路径非法。
    """
    # 检查空数据
    if df.empty:
        return
    # 检查 index 必须是 DatetimeIndex
    if not isinstance(df.index, pd.DatetimeIndex):
        raise TypeError(f'df.index must be DatetimeIndex, got {type(df.index).__name__}')
    # 检查是否带时区
    if df.index.tz is None:
        raise ValueError('df.index must be timezone-aware; use UTC')
    # 必须列
    required_column = {'funding_rate'}
    missing = required_column - set(df.columns)
    if missing:
        raise ValueError(f'missing required columns: {sorted(missing)}')
    # 重复时间拒绝
    if df.index.has_duplicates:
        raise ValueError('df.index contains duplicate timestamps')

    path = _funding_path(symbol, exchange, market)

    df = df.copy()
    df.index = df.index.tz_convert('UTC')

    # 读取旧数据并合并
    if path.exists():
        old = pd.read_parquet(path)
        combined = pd.concat([old, df])
    else:
        combined = df

    # 去重并排序
    combined = combined.loc[
        ~combined.index.duplicated(keep='last')
        ].sort_index()

    # 原子写入
    path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = path.with_name(f'{path.name}.tmp.parquet')
    combined.to_parquet(temp_path, engine='pyarrow')
    temp_path.replace(path)


def get_bars(symbol: str,
             interval: str,
             start: str | datetime,
             end: str | datetime,
             exchange: str = 'binance',
             market: str = 'um',
             fields: list[str] | None = None) -> pd.DataFrame:
    """读取单个币种在指定时间区间内的 K 线数据。

    时间区间为左闭右开 [start, end)，按开盘时间过滤。start/end 支持字符串或
    datetime，无时区的输入按 UTC 解释，带时区的会换算成 UTC。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        start: 区间开始时间（包含）。
        end: 区间结束时间（不包含）。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。
        fields: 可选列名列表；为 None 时返回全部列。

    Returns:
        pd.DataFrame: index 为 UTC 开盘时间，按时间升序排列的 K 线数据。

    Raises:
        FileNotFoundError: 对应币种的数据文件不存在。
        ValueError: fields 中包含数据里不存在的列名。
    """
    # 检测文件是否存在
    path = _bars_path(symbol, interval, exchange, market)

    if not path.exists():
        raise FileNotFoundError(f'bars file not found: {path}')

    # 读取文件
    bars = pd.read_parquet(path)

    # 统一 start 和 end 格式
    start_ts = _to_utc_timestamp(start)
    end_ts = _to_utc_timestamp(end)

    # 筛选数据
    mask = (bars.index >= start_ts) & (bars.index < end_ts)
    bars = bars.loc[mask]

    # 处理 fields 并返回
    if fields is not None:
        # 找出要求的列里，哪些不在数据里
        missing_fields = set(fields) - set(bars.columns)
        if missing_fields:
            raise ValueError(f'unknown fields: {sorted(missing_fields)}')
        bars = bars[fields]
    return bars


def get_funding(symbol: str,
                start: str | datetime,
                end: str | datetime,
                exchange: str = 'binance',
                market: str = 'um',) -> pd.DataFrame:
    """读取单个币种在指定时间区间内的资金费率数据。

    时间区间为左闭右开 [start, end)，按结算时间过滤。start/end 支持字符串或
    datetime，无时区的输入按 UTC 解释，带时区的会换算成 UTC。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        start: 区间开始时间（包含）。
        end: 区间结束时间（不包含）。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        pd.DataFrame: index 为 UTC 结算时间，包含 funding_rate 列的数据。

    Raises:
        FileNotFoundError: 对应币种的资金费率文件不存在。
    """
    # 检测文件是否存在
    path = _funding_path(symbol, exchange, market)

    if not path.exists():
        raise FileNotFoundError(f'funding file not found: {path}')

    # 读取文件
    funding = pd.read_parquet(path)

    # 统一 start 和 end 格式
    start_ts = _to_utc_timestamp(start)
    end_ts = _to_utc_timestamp(end)

    # 筛选数据
    mask = (funding.index >= start_ts) & (funding.index < end_ts)
    funding = funding.loc[mask]

    return funding


def get_last_bar_timestamp(symbol: str,
                           interval: str,
                           exchange: str = 'binance',
                           market: str = 'um') -> pd.Timestamp | None:
    """查询单个币种 K 线已同步到的最后时间。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        pd.Timestamp | None: 最后一根 K 线的开盘时间（UTC）；
        文件不存在或数据为空时返回 None。
    """
    path = _bars_path(symbol, interval, exchange, market)

    if not path.exists():
        return None

    bars = pd.read_parquet(path)
    if bars.empty:
        return None
    return bars.index.max()


def get_last_funding_timestamp(symbol: str,
                               exchange: str = 'binance',
                               market: str = 'um') -> pd.Timestamp | None:
    """查询单个币种资金费率已同步到的最后时间。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        pd.Timestamp | None: 最后一次结算时间（UTC）；
        文件不存在或数据为空时返回 None。
    """
    path = _funding_path(symbol, exchange, market)

    if not path.exists():
        return None

    funding = pd.read_parquet(path)
    if funding.empty:
        return None
    return funding.index.max()


def _list_parquet_symbols(folder: Path) -> list[str]:
    """列出目录中有效的 Parquet 数据文件对应的币种名。

    忽略名称含 '.tmp' 的临时文件和所有非 '.parquet' 文件。

    Args:
        folder: 存放币种数据文件的目录。

    Returns:
        list[str]: 按字母排序的币种名列表；目录不存在时返回空列表。
    """
    if not folder.exists():
        return []

    symbols = []

    for file_path in folder.glob('*.parquet'):
        if '.tmp' in file_path.name:
            continue
        symbols.append(file_path.stem)

    return sorted(symbols)


def list_bar_symbols(interval: str,
                     exchange: str = 'binance',
                     market: str = 'um') -> list[str]:
    """查询指定交易所、市场和粒度下已有 K 线数据的币种。

    Args:
        interval: K 线粒度，例如 '5m'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        list[str]: 按字母排序的币种名列表；目录不存在时返回空列表。

    Raises:
        ValueError: 任一路径片段为空或包含非法路径字符。
    """
    for value in (exchange, market, interval):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    return _list_parquet_symbols(STORE_ROOT / exchange / market / interval)


def list_funding_symbols(exchange: str = 'binance',
                         market: str = 'um') -> list[str]:
    """查询指定交易所和市场下已有资金费率数据的币种。

    Args:
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        list[str]: 按字母排序的币种名列表；目录不存在时返回空列表。

    Raises:
        ValueError: 任一路径片段为空或包含非法路径字符。
    """
    for value in (exchange, market):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    return _list_parquet_symbols(STORE_ROOT / exchange / market / 'funding')

import pandas as pd
from pathlib import Path
from datetime import datetime

STORE_ROOT = Path(__file__).resolve().parents[2] / 'data' / 'store'


# K线路径逻辑
def _bars_path(symbol, interval, exchange, market):
    #路径安全检查
    for value in(exchange, market, interval, symbol):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    #拼出路径
    path = STORE_ROOT / exchange / market / interval / f'{symbol}.parquet'
    return path

# 资金费率路劲逻辑
def _funding_path(symbol, exchange = 'binance', market = 'um'):
    # 路径安全检查
    for value in (exchange, market, symbol):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    # 拼出路径
    return STORE_ROOT / exchange / market / 'funding' / f'{symbol}.parquet'

# 把时间统一成带时区的Timestamp
def _to_utc_timestamp(value: str | datetime) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        return ts.tz_localize('UTC')
    return ts.tz_convert('UTC')


#写入或更新K线(要求：按时间去重、排序，与已有数据合并；重复执行结果一致。)
def upsert_bars(df: pd.DataFrame,
                symbol: str,
                interval: str,
                exchange: str = 'binance',
                market: str = 'um') -> None:
    #检查空数据
    if df.empty:
        return
    #检查index必须是DatetimeIndex
    if not isinstance(df.index, pd.DatetimeIndex):
        raise TypeError(f'df.index must be DatetimeIndex, got {type(df.index).__name__}')
    #检查是否带时区
    if df.index.tz is None:
        raise ValueError('df.index must be timezone-aware; use UTC')
    #必须列
    required_column = {'open', 'high', 'low', 'close', 'volume'}
    missing = required_column -set(df.columns)

    if missing:
        raise ValueError(f'missing required columns: {sorted(missing)}')

    #重复时间：拒绝
    if df.index.has_duplicates:
        raise ValueError('df.index contains duplicate timestamps')

    path = _bars_path(symbol, interval, exchange, market)


    #统一时区为UTC
    df = df.copy()
    df.index = df.index.tz_convert('UTC')

    #读取旧数据并合并
    if path.exists():
        old = pd.read_parquet(path)
        combined = pd.concat([old, df])
    else:
        combined = df

    #去重并排序
    combined = combined.loc[
        ~combined.index.duplicated(keep='last')
        ].sort_index()

    #原子写入
    path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = path.with_name(f'{path.name}.tmp.parquet')
    combined.to_parquet(temp_path, engine='pyarrow')
    temp_path.replace(path)

#写入或更新资金费率
def upsert_funding(df: pd.DataFrame,
                   symbol: str,
                   exchange: str = 'binance',
                   market: str = 'um') -> None:
    # 检查空数据
    if df.empty:
        return
    # 检查index必须是DatetimeIndex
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


#获取单币K线(返回：index 为 UTC 开盘时间，列为 OHLCV 等。fields 用于只取部分列。)
def get_bars(symbol: str,
             interval: str,
             start: str | datetime,
             end: str | datetime,
             exchange: str = 'binance',
             market: str = 'um',
             fields: list[str] | None = None) -> pd.DataFrame:
    # 检测文件是否存在 
    path = _bars_path(symbol, interval, exchange, market)

    if not path.exists():
        raise FileNotFoundError(f'bars file not found: {path}')

    # 读取文件
    bars = pd.read_parquet(path)

    # 统一start和end格式
    start_ts = _to_utc_timestamp(start)
    end_ts = _to_utc_timestamp(end)

    # 筛选数据
    mask = (bars.index >= start_ts) & (bars.index < end_ts)
    bars = bars.loc[mask]

    # 处理fields并返回
    if fields is not None:
        # 找出要求的列里，哪些不在数据里
        missing_fields = set(fields) - set(bars.columns)
        if missing_fields:
            raise ValueError(f'unknown fields: {sorted(missing_fields)}')
        bars = bars[fields]
    return bars

# 获取单币资金费率
def get_funding(symbol: str,
                start: str | datetime,
                end: str | datetime,
                exchange: str = 'binance',
                market: str = 'um',) -> pd.DataFrame:
    # 检测文件是否存在
    path = _funding_path(symbol, exchange, market)

    if not path.exists():
        raise FileNotFoundError(f'funding file not found: {path}')

    # 读取文件
    funding = pd.read_parquet(path)

    # 统一start和end格式
    start_ts = _to_utc_timestamp(start)
    end_ts = _to_utc_timestamp(end)

    # 筛选数据
    mask = (funding.index >= start_ts) & (funding.index < end_ts)
    funding = funding.loc[mask]

    return funding


#查询K线已同步到哪里(返回最后一根 bar 的开盘时间；没有数据返回 None。同步器用它决定“下一根从哪开始下载”。)
def get_last_bar_timestamp(symbol: str,
                           interval: str,
                           exchange: str = 'binance',
                           market: str = 'um') -> pd.Timestamp | None:
    path = _bars_path(symbol, interval, exchange, market)

    if not path.exists():
        return None

    bars = pd.read_parquet(path)
    if bars.empty:
        return None
    return bars.index.max()


#查询资金费率已同步到哪里(返回最后一次结算时间；没有数据返回 None。)
def get_last_funding_timestamp(symbol: str,
                               exchange: str = 'binance',
                               market: str = 'um') -> pd.Timestamp | None:
    path = _funding_path(symbol, exchange, market)

    if not path.exists():
        return None

    funding = pd.read_parquet(path)
    if funding.empty:
        return None
    return funding.index.max()

def _list_parquet_symbols(folder: Path) -> list[str]:
    if not folder.exists():
        return []

    symbols = []

    for file_path in folder.glob('*.parquet'):
        if '.tmp' in file_path.name:
            continue
        symbols.append(file_path.stem)

    return sorted(symbols)


#查询有对应 K 线的可用币种
def list_bar_symbols(interval: str,
                     exchange: str = 'binance',
                     market: str = 'um') -> list[str]:
    for value in (exchange, market, interval):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    return _list_parquet_symbols(STORE_ROOT / exchange / market / interval)


#查询有对应资金费率的可用币种
def list_funding_symbols(exchange: str = 'binance',
                         market: str = 'um') -> list[str]:
    for value in (exchange, market):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    return _list_parquet_symbols(STORE_ROOT / exchange / market / 'funding')


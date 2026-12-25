import pandas as pd
import pyarrow.parquet as pq
from collections import OrderedDict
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

def _drop_close_duplicates(funding: pd.DataFrame, min_gap: str = '1s') -> pd.DataFrame:
    """合并相隔不到 min_gap 的相邻记录，每组只保留第一条。

    资金费率数据里偶尔有同一次结算被记成两条、时间戳只差几毫秒的情况。

    Args:
        funding: 资金费率 DataFrame，index 为结算时间。
        min_gap: 相邻记录的时间差小于它时视为同一次结算。

    Returns:
        pd.DataFrame: 合并后的资金费率数据。
    """
    if funding.empty:
        return funding

    # 每条记录与上一条的时间差；第一条没有上一条，差为 NaT
    gap = funding.index.to_series().diff()

    # 保留第一条，以及与上一条相隔不小于 min_gap 的记录
    keep = gap.isna() | (gap >= pd.Timedelta(min_gap))

    return funding.loc[keep]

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


# ---- 数据缓存 ----
# 缓存只在回测这类"数据文件不会变"的场景打开：读过的数据留在内存里，
# 之后的查询在内存里切片，不再读磁盘。实盘不要打开，否则同步更新了文件也读到旧数据。
# K 线按列缓存：时间索引只存一份，各列在第一次被请求时才读盘，内存按实际用到的列计算。
# 资金费率只有一列，整份缓存。

_CACHE = OrderedDict()              # K 线：文件路径 -> _BarsHolder（按列缓存）
_FUNDING_CACHE = OrderedDict()      # 资金费率：文件路径 -> 整份 DataFrame
_CACHE_ENABLED = False
MAX_CACHED_FILES = 256              # K 线最多缓存多少个文件，超出时淘汰最久没用的
MAX_CACHED_FUNDING_FILES = 2000     # 资金费率最多缓存多少个文件；每个只有几十 KB，可以全部缓存


def enable_cache(max_files: int | None = None) -> None:
    """打开数据缓存。

    打开后 get_bars、get_last_bar_timestamp、get_value_at、get_funding、
    get_last_funding_timestamp 会把读过的数据留在内存里。
    K 线按列缓存：请求过的列才会读盘并留在内存里。
    只适合回测：缓存打开期间文件被更新（同步写入）时，查询仍会读到旧数据。
    用完记得调 clear_cache() 释放内存。

    Args:
        max_files: K 线最多缓存多少个文件；None 表示保持当前上限。
            全部九列都用到时，本地全部 K 线读进内存大约要 12 GB；
            只用到少数几列时按列计算（例如索引 + open + close + quote_volume 约 4.7 GB）。

    Returns:
        None: 打开缓存，不返回内容。

    Raises:
        ValueError: max_files 小于 1。
    """
    global _CACHE_ENABLED, MAX_CACHED_FILES

    if max_files is not None:
        if max_files < 1:
            raise ValueError(f'max_files must be at least 1, got {max_files}')
        MAX_CACHED_FILES = max_files

    _CACHE_ENABLED = True


def clear_cache() -> None:
    """清空数据缓存，释放内存。

    Returns:
        None: 清空缓存，不返回内容。
    """
    _CACHE.clear()
    _FUNDING_CACHE.clear()


class _BarsHolder:
    """单个 K 线文件的按列缓存。

    时间索引只保存一份；各列在第一次被请求时才从文件读取，之后一直留在内存里。
    只用到少数几列时，内存占用按实际用到的列计算，不必把九列全部读进来。

    Attributes:
        path: Parquet 文件路径。
        names: 文件里的数据列名（不含时间索引那一列）。
        index: 时间索引，按时间升序；还没读过任何数据时为 None。
        columns: 已读入的列，{列名: numpy 数组}。
    """

    def __init__(self, path: Path):
        """读取文件尾部元数据，记录有哪些数据列；不读数据本身。

        Args:
            path: Parquet 文件路径。
        """
        self.path = path
        # parquet 会把时间索引也存成一列（candle_begin_time），这里只留数据列
        schema_names = pq.read_schema(path).names
        self.index_column = 'candle_begin_time' if 'candle_begin_time' in schema_names else None
        self.names = [name for name in schema_names if name != 'candle_begin_time']
        self.index = None
        self.columns = {}

    def _store(self, data: pd.DataFrame, fields: list[str]) -> None:
        """把刚读到的索引和各列存进缓存。

        Args:
            data: 刚从文件读出的 DataFrame。
            fields: data 里要存进缓存的列名。
        """
        index = data.index

        # 按位置切片要求索引有序；正常文件本来就有序，这里只是兜底
        if index.is_monotonic_increasing:
            order = None
        else:
            order = index.argsort()
            index = index[order]

        if self.index is None:
            self.index = index

        for name in fields:
            values = data[name].to_numpy()
            self.columns[name] = values if order is None else values[order]

    def ensure_index(self) -> None:
        """确保时间索引已经在缓存里。"""
        if self.index is not None:
            return

        if self.index_column is not None:
            # 直接读 parquet 里的时间列，不读任何数据列
            table = pq.read_table(self.path, columns=[self.index_column])
            index = pd.DatetimeIndex(table.column(self.index_column).to_pandas())
            index.name = self.index_column
            if not index.is_monotonic_increasing:
                index = index.sort_values()
            self.index = index
        else:
            # 文件里没有独立的时间列（不是本模块写出的文件）：整份读入，只留索引
            self._store(pd.read_parquet(self.path), [])

    def ensure(self, fields: list[str]) -> None:
        """确保指定列已经在缓存里；缺的列一次性从文件读进来。

        Args:
            fields: 列名列表。
        """
        missing = [name for name in fields if name not in self.columns]
        if missing:
            self._store(pd.read_parquet(self.path, columns=missing), missing)

    def slice(self, start_ts: pd.Timestamp, end_ts: pd.Timestamp,
              fields: list[str]) -> pd.DataFrame:
        """返回 [start_ts, end_ts) 内指定列的数据，是独立副本。

        Args:
            start_ts: 区间开始时间（包含）。
            end_ts: 区间结束时间（不包含）。
            fields: 要返回的列名列表。

        Returns:
            pd.DataFrame: 区间内的数据，修改它不会影响缓存。
        """
        self.ensure(fields)
        # 没有任何列要读时（例如 fields 为空列表）也要先把索引读进来
        self.ensure_index()

        lo = self.index.searchsorted(start_ts, side='left')
        hi = self.index.searchsorted(end_ts, side='left')

        # 先按位置切出各列的片段并拷贝，再组装成小的 DataFrame
        return pd.DataFrame(
            {name: self.columns[name][lo:hi].copy() for name in fields},
            index=self.index[lo:hi],
            copy=False,
        )


def _bars_holder(path: Path) -> _BarsHolder:
    """取出缓存里 path 对应的按列缓存；未命中时新建。

    Args:
        path: K 线 Parquet 文件路径。

    Returns:
        _BarsHolder: 该文件的按列缓存。
    """
    holder = _CACHE.get(path)

    if holder is not None:
        # 命中：标记为刚刚用过
        _CACHE.move_to_end(path)
        return holder

    # 未命中：新建时只读文件尾部元数据，数据列等第一次被请求时再读
    holder = _BarsHolder(path)
    _CACHE[path] = holder

    # 超出上限时删掉最久没用的
    while len(_CACHE) > MAX_CACHED_FILES:
        _CACHE.popitem(last=False)

    return holder


def _load_frame(cache: OrderedDict, max_files: int, path: Path, prepare = None) -> pd.DataFrame:
    """取出 cache 里 path 对应的整份数据；未命中时读文件并放进 cache。

    只用于资金费率（只有一列）；K 线用按列缓存 _bars_holder。

    Args:
        cache: 存放数据的缓存字典。
        max_files: 这个缓存最多放多少个文件。
        path: Parquet 文件路径。

    Returns:
        pd.DataFrame: 整份数据，index 按时间升序。
    """
    frame = cache.get(path)

    if frame is not None:
        # 命中：标记为刚刚用过
        cache.move_to_end(path)
        return frame

    # 未命中：整份读入。缓存里的这份要应付以后的所有查询，所以不裁剪列
    frame = pd.read_parquet(path)

    if prepare is not None:
        frame = prepare(frame)

    # 按位置切片要求索引有序；正常文件本来就有序，这里只是兜底
    if not frame.index.is_monotonic_increasing:
        frame = frame.sort_index()

    cache[path] = frame

    # 超出上限时删掉最久没用的
    while len(cache) > max_files:
        cache.popitem(last=False)

    return frame


def _slice_frame(frame: pd.DataFrame,
                 start_ts: pd.Timestamp,
                 end_ts: pd.Timestamp) -> pd.DataFrame:
    """从已按时间排好序的整份数据里切出 [start_ts, end_ts)，返回副本。

    Args:
        frame: index 按时间升序的整份数据。
        start_ts: 区间开始时间（包含）。
        end_ts: 区间结束时间（不包含）。

    Returns:
        pd.DataFrame: 区间内的数据，是独立副本，修改它不会影响原数据。
    """
    lo = frame.index.searchsorted(start_ts, side='left')
    hi = frame.index.searchsorted(end_ts, side='left')

    # copy 一份，避免调用方改到缓存里的数据
    return frame.iloc[lo:hi].copy()


def _read_bars(path: Path, fields: list[str] | None) -> pd.DataFrame:
    """从磁盘读 K 线文件；fields 不为 None 时只读这些列。

    Args:
        path: K 线 Parquet 文件路径。
        fields: 可选列名列表；为 None 时读全部列。

    Returns:
        pd.DataFrame: 文件里的全部行，只包含 fields 指定的列（为 None 时全部列）。

    Raises:
        ValueError: fields 中包含文件里不存在的列名。
    """
    if fields is None:
        return pd.read_parquet(path)

    # 先用文件尾部的元数据校验列名，避免读盘后才发现
    missing_fields = set(fields) - set(pq.read_schema(path).names)
    if missing_fields:
        raise ValueError(f'unknown fields: {sorted(missing_fields)}')

    return pd.read_parquet(path, columns=fields)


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

    # 统一 start 和 end 格式
    start_ts = _to_utc_timestamp(start)
    end_ts = _to_utc_timestamp(end)

    if _CACHE_ENABLED:
        # 缓存打开：只取需要的列，按位置切出 [start, end)
        holder = _bars_holder(path)

        if fields is None:
            names = holder.names
        else:
            # 找出要求的列里，哪些不在数据里
            missing_fields = set(fields) - set(holder.names)
            if missing_fields:
                raise ValueError(f'unknown fields: {sorted(missing_fields)}')
            names = list(fields)

        bars = holder.slice(start_ts, end_ts, names)
    else:
        # 缓存关闭：只读需要的列，再按时间过滤
        bars = _read_bars(path, fields)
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

def get_value_at(symbol: str,
                 interval: str,
                 at: str | datetime,
                 field: str,
                 exchange: str = 'binance',
                 market: str = 'um') -> float | None:
    """返回开盘时间等于 at 的那根 K 线在 field 列上的值。

    只需要一个数时用它，比 get_bars 快：缓存打开时不做切片和拷贝，
    直接按位置取值。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        at: K 线的开盘时间。字符串按 UTC 解释，带时区时间会转换为 UTC。
        field: 列名，例如 'open'、'close'。
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        float | None: 该列的值；没有这根 K 线时返回 None。

    Raises:
        FileNotFoundError: 对应币种的数据文件不存在。
        ValueError: field 不是数据里的列。
    """
    path = _bars_path(symbol, interval, exchange, market)

    if not path.exists():
        raise FileNotFoundError(f'bars file not found: {path}')

    at_ts = _to_utc_timestamp(at)

    if not _CACHE_ENABLED:
        # 缓存关闭：读盘后筛出这一根
        bars = _read_bars(path, [field])
        bars = bars.loc[bars.index == at_ts]
        if bars.empty:
            return None
        return float(bars[field].iloc[0])

    holder = _bars_holder(path)

    if field not in holder.names:
        raise ValueError(f'unknown fields: {[field]}')

    holder.ensure([field])

    # 第一个开盘时间不早于 at 的位置
    lo = holder.index.searchsorted(at_ts, side='left')

    # 没有这根 K 线
    if lo >= len(holder.index) or holder.index[lo] != at_ts:
        return None

    return float(holder.columns[field][lo])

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

    # 统一 start 和 end 格式
    start_ts = _to_utc_timestamp(start)
    end_ts = _to_utc_timestamp(end)

    if _CACHE_ENABLED:
        # 缓存打开：整份在内存里，按位置切出 [start, end)
        frame = _load_frame(_FUNDING_CACHE, MAX_CACHED_FUNDING_FILES, path,
                            prepare=_drop_close_duplicates)
        return _slice_frame(frame, start_ts, end_ts)

    # 读取文件
    funding = pd.read_parquet(path)

    # 合并相隔不到 1 秒的相邻记录
    funding = _drop_close_duplicates(funding)

    # 筛选数据
    mask = (funding.index >= start_ts) & (funding.index < end_ts)
    funding = funding.loc[mask]

    return funding


def has_funding(symbol: str,
                start: str | datetime,
                end: str | datetime,
                exchange: str = 'binance',
                market: str = 'um') -> bool:
    """返回 [start, end) 内是否存在资金费结算记录。

    只需要判断有没有时用它，比 get_funding 快：缓存打开时只比较位置，不切片。
    资金费按结算时刻记录，大多数 5 分钟窗口里没有结算，这一步用来避免
    为空窗口白切一个表。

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
    path = _funding_path(symbol, exchange, market)

    if not path.exists():
        raise FileNotFoundError(f'funding file not found: {path}')

    # 统一 start 和 end 格式
    start_ts = _to_utc_timestamp(start)
    end_ts = _to_utc_timestamp(end)

    if _CACHE_ENABLED:
        # 缓存打开：整份在内存里，只比较两个位置，不取数据
        frame = _load_frame(_FUNDING_CACHE, MAX_CACHED_FUNDING_FILES, path,
                            prepare=_drop_close_duplicates)
        # 第一个结算时间不早于 start 的位置
        lo = frame.index.searchsorted(start_ts, side='left')
        # 第一个结算时间不早于 end 的位置
        hi = frame.index.searchsorted(end_ts, side='left')
        # 两个位置之间有记录，就是有结算
        return bool(hi > lo)

    # 缓存关闭：读盘、合并重复记录，再按时间过滤
    funding = pd.read_parquet(path)
    funding = _drop_close_duplicates(funding)
    mask = (funding.index >= start_ts) & (funding.index < end_ts)
    return bool(mask.any())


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

    if _CACHE_ENABLED:
        # 缓存里的索引按时间升序，最后一个就是最后一根
        holder = _bars_holder(path)
        holder.ensure_index()
        if len(holder.index) == 0:
            return None
        return holder.index[-1]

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

    if _CACHE_ENABLED:
        # 缓存里的整份按时间升序，最后一行就是最后一次结算
        frame = _load_frame(_FUNDING_CACHE, MAX_CACHED_FUNDING_FILES, path,
                            prepare=_drop_close_duplicates)
        if frame.empty:
            return None
        return frame.index[-1]

    funding = pd.read_parquet(path)

    # 合并相隔不到 1 秒的相邻记录
    funding = _drop_close_duplicates(funding)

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

def list_bar_intervals(exchange: str = 'binance',
                       market: str = 'um') -> list[str]:
    """查询指定交易所和市场下已有 K 线数据的粒度。

    只统计目录中实际存在有效 K 线 Parquet 文件的粒度，
    会忽略 funding 目录、空目录和只含临时文件的目录。

    Args:
        exchange: 交易所名称，默认 'binance'。
        market: 市场类型，默认 'um'。

    Returns:
        list[str]: 按字母排序的 K 线粒度列表；目录不存在时返回空列表。

    Raises:
        ValueError: exchange 或 market 为空或包含非法路径字符。
    """
    # 路径安全检查，避免 exchange / market 指向存储根目录之外
    for value in (exchange, market):
        if not value or any(x in value for x in ('/', '\\', '..')):
            raise ValueError(f'invalid path component: {value!r}')

    # 当前交易所和市场的存储根目录
    root = STORE_ROOT / exchange / market
    if not root.is_dir():
        return []

    intervals = []

    # 遍历该市场下的子目录，找出实际存在 K 线数据的粒度
    for path in root.iterdir():
        # 跳过普通文件和资金费率目录
        if not path.is_dir() or path.name == 'funding':
            continue

        # 至少存在一个有效 K 线文件时，才把该目录视为可用粒度
        if _list_parquet_symbols(path):
            intervals.append(path.name)

    return sorted(intervals)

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

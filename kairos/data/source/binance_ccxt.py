import pandas as pd
import ccxt

BAR_COLUMNS = [
    'open', 'high', 'low', 'close',
    'volume', 'quote_volume', 'trade_num',
    'taker_buy_base_asset_volume',
    'taker_buy_quote_asset_volume',
]

def make_exchange(market: str = 'um', timeout_ms: int = 30000):
    """创建币安 CCXT 交易所客户端。

    Args:
        market: 'um' 表示 USDT 本位永续合约，'spot' 表示现货。
        timeout_ms: 单次 HTTP 请求超时时间，单位毫秒。

    Returns:
        ccxt.binanceusdm 或 ccxt.binance 实例。

    Raises:
        ValueError: market 不是支持的取值。
    """
    config = {
        'enableRateLimit': True,
        'timeout': timeout_ms,
    }

    if market == 'um':
        return ccxt.binanceusdm(config)
    if market == 'spot':
        return ccxt.binance(config)

    raise ValueError(f'unsupported market: {market}')

def fetch_bars(exchange,
               market: str,
               symbol: str,
               interval: str,
               since_ms: int,
               limit: int = 1000):
    """从币安获取并解析 K 线数据。

    Args:
        exchange: make_exchange() 返回的 CCXT 交易所实例。
        market: 'um' 或 'spot'，决定调用币安哪个原生 K 线接口。
        symbol: 币安原生交易对，例如 'BTCUSDT'。
        interval: K 线周期，例如 '5m'。
        since_ms: 起始 K 线开盘时间，UTC 毫秒时间戳（包含该时间）。
        limit: 单次最多请求的条数，币安上限 1500。

    Returns:
        pd.DataFrame: index 为 UTC 开盘时间（candle_begin_time），
        包含 9 列标准 K 线字段，已过滤未收盘 bar。

    Raises:
        ValueError: market 不是支持的取值。
    """
    params = {
        'symbol': symbol,
        'interval': interval,
        'startTime': int(since_ms),
        'limit': limit
    }

    if market == 'um':
        raw = exchange.fapiPublicGetKlines(params)
    elif market == 'spot':
        raw = exchange.publicGetKlines(params)
    else:
        raise ValueError(f'unsupported market: {market}')

    now_ms = exchange.milliseconds()
    return _parse_bars(raw, now_ms)


def _parse_bars(raw, now_ms: int) -> pd.DataFrame:
    '''
    把币安原始klines数据解析成标准K线DataFrame。
    '''
    rows = []
    index = []

    for row in raw:
        open_ms = int(row[0])
        close_ms = int(row[6]) # 下标 6 是币安返回数组里的收盘时间，单位毫秒。

        # 未收盘的bar丢弃
        if close_ms >= now_ms:
            continue

        index.append(pd.Timestamp(open_ms, unit='ms', tz='UTC'))
        rows.append({
            'open': float(row[1]),
            'high': float(row[2]),
            'low': float(row[3]),
            'close': float(row[4]),
            'volume': float(row[5]),
            'quote_volume': float(row[7]),
            'trade_num': int(row[8]),
            'taker_buy_base_asset_volume': float(row[9]),
            'taker_buy_quote_asset_volume': float(row[10]),
            })

    if not rows:
        empty_index = pd.DatetimeIndex([], tz='UTC', name='candle_begin_time')
        return pd.DataFrame(columns=BAR_COLUMNS, index=empty_index) # empty_index用上了吗？

    df = pd.DataFrame(
        rows,
        index = pd.DatetimeIndex(index, name = 'candle_begin_time'),
        columns = BAR_COLUMNS,
    )

    df = df.astype({
        'open': 'float32',
        'high': 'float32',
        'low': 'float32',
        'close': 'float32',
        'volume': 'float64',
        'quote_volume': 'float64',
        'trade_num': 'int64',
        'taker_buy_base_asset_volume': 'float64',
        'taker_buy_quote_asset_volume': 'float64',
        })

    return df.sort_index()

def fetch_funding(exchange,
                  market: str,
                  symbol: str,
                  since_ms: int,
                  limit: int = 200):
    if market != 'um':
        raise ValueError(f'funding only supported for um, got {market}')

    params = {
        'symbol': symbol,
        'startTime': int(since_ms),
        'limit': limit
    }
    raw = exchange.fapiPublicGetFundingRate(params)
    now_ms = exchange.milliseconds()
    return _parse_funding(raw, now_ms)

def _parse_funding(raw, now_ms: int) -> pd.DataFrame:
    '''
    把币安原始fundingRate数据解析成标准fundingRateDataFrame。
    '''
    index = []
    rates = []

    for item in raw:
        funding_ms = int(item['fundingTime'])

        # 丢弃未来/尚未结算的记录
        if funding_ms > now_ms:
            continue

        index.append(pd.Timestamp(funding_ms, unit='ms', tz='UTC'))
        rates.append(float(item['fundingRate']))

    if not index:
        empty_index = pd.DatetimeIndex([], tz='UTC', name='time')
        return pd.DataFrame(
            {'funding_rate': pd.Series([], index = empty_index, dtype = 'float64')}
        )

    idx = pd.DatetimeIndex(index, name = 'time')
    df =  pd.DataFrame(
        {'funding_rate': pd.Series(rates, index = idx, dtype = 'float64')},
    )
    return df.sort_index()

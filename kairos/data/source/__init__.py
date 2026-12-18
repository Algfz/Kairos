"""数据源统一入口：根据交易所名称分派到对应的交易所适配器。

新增交易所适配器需遵循以下契约：
- 类构造函数接受 market、timeout_ms、proxy、max_retries 参数；
- 提供 fetch_bars(symbol, interval, since_ms, limit) -> pd.DataFrame，
  返回标准 9 列 K 线，index 为 UTC 开盘时间（candle_begin_time），只含已收盘 bar；
- 提供 fetch_funding(symbol, since_ms, limit) -> pd.DataFrame，
  返回 funding_rate 列，index 为 UTC 结算时间（time），已过滤未来记录；
- 交易所字段、symbol 映射、分页与限频差异都封装在适配器内部；
- 新增后注册到 _SOURCES。

完整规范见同目录 README.md。
"""

from kairos.data.source import binance_ccxt
from kairos.log import log
import time
import ccxt


class SourceFatalError(RuntimeError):
    """数据源不可恢复错误（如 IP 被限流封禁），应立即终止同步。"""


class BinanceSource:
    """币安数据源适配器，封装交易所客户端与请求参数。

    Args:
        market: 'um' 表示 USDT 本位永续合约，'spot' 表示现货。
        timeout_ms: 单次 HTTP 请求超时时间，单位毫秒。
        proxy: 可选的 HTTPS 代理地址，例如 'http://127.0.0.1:7897'。
        max_retries: 网络错误、超时或限频时的最大重试次数，默认 0。
    """

    def __init__(self,
                 market: str = 'um',
                 timeout_ms: int = 30000,
                 proxy: str | None = None,
                 max_retries: int = 0):
        self.market = market
        self.max_retries = max_retries
        self.exchange = binance_ccxt.make_exchange(market, timeout_ms)
        if proxy:
            self.exchange.httpsProxy = proxy

        self.weight_limit_per_min = 2400   # 兜底值，加载 exchangeInfo 后更新
        self._limits_loaded = False
        self._next_request_at = 0.0

    def fetch_bars(self,
                   symbol: str,
                   interval: str,
                   since_ms: int,
                   limit: int = 1000):
        """获取并解析单个币种的 K 线数据。

        Args:
            symbol: 币安原生交易对，例如 'BTCUSDT'。
            interval: K 线周期，例如 '5m'。
            since_ms: 起始 UTC 毫秒时间戳（包含）。
            limit: 单次最大返回条数，默认 1000。

        Returns:
            pd.DataFrame: 标准 9 列 K 线数据，index 为 UTC 开盘时间，
            已过滤未收盘 bar。
        """
        # return binance_ccxt.fetch_bars(
        #     self.exchange,
        #     self.market,
        #     symbol,
        #     interval,
        #     since_ms,
        #     limit=limit,
        # )

        return self._call_with_retry(
            binance_ccxt.fetch_bars,
            'bar', self._klines_weight(limit),
            self.exchange, self.market, symbol, interval, since_ms,
            limit=limit,
        )

    def fetch_funding(self,
                      symbol: str,
                      since_ms: int,
                      limit: int = 200):
        """获取并解析单个币种的资金费率数据。

        Args:
            symbol: 币安原生交易对，例如 'BTCUSDT'。
            since_ms: 起始 UTC 毫秒时间戳（包含）。
            limit: 单次最大返回条数，默认 200。

        Returns:
            pd.DataFrame: 单列 funding_rate，index 为 UTC 结算时间。
        """
        # return binance_ccxt.fetch_funding(
        #     self.exchange,
        #     self.market,
        #     symbol,
        #     since_ms,
        #     limit=limit,
        # )

        return self._call_with_retry(
            binance_ccxt.fetch_funding,
            'funding', limit,
            self.exchange, self.market, symbol, since_ms,
            limit=limit,
        )

    def _ensure_limits_loaded(self):
        """第一次请求前从 exchangeInfo 加载当前 IP 权重上限。"""
        if self._limits_loaded:
            return

        info = None
        for attempt in range(self.max_retries + 1):
            try:
                info = self.exchange.fapiPublicGetExchangeInfo()
                break
            except ccxt.DDoSProtection as exc:
                raise SourceFatalError(
                    f'{self.exchange.id} IP 已被限制（HTTP 418）: {exc}'
                ) from exc
            except ccxt.RateLimitExceeded:
                if attempt >= self.max_retries:
                    break
                retry_after = self._get_header('retry-after')
                wait = int(retry_after) if retry_after else 2 ** attempt
                log(f'加载限速信息触发限流，{wait}s 后重试')
                time.sleep(wait)
            except (ccxt.NetworkError, ccxt.RequestTimeout,
                    ccxt.ExchangeNotAvailable) as exc:
                if attempt >= self.max_retries:
                    break
                wait = 2 ** attempt
                log(f'加载限速信息失败，{wait}s 后重试: {type(exc).__name__}')
                time.sleep(wait)

        if info is not None:
            for item in info.get('rateLimits', []):
                if (item.get('rateLimitType') == 'REQUEST_WEIGHT'
                        and item.get('interval') == 'MINUTE'
                        and str(item.get('intervalNum')) == '1'):
                    self.weight_limit_per_min = int(item['limit'])
                    break
        else:
            log(
                f'无法加载 exchangeInfo 限速信息，使用默认 '
                f'{self.weight_limit_per_min} weight/分钟'
            )

        self._limits_loaded = True

    @staticmethod
    def _klines_weight(limit: int) -> int:
        """币安 /fapi/v1/klines 按 limit 返回单次请求权重。"""
        if limit < 100:
            return 1
        if limit < 500:
            return 2
        if limit <= 1000:
            return 5
        return 10

    def _min_interval(self, kind: str, cost: int) -> float:
        """按理论最小间隔的 2 倍计算实际请求间隔（秒）。"""
        if kind == 'bar':
            rate_per_sec = self.weight_limit_per_min / 60
            return 2 * cost / rate_per_sec

        if kind == 'funding':
            bucket = 500 if cost <= 200 else 100   # 每 5 分钟请求次数
            return 2 * 300 / bucket

        raise ValueError(f'unknown kind: {kind}')

    def _throttle(self, min_interval: float):
        """保证两次请求至少间隔 min_interval 秒。"""
        wait = self._next_request_at - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._next_request_at = time.monotonic() + min_interval

    def _get_header(self, name: str):
        """不区分大小写地从最近一次响应头中取值，取不到返回 None。"""
        headers = getattr(self.exchange, 'last_response_headers', None) or {}
        for key, value in headers.items():
            if key.lower() == name.lower():
                return value
        return None

    def _call_with_retry(self, func, kind: str, cost: int, *args, **kwargs):
        self._ensure_limits_loaded()
        min_interval = self._min_interval(kind, cost)

        for attempt in range(self.max_retries + 1):
            self._throttle(min_interval)
            try:
                return func(*args, **kwargs)

            except ccxt.DDoSProtection as exc:
                # HTTP 418：IP 已被临时封禁，不重试，直接抛出
                raise SourceFatalError(
                    f'{self.exchange.id} IP 已被限制（HTTP 418）: {exc}'
                ) from exc

            except ccxt.RateLimitExceeded:
                # HTTP 429：被限流，优先遵守 Retry-After
                if attempt >= self.max_retries:
                    raise
                retry_after = self._get_header('retry-after')
                wait = int(retry_after) if retry_after else 2 ** attempt
                log(f'触发限流，{wait}s 后第 {attempt + 1} 次重试')
                time.sleep(wait)

            except (ccxt.NetworkError, ccxt.RequestTimeout,
                    ccxt.ExchangeNotAvailable) as exc:
                if attempt >= self.max_retries:
                    raise
                wait = 2 ** attempt
                log(f'{self.exchange.id} 请求失败，{wait}s 后第 {attempt + 1} 次重试: {type(exc).__name__}')
                time.sleep(wait)


_SOURCES = {
    'binance': BinanceSource,
}


def get_source(exchange: str,
               market: str = 'um',
               timeout_ms: int = 30000,
               proxy: str | None = None,
               max_retries: int = 0):
    """根据交易所名称创建对应的数据源适配器。

    Args:
        exchange: 交易所名称，例如 'binance'。
        market: 市场类型，例如 'um' 或 'spot'。
        timeout_ms: 单次 HTTP 请求超时时间，单位毫秒。
        proxy: 可选的 HTTPS 代理地址。
        max_retries: 网络错误、超时或限频时的最大重试次数，默认 0。

    Returns:
        BinanceSource 或其他已注册的数据源适配器实例。

    Raises:
        ValueError: exchange 尚未支持。
    """
    source_cls = _SOURCES.get(exchange)
    if source_cls is None:
        raise ValueError(f'unsupported exchange: {exchange}')
    return source_cls(market=market,
                      timeout_ms=timeout_ms,
                      proxy=proxy,
                      max_retries=max_retries)

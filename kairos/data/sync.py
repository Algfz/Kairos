import pandas as pd
import tomllib
import traceback
from pathlib import Path

# from kairos.data.source.binance_ccxt import (
#     make_exchange,
#     fetch_bars,
#     fetch_funding,
# )

from kairos.data.source import get_source, SourceFatalError
from kairos.log import init_log, log, close_log

from kairos.data.store import (
    get_last_bar_timestamp,
    get_last_funding_timestamp,
    list_bar_symbols,
    list_funding_symbols,
    upsert_bars,
    upsert_funding,
)

CONFIG_PATH = Path(__file__).resolve().parents[2] / 'config' / 'data.toml'
LOG_DIR = Path(__file__).resolve().parents[2] / 'logs'


def load_config(path: Path = CONFIG_PATH) -> dict:
    """读取 TOML 格式的数据补全目标配置。

    Args:
        path: 配置文件路径，默认项目根目录下的 config/data.toml。

    Returns:
        dict: 解析后的配置字典，其中 targets 为补全目标列表。

    Raises:
        FileNotFoundError: 配置文件不存在。
        tomllib.TOMLDecodeError: TOML 文件格式错误。
    """
    with open(path, 'rb') as f:
        return tomllib.load(f)

def get_symbols(target: dict, interval: str, kind: str) -> list[str]:
    """根据补全目标配置返回要同步的币种列表。

    Args:
        target: 单个补全目标配置字典。
        interval: kind='bar' 时用于从本地库查询已有币种的 K 线粒度。
        kind: 数据类型，'bar' 表示 K 线，'funding' 表示资金费率。

    Returns:
        list[str]: 币种标识列表；当对应符号配置为 'store' 时返回
        本地库中该数据类型已有的币种。

    Raises:
        ValueError: kind 不合法，或符号配置既不是 'store' 也不是列表。
    """
    if kind == 'bar':
        key = 'bar_symbols'
    elif kind == 'funding':
        key = 'funding_symbols'
    else:
        raise ValueError(f'unsupported kind: {kind}')

    symbols = target[key]

    if symbols == 'store':
        if kind == 'bar':
            return list_bar_symbols(
                interval,
                exchange=target['exchange'],
                market=target['market'],
            )
        return list_funding_symbols(
            exchange=target['exchange'],
            market=target['market'],
        )

    if isinstance(symbols, list):
        return symbols

    raise ValueError(f'unsupported {key} config: {symbols!r}')

def interval_to_ms(interval: str) -> int:
    """把 K 线间隔字符串换算成毫秒数。

    Args:
        interval: pandas Timedelta 支持的间隔字符串，如 '5m'、'1h'。

    Returns:
        int: 对应毫秒数，例如 '5m' 返回 300000。

    Raises:
        ValueError: interval 不是可识别的间隔字符串。
    """
    return int(pd.Timedelta(interval).total_seconds() * 1000)

def get_bar_since_ms(symbol: str, interval: str, target: dict) -> int | None:
    """返回单个币种 K 线增量补全的起始毫秒时间戳。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        target: 补全目标配置字典，需包含 exchange、market，可选 bar_overlap。

    Returns:
        int | None: 起始 UTC 毫秒时间戳；本地没有该币数据时返回 None。
    """
    last = get_last_bar_timestamp(
        symbol, interval, target['exchange'], target['market']
    )
    if last is None:
        return None

    last_ms = int(last.timestamp() * 1000)
    step_ms = interval_to_ms(interval)
    overlap = int(target.get('bar_overlap', 0))

    return last_ms + step_ms * (1 - overlap)

def sync_symbol_bars(source,
                     target: dict,
                     symbol: str,
                     interval: str,
                     limit: int = 1000) -> int:
    """补全单个币种在指定粒度上的 K 线数据。

    从本地已存最后一根（根据 bar_overlap 回退）开始，分页向交易所请求
    已收盘 K 线并写入本地库，直到没有新数据或不足一页为止。

    Args:
        source: get_source() 返回的数据源适配器实例。
        target: 补全目标配置字典，需包含 exchange、market。
        symbol: 币种标识，例如 'BTCUSDT'。
        interval: K 线粒度，例如 '5m'。
        limit: 单次向交易所请求的最大条数，默认 1000。

    Returns:
        int: 本次写入的 K 线条数（包含重叠重取的部分）；
        本地没有该币历史数据时返回 0。

    Raises:
        ValueError: 补全目标配置或交易所接口参数不合法。
        Exception: 交易所网络请求失败时透传 CCXT 异常。
    """
    since_ms = get_bar_since_ms(symbol, interval, target)
    if since_ms is None:
        return 0

    step_ms = interval_to_ms(interval)
    total = 0

    while True:
        df = source.fetch_bars(
            symbol,
            interval,
            since_ms,
            limit=limit,
        )
        if df.empty:
            break

        upsert_bars(
            df,
            symbol,
            interval,
            exchange=target['exchange'],
            market=target['market'],
        )
        total += len(df)

        last_open_ms = int(df.index.max().timestamp() * 1000)
        next_since_ms = last_open_ms + step_ms

        # 防止接口异常导致死循环
        if next_since_ms <= since_ms:
            break

        since_ms = next_since_ms

        # 这批不足 limit，说明已经补到当前最新已收盘 bar
        if len(df) < limit:
            break

    return total

def get_funding_since_ms(symbol: str, target: dict) -> int | None:
    """返回单个币种资金费率增量补全的起始毫秒时间戳。

    Args:
        symbol: 币种标识，例如 'BTCUSDT'。
        target: 补全目标配置字典，需包含 exchange、market，可选 funding_overlap。

    Returns:
        int | None: 起始 UTC 毫秒时间戳；本地没有该币资金费率时返回 None。
    """
    last = get_last_funding_timestamp(
        symbol, target['exchange'], target['market']
    )
    if last is None:
        return None

    last_ms = int(last.timestamp() * 1000)
    overlap = int(target.get('funding_overlap', 0))

    if overlap >= 1:
        return last_ms
    return last_ms + 1

def sync_symbol_funding(source,
                        target: dict,
                        symbol: str,
                        limit: int = 200) -> int:
    """补全单个币种的资金费率数据。

    从本地最后一次结算时间开始，分页向数据源请求资金费率并写入本地库，
    直到没有新数据或返回不足一页为止。

    Args:
        source: get_source() 返回的数据源适配器实例。
        target: 补全目标配置字典，需包含 exchange、market。
        symbol: 币种标识，例如 'BTCUSDT'。
        limit: 单次向交易所请求的最大条数，默认 200。

    Returns:
        int: 本次写入的资金费率条数；本地没有该币数据时返回 0。

    Raises:
        ValueError: 市场不支持资金费率（如 spot）或配置不合法。
    """
    since_ms = get_funding_since_ms(symbol, target)
    if since_ms is None:
        return 0

    total = 0

    while True:
        df = source.fetch_funding(symbol, since_ms, limit=limit)
        if df.empty:
            break

        upsert_funding(
            df,
            symbol,
            exchange=target['exchange'],
            market=target['market'],
        )
        total += len(df)

        last_ms = int(df.index.max().timestamp() * 1000)
        next_since_ms = last_ms + 1

        # 防止接口异常导致死循环
        if next_since_ms <= since_ms:
            break

        since_ms = next_since_ms

        # 不足一页说明已经到最新结算记录
        if len(df) < limit:
            break

    return total

def sync_target(target: dict) -> None:
    """按照一个补全目标配置同步 K 线和资金费率。"""
    source = get_source(
        target['exchange'],
        market=target['market'],
        timeout_ms=target.get('timeout_ms', 30000),
        proxy=target.get('proxy'),
        max_retries=target.get('max_retries', 0),
    )

    # K 线
    if target.get('bar_enabled', True):
        for interval in target['bar_intervals']:
            symbols = get_symbols(target, interval, kind='bar')
            total = 0
            failed = []

            for i, symbol in enumerate(symbols, start=1):
                try:
                    rows = sync_symbol_bars(source, target, symbol, interval)
                except SourceFatalError:
                    raise
                except Exception as exc:
                    failed.append(symbol)
                    log(f'[{interval}] {i}/{len(symbols)} {symbol} 失败: {type(exc).__name__}: {exc}')
                    continue

                total += rows
                if rows:
                    log(f'[{interval}] {i}/{len(symbols)} {symbol}: +{rows}')

            log(f'[{interval}] 完成：{len(symbols)} 个币，写入 {total} 条，失败 {len(failed)} 个')
            if failed:
                log(f'[{interval}] 失败币种: {failed}')

    # 资金费率
    if target.get('funding_enabled', False):
        universe_interval = (target.get('bar_intervals') or ['5m'])[0]
        symbols = get_symbols(target, universe_interval, kind='funding')
        total = 0
        failed = []

        for i, symbol in enumerate(symbols, start=1):
            try:
                rows = sync_symbol_funding(source, target, symbol)
            except SourceFatalError:
                raise
            except Exception as exc:
                failed.append(symbol)
                log(f'[funding] {i}/{len(symbols)} {symbol} 失败: {type(exc).__name__}: {exc}')
                continue

            total += rows
            if rows:
                log(f'[funding] {i}/{len(symbols)} {symbol}: +{rows}')

        log(f'[funding] 完成：{len(symbols)} 个币，写入 {total} 条，失败 {len(failed)} 个')
        if failed:
            log(f'[funding] 失败币种: {failed}')


def main() -> None:
    """读取配置并依次执行所有启用的补全目标。"""
    log_path = init_log(LOG_DIR)
    log(f'日志文件: {log_path}')

    try:
        config = load_config()
        targets = config.get('targets', [])

        log(f'共 {len(targets)} 个补全目标')

        for target in targets:
            if not target.get('enabled', True):
                log(f"跳过未启用目标: {target['exchange']}/{target['market']}")
                continue

            log(f"开始同步: {target['exchange']}/{target['market']}")
            sync_target(target)
    except KeyboardInterrupt:
        log('同步被用户中断')
    except Exception:
        log(traceback.format_exc())
        raise SystemExit(1)
    finally:
        close_log()


if __name__ == '__main__':
    main()
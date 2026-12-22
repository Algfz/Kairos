"""生成可离线查看的回测报告。行情只从本地存储读取，HTML 不请求外部服务。"""
import json
import math
from pathlib import Path

import pandas as pd

from kairos.data import store


class ReportRecorder:
    """记录回测实际持仓，而不是策略的目标比例；只保留汇总值。"""

    def __init__(self):
        self.rows = []

    def record(self, time, equity, account):
        longs, shorts = [], []
        for key in account.positions:
            value = account.position_value(key)
            if value > 0:
                longs.append(value)
            elif value < 0:
                shorts.append(-value)
        self.rows.append(dict(
            time=time.isoformat(), equity=equity, cash=account.cash,
            long=sum(longs), short=sum(shorts), nLong=len(longs), nShort=len(shorts),
            maxLong=max(longs, default=0), maxShort=max(shorts, default=0),
            fees=account.fees_paid, volume=account.traded_notional,
            fills=account.order_count, funding=account.funding_paid,
        ))


def benchmark(index, symbol, interval):
    """取采样时刻或此前最近的粒度边界的开盘价。缺失则断线，不借用未来价格。"""
    grid = pd.DatetimeIndex(index).tz_convert('UTC').floor(pd.Timedelta(interval))
    try:
        bars = store.get_bars(symbol, interval, grid.min(), grid.max() + pd.Timedelta(interval),
                              exchange='binance', market='um', fields=['open'])
    except FileNotFoundError:
        return [None] * len(grid)
    values = bars['open'].reindex(grid)
    return [float(p) if pd.notna(p) and math.isfinite(p) and p > 0 else None for p in values]


def write_report(path, config, rows, problems, events, comparisons):
    """将模板、脚本、样式和本次数据写入同一个 HTML，移动文件后仍可打开。"""
    assets = Path(__file__).with_name('report_assets')
    interval = config['backtest'].get('interval', '5m')
    index = [pd.Timestamp(row['time']) for row in rows]
    for key, symbol in [('btc', 'BTCUSDT'), ('eth', 'ETHUSDT')]:
        for row, price in zip(rows, benchmark(index, symbol, interval)):
            row[key] = price
    payload = dict(rows=rows, initial=config['backtest']['initial_cash'], config=config,
                   problems=[(str(t), str(items)) for t, items in problems],
                   events=events, comparisons=comparisons, run=path.stem)
    # 配置或策略名可能含有 </script>。序列化后转义 '<'，防止提前结束数据标签。
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, default=str,
                      separators=(',', ':')).replace('<', '\\u003c')
    template = (assets / 'report.html').read_text(encoding='utf-8')
    page = template.replace('/* REPORT_CSS */', (assets / 'report.css').read_text(encoding='utf-8'))
    page = page.replace('/* REPORT_JS */', (assets / 'report.js').read_text(encoding='utf-8'))
    path.write_text(page.replace('<!-- REPORT_DATA -->', data), encoding='utf-8')

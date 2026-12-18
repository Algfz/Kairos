# 数据源适配器规范

新增交易所时，遵循以下核心规范：**类名可以不同，但构造方式和两个方法的行为必须完全一致**，这样 `sync.py` 和 `store.py` 一行都不用改。

## 1. 必须提供的接口

每个适配器类放在自己的文件里，比如 `okx_ccxt.py`，并实现：

```python
class OkxSource:
    def __init__(self, market='um', timeout_ms=30000, proxy=None, max_retries=0):
        ...

    def fetch_bars(self, symbol, interval, since_ms, limit=1500):
        ...

    def fetch_funding(self, symbol, since_ms, limit=1000):
        ...
```

### `__init__` 的约定

- 接受 `market`、`timeout_ms`、`proxy`、`max_retries` 四个参数
- `market` 必须支持我们自己约定的市场名（如 `'um'`、`'spot'`），不支持就 `raise ValueError`
- `proxy` 有值时配置到自己的客户端；不能硬编码代理地址
- `max_retries` 表示网络错误、超时或限频时的最大重试次数，默认 0（不重试）
- 内部创建并保存交易所客户端，不要每次请求都新建

### `fetch_bars` 的输入输出契约

输入：

- `symbol`：我们库里的统一币种名，如 `'BTCUSDT'`
- `interval`：`'5m'`、`'1h'` 等
- `since_ms`：起始 UTC 毫秒时间戳，**包含**该时间
- `limit`：单次最多返回条数

输出固定为：

- `pd.DataFrame`
- index：UTC `DatetimeIndex`，name 为 `'candle_begin_time'`，严格升序
- 9 列及 dtype 与现有库一致：
  - `open/high/low/close`: `float32`
  - `volume`, `quote_volume`, `taker_buy_base_asset_volume`, `taker_buy_quote_asset_volume`: `float64`
  - `trade_num`: `int64`
- 只包含**已收盘** K 线
- 没有数据时返回带正确列名和 UTC 空索引的空 DataFrame（不要返回 `None`）

注意交易所特有字段的处理：OKX 等交易所可能没有 `taker_buy_*`、`trade_num`，要统一填 `NaN` 或按相同语义映射，列名和顺序不能少。

### `fetch_funding` 的输入输出契约

- 只支持有资金费率的市场；不支持的市场（如 spot）抛 `ValueError`
- 输出：DataFrame，index 为 UTC 结算时间（name 为 `'time'`），一列 `funding_rate`，类型 `float64`
- 过滤未来/未结算记录
- 无数据返回空的正确结构 DataFrame

## 2. 各交易所适配器负责“翻译”

不同交易所差异必须被隔离在适配器内部：

- unified symbol ↔ 交易所原生 symbol 的映射（如 OKX 的 `'BTC-USDT-SWAP'` ↔ 我们库里的 `'BTCUSDT'`）
- K 线字段顺序、类型转换
- 分页上限、限频、错误类型
- 最终对外暴露的数据格式统一

上层 `sync.py` 只调用 `source.fetch_bars(...)` / `source.fetch_funding(...)`，不认识任何交易所原生字段。

## 3. 注册到 `_SOURCES`

在 `source/__init__.py` 里：

```python
from kairos.data.source.okx_ccxt import OkxSource

_SOURCES = {
    'binance': BinanceSource,
    'okx': OkxSource,
}
```

之后：

```python
source = get_source('okx', market='um', timeout_ms=30000, proxy=...)
```

`sync.py` 和 `get_source` 本身都不用改。

## 4. 两个容易忽略的细节

1. **`limit` 的含义要一致**

   现在 `sync_symbol_bars` 用 `len(df) < limit` 判断是否到最新。如果 OKX 单次最多只能 100 条，而调用方传 `limit=1500`，返回 100 条会被误判成“到底了”。

   规范写法：适配器要么内部自动分页凑够 `limit`，要么在类上声明/暴露真实单页上限，并同步修改 `sync.py` 的判断条件。新增交易所时一定要先核对这一点。

2. **必须有离线测试**

   每个新适配器至少测试：

   - 正常返回的列名、dtype、UTC 索引
   - 未收盘/未来记录过滤
   - 空结果结构
   - 不支持的 market 抛错

   测试用构造的原始响应 mock，不要依赖真实网络。

## 5. 简单检查清单

- [ ] 新文件 `xxx_ccxt.py`，类 `XxxSource`
- [ ] `__init__(market, timeout_ms, proxy, max_retries)`
- [ ] `fetch_bars(symbol, interval, since_ms, limit) -> DataFrame`
- [ ] `fetch_funding(symbol, since_ms, limit) -> DataFrame`
- [ ] 输出符合我们的列名/dtype/UTC/已收盘契约
- [ ] 在 `_SOURCES` 注册
- [ ] 加离线测试
- [ ] 考虑单页 `limit` 上限和 `sync.py` 的停止判断一致

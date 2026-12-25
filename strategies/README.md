# 策略编写说明

这个目录放**你自己的策略**，一个策略一个 Python 文件。
框架 `kairos/` 只提供能力；根目录的 `backtest.py` 负责装配：读配置 → 建环境 → 导入本目录的策略 → 跑引擎 → 输出报告。

策略不需要知道自己在回测还是实盘，也不需要关心怎么读文件、怎么下单。

---

## 1. 最小策略

```python
from kairos.core.strategy import BaseStrategy


class MyStrategy(BaseStrategy):
    def __init__(self, context, symbol, fraction):
        super().__init__(context)          # 必须调用：把 context 存到 self.context
        self.symbol = symbol
        self.fraction = fraction

    def on_start(self):
        # 启动时提交初始目标；暂时不持仓也要提交空字典 {}
        self.context.trade.set_target_positions({self.symbol: self.fraction})

    def next_wakeup(self):
        # 下一次唤醒时间：每天 UTC 08:00
        return self.wakeup_at(8)
```

只有两样是必需的：继承 `BaseStrategy`，构造函数第一个参数收 `context` 并调用 `super().__init__(context)`。
其余方法按需重写。

本目录的 `buy_and_hold.py` 是随仓库提供的公开示例：不需要业务参数，
按上面的 TOML 方式指定类路径即可直接运行。复制它作为新策略的起点。
如果没有 `config/backtest.toml`，主程序会自动使用示例配置。
你自己写的其他策略文件默认会被 Git 忽略，不会随仓库公开。

---

## 2. 生命周期：引擎什么时候调用你

| 方法 | 调用时机 | 默认行为 |
|---|---|---|
| `__init__(context, **params)` | 主程序按配置创建策略时 | 存参数、初始化内部状态 |
| `on_start()` | 引擎启动时调用一次 | 空实现 |
| `next_wakeup()` | `on_start()` 之后；每次 `on_wakeup()` 之后 | 返回 `None`（不再唤醒） |
| `on_wakeup()` | 到达唤醒时间时 | 空实现 |
| `on_stop()` | 回测结束时调用一次 | 空实现 |

实际顺序：

```text
on_start() → next_wakeup()
    ↓
[立即执行一次交易]        ← 让 on_start 提交的初始目标落地
    ↓
到时唤醒 → on_wakeup() → next_wakeup() → 执行一次交易 → 权益记录
    ↓
队列空 或 下一次唤醒晚于回测结束时间 → on_stop()
```

几条重要规则：

- **同一时刻到期的所有策略先全部唤醒，再统一执行一次交易。** 你不需要担心别的策略在同一刻已经下单。
- **不提交目标仓位就保留上一次的目标。** 没有信号时可以直接什么都不写。
- **建议每个策略在 `on_start()` 至少提交一次目标**（哪怕是 `{}`）。只要有注册过的策略从未提交过，系统会拒绝本次交易并在报告的"运行记录"里记下。
- **`next_wakeup()` 必须返回带时区的时间，且晚于当前时间。** 不带时区或早于/等于当前时间会抛 `ValueError`。返回 `None` 表示这个策略以后不再被唤醒。

唤醒时间的两种常用写法：

```python
def next_wakeup(self):
    return self.wakeup_at(8)            # 下一个 UTC 08:00；正好 08:00 时顺延到明天

def next_wakeup(self):
    return self.wakeup_after('1h')      # 当前时刻 1 小时后；'30min' 也可以
```

策略可以按状态动态决定下一次唤醒时间，例如空仓时每天看一次、持仓时每 30 分钟看一次。**不要在策略里 `sleep`、自己写死循环、自己起线程。**

---

## 3. Context：策略能用的全部工具

`self.context` 上有三个属性：

| 属性 | 用途 |
|---|---|
| `context.clock` | 当前时间：`context.clock.now()`，UTC 带时区 |
| `context.data` | 读 K 线和资金费率（回测中自动限制可见时间） |
| `context.trade` | 提交目标仓位：`set_target_positions(targets)` |

### 读 K 线

```python
bars = self.context.data.get_bars(
    'BTCUSDT', interval='5m',
    start=self.context.clock.now() - pd.Timedelta('30D'),
    fields=['close'],
)
close = bars['close']              # 以时间为 index 的 Series
print(close.iloc[-1])              # 最新已收盘 K 线的收盘价
```

- 返回的是 **`[start, 当前时刻)` 内已经收盘的 K 线**，按时间升序。没有 `end` 参数，就是为了让策略无法请求未来。
- 区间里一根已收盘 K 线都没有时返回空表，**先判断 `bars.empty`**。
- `fields` 可选列：`open / high / low / close / volume / quote_volume / taker_buy_base_asset_volume / taker_buy_quote_asset_volume / trade_num`，不传则全部返回。
- index 名 `candle_begin_time`，UTC。
- 如果请求比库存更细的粒度（例如只有 5m 却请求 1m）、字段不存在或币种无数据，会抛异常。

### 读多币种宽表

```python
panel = self.context.data.get_panel(
    interval='5m', field='close', start=start,
    symbol=['BTCUSDT', 'ETHUSDT'],      # None 表示数据库内全部币种（可能很大）
    exchange='binance', market='um',
)
```

返回 index 为时间、columns 为币种的 DataFrame，只包含已收盘 K 线所在的时间行。

### 读资金费率

```python
rate = self.context.data.get_funding('BTCUSDT', 'binance', 'um')
```

返回截至当前时刻最近一次结算的费率（float），没有任何记录时是 `None`。这是**当前值**，不是区间历史。

---

## 4. 提交目标仓位

```python
self.context.trade.set_target_positions({
    ('binance', 'um', 'BTCUSDT'): 0.20,
    ('binance', 'um', 'ETHUSDT'): -0.15,
})
```

### 语义

- **完整声明**：字典就是"我希望这个策略的仓位变成什么样"。**没有提到的品种一律视为 0。** 想减仓就把值改小，想清仓就提交 `{}`。
- **值是比例**：该品种的目标金额占这个策略所管辖资金的比例。`0.3` = 30%，`-0.15` = 做空 15%（U 本位合约）。现货不能为负。
- **幂等**：同一份目标提交两次结果一样。不要在策略里写"加仓 10%"这种增量逻辑后指望系统理解；增量意图先自己算成新目标再提交。
- 策略之间通过 `weight` 汇总：最终仓位 = Σ `weight × 该策略目标`。你不需要知道自己绝对资金规模。

### 什么时候生效

提交只是"申请"，引擎在这一轮所有策略都跑完后统一核验、下单。**调用返回时没有成交结果可读。**

核验不通过的情况（整个组合不交易，保持原仓位，问题写进报告）：

- key 不是 `(exchange, market, symbol)` 三元组；
- 值不是有限数值（NaN、inf、字符串、布尔、None）；
- 交易所/市场不支持；
- 现货目标为负；
- 目标占用的保证金合计超过权益：`Σ |比例| ÷ 杠杆倍数 > 1`。

个别币当前时刻取不到成交价（无数据、无当前这根 K 线）时不会拖累整个组合：只跳过这个币，它本次不交易、持仓保持原样，其余币照常执行。被跳过的币会写进报告的运行记录。

`min_notional`（默认 10 U）以下的差额不会下单。

### 成交规则（回测）

按"以当前时刻为开盘时间的那根 K 线的开盘价"成交。例如每天 08:00 唤醒，成交用 08:00 那根 5m K 线的开盘价。策略读到的仍然是 07:55 那根已收盘 K 线，两边不会串。

---

## 5. 接入回测：config/backtest.toml

```toml
[backtest]
start = "2024-01-01"
end = "2025-01-01"
initial_cash = 100000
# fee_rate = 0.0005          # 可选：手续费率
# min_notional = 10.0        # 可选：最小下单金额
# delist_grace = "1D"        # 可选：多久没有新 K 线算停止交易

[[strategies]]
id = "buy_and_hold_btc"                                   # 唯一策略 id
class = "strategies.buy_and_hold.BuyAndHold"              # 模块路径.类名
weight = 1.0                                        # 分配给它的资金比例
```

这个公开示例不需要 `params`。如果策略构造函数需要参数，可以加：

```toml
[strategies.params]
symbol = ["binance", "um", "BTCUSDT"]
fraction = 0.3
```

- `class` 的写法是 `本目录文件名（不带 .py）` 前面加 `strategies.`，再接 `.类名`。
- `params` 里的每一项原样传给构造函数的关键字参数；**TOML 数组读出来是 list，框架会把它转成 tuple**（品种要做字典键）。
- `weight` 的合计建议不超过 1。单个策略的 `id` 不能重复。
- 可选：`[report]` 里的 `compare_strategies = false` 可跳过顶层策略独立对照（每个策略单独占一个账户跑一遍，用于对照，不是组合归因）。

改完配置后在根目录打开 `backtest.py`，**F5** 运行。输出到终端，并在 `runs/` 里生成权益 CSV 和同名交互式 HTML 报告。

---

## 6. 策略编写规范（重要）

1. **只通过 `self.context` 和系统交互。** 不要自己 `import kairos.data.store / api`，不要自己读 Parquet，不要自己调 CCXT。
2. **不要调用 `context.clock.advance_to(...)`。** 回测里这会跳到未来；实盘时钟没有这个方法，会直接报错。策略只能读时间。
3. **不要自己拼回测/实盘分支**：`if backtest:` 之类的环境判断属于环境层，不属于策略。
4. **不要碰私有字段**（`_weights`、`_targets`、`_trade`、`env.executor`、`env.account` 等），也不要直接调用 Trade/Executor 的方法。
5. **内部状态放在实例属性上**（`self.xxx`），不要用类属性保存会被多个实例共享的状态。
6. **先判断数据是否存在**：`bars.empty`、`rate is None`、上市前、退市后都可能缺数据。
7. **不要让策略犯"本地数据库根本没有这个品种"的低级错误**：这类持仓会被直接作废、不返还现金。品种清单先确认本地有数据。
8. 停止交易的品种由系统在宽限期后按最后价格平掉，并写进报告的账户事件。
9. 日志由策略自己决定（标准库 `logging` 或自行记录），系统不要求你把日志放进 Context。

---

## 7. 目前还不支持的能力

写策略时先知道边界：

- 没有订单级接口：不能直接下限价单、撤单、查询订单状态或部分成交。
- 没有止损/强平模拟、滑点、最小下单量取整、逐笔成交明细。
- 没有策略状态持久化（`save_state` / `load_state` 尚未实现），回测只能从头跑。
- 策略嵌套的 `create_child_context` 只是预留，完整的父子策略汇总流程尚未实现。
- 回测报告的"子策略对比"是各顶层策略独立回测，**不是组合里的盈亏归因**。
- 权益曲线按引擎实际估值时刻采样（启动 + 每次唤醒），不是每根 K 线。

---

## 8. 写新策略的推荐步骤

1. 复制 `buy_and_hold.py`，改类名和 `__init__` 参数。
2. 先在 `on_start()` 提交一次目标（或 `{}`），写好 `next_wakeup()`。
3. 在 `on_wakeup()` 里读数据 → 算信号 → 算目标比例 → 提交。写注释解释每一步的业务含义。
4. 在 `config/backtest.toml` 加一条 `[[strategies]]`。
5. 先用短区间跑一遍，检查终端数字和报告里的"计算口径与运行记录"有没有问题。
6. 再拉长区间、调参数，对比不同参数下的 HTML 报告。

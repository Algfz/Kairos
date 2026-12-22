"""公开的入门示例：固定持有 BTC 的 30%。

这个文件随仓库提供，用于展示一个完整策略的结构，并作为新策略的起点。
它不含个人策略参数，也不需要额外的配置参数；配置里只需指定类路径即可运行。

`buy_and_hold` 只是这个示例的名字，策略会在每次唤醒时把持仓调回固定比例，
因此不是绝对静止的买入后持有。
"""
from kairos.core.strategy import BaseStrategy


class BuyAndHold(BaseStrategy):
    """把币安 U 本位 BTCUSDT 维持为账户权益的 30%。"""

    def __init__(self, context):
        """初始化策略。这里不需要任何业务参数。"""
        super().__init__(context)
        self.symbol = ('binance', 'um', 'BTCUSDT')
        self.fraction = 0.3

    def on_start(self):
        """启动时提交目标仓位，引擎随后会立即执行一次。"""
        self.context.trade.set_target_positions({self.symbol: self.fraction})

    def on_wakeup(self):
        """每天重新提交相同比例，随账户权益变化调整实际持仓金额。"""
        self.context.trade.set_target_positions({self.symbol: self.fraction})

    def next_wakeup(self):
        """返回下一次唤醒时间：每天 UTC 08:00。"""
        return self.wakeup_at(8)

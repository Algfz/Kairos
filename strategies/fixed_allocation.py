"""固定比例：把一个品种的持仓维持在目标比例。

这是一个示例策略，也是写新策略时的模板。
"""
from kairos.core.strategy import BaseStrategy


class FixedAllocation(BaseStrategy):
    """固定比例配置。

    启动时和每天 UTC 08:00，把 symbol 的持仓调回占账户权益 fraction 的比例。
    """

    def __init__(self, context, symbol, fraction):
        """初始化策略。

        Args:
            context: 策略的 Context，由主程序创建后传入。
            symbol: 品种，(exchange, market, symbol)。
            fraction: 目标比例，占账户权益的比例；0.3 表示 30%。
        """
        super().__init__(context)
        self.symbol = symbol
        self.fraction = fraction

    def on_start(self):
        # 启动时提交初始目标，引擎会立即执行一次
        self.context.trade.set_target_positions({self.symbol: self.fraction})

    def on_wakeup(self):
        # 目标比例没变，但权益在变，重新提交一次让仓位回到比例
        self.context.trade.set_target_positions({self.symbol: self.fraction})

    def next_wakeup(self):
        # 每天 UTC 08:00 唤醒一次
        return self.wakeup_at(8)

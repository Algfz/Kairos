"""策略基类：规定策略在各个阶段的方法。

引擎只调用这里规定的方法，不关心具体是哪种策略。
具体策略继承 BaseStrategy，重写自己需要的方法。
"""
import pandas as pd


class BaseStrategy:
    """所有策略的基类。

    引擎按下面的顺序调用：

        主程序创建策略（传入 Context）
        → on_start()
        → 反复：on_wakeup() → next_wakeup()
        → on_stop()

    策略通过 self.context 使用系统：看时间、读 K 线、提交目标仓位。

    Attributes:
        context: 策略与系统交互的唯一接口。
    """

    def __init__(self, context):
        """初始化策略。

        Args:
            context: 策略的 Context，由主程序通过 env.create_context() 创建。
        """
        self.context = context

    def on_start(self):
        """引擎启动时调用一次。默认什么都不做。

        需要初始仓位的策略在这里提交目标；暂时不持仓的提交空字典 {}。
        引擎启动后会立即执行一次。
        """

    def on_wakeup(self):
        """每次被唤醒时调用。默认什么都不做。

        策略在这里读数据、算信号，通过 self.context.trade.set_target_positions()
        提交目标仓位。不提交就保留上一次的目标。
        """

    def next_wakeup(self):
        """返回下一次想被唤醒的时间。默认 None，表示不再唤醒。

        Returns:
            pd.Timestamp | None: 下一次唤醒时间，必须带时区且晚于当前时间；
                None 表示不再唤醒。
        """
        return None

    def on_stop(self):
        """引擎结束时调用一次。默认什么都不做。"""

    def wakeup_after(self, delta):
        """返回当前时刻过 delta 之后的时刻。

        Args:
            delta: 时间长度，例如 '1h'、'30min'，或 pd.Timedelta。

        Returns:
            pd.Timestamp: 下一次唤醒时间。
        """
        return self.context.clock.now() + pd.Timedelta(delta)

    def wakeup_at(self, hour, minute=0):
        """返回当前时刻之后下一个 UTC hour:minute 的时刻。

        比如每天 08:00 唤醒一次，就返回 self.wakeup_at(8)。
        当前时刻正好是 08:00 时，返回的是明天的 08:00。

        Args:
            hour: 小时，0 到 23。
            minute: 分钟，0 到 59。

        Returns:
            pd.Timestamp: 下一次唤醒时间。
        """
        now = self.context.clock.now()

        # 今天这个时刻
        candidate = now.floor('1D') + pd.Timedelta(hours=hour, minutes=minute)

        # 已经过了就顺延到明天
        if candidate <= now:
            candidate += pd.Timedelta('1D')

        return candidate

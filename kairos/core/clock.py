"""统一时间服务。

所有运行环境都通过 Clock 提供当前时间，策略不直接调用系统时间，
以保证回测和实盘使用同一套策略代码。
"""
import pandas as pd

def _to_utc_timestamp(value) -> pd.Timestamp:
    """把时间输入统一转换为带 UTC 时区的 Timestamp。

字符串和无时区的 datetime 按 UTC 解释，带时区的会换算成 UTC。

    Args:
        value: 时间字符串、datetime 或 Timestamp。

    Returns:
        pd.Timestamp: 带 UTC 时区的 Timestamp。

    Raises:
        ValueError: 输入无法解析为时间。
    """
    ts = pd.Timestamp(value)

    if ts.tz is None:
        return ts.tz_localize('UTC')

    return ts.tz_convert('UTC')

class Clock:
    """时间服务接口。

策略只能通过 now() 读取当前时间，不能修改时间。
    """

    def now(self) -> pd.Timestamp:
        """返回当前 UTC 时间。

        Returns:
            pd.Timestamp: 带 UTC 时区的当前时间。
        """
        raise NotImplementedError


class LiveClock(Clock):
    """实盘环境的时钟，返回真实的当前时间。"""

    def now(self) -> pd.Timestamp:
        """返回真实的当前 UTC 时间。

        Returns:
            pd.Timestamp: 带 UTC 时区的当前时间。
        """
        return pd.Timestamp.now(tz='UTC')


class BacktestClock(Clock):
    """回测环境的时钟，返回由回测引擎推进的模拟时间。"""

    def __init__(self, start):
        """初始化模拟时钟。

        Args:
            start: 回测起始时间。字符串和无时区的 datetime 按 UTC 解释，
                带时区的会换算成 UTC。
        """
        self._now = _to_utc_timestamp(start)

    def now(self) -> pd.Timestamp:
        """返回当前模拟时间。

        Returns:
            pd.Timestamp: 带 UTC 时区的模拟时间。
        """
        return self._now

    def advance_to(self, moment) -> None:
        """把模拟时间推进到指定时刻。

        只能向前推进，不能倒退。

        Args:
            moment: 目标时间。字符串和无时区的 datetime 按 UTC 解释，
                带时区的会换算成 UTC。

        Raises:
            ValueError: moment早于当前模拟时间。
        """
        target = _to_utc_timestamp(moment)

        if target < self._now:
            raise ValueError(
                f"cannot move clock backwards: "
                f"current={self._now}, target={target}"
            )

        self._now = target
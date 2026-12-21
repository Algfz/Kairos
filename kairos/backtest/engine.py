"""回测引擎：按策略声明的唤醒时间推进回测时钟，驱动策略和交易。

引擎不认识任何具体策略，只调用 BaseStrategy 规定的方法；
具体策略由入口脚本导入后传进来。
"""
import heapq
import itertools

import pandas as pd


class BacktestEngine:
    """回测引擎。

    运行流程：

        1. 每个策略 on_start()，然后问 next_wakeup()，放进按时间排序的队列；
        2. 启动后先执行一次，让 on_start 里提交的初始目标落地；
        3. 取出队列里最早的唤醒时间，时钟跳过去；
        4. 唤醒这一时刻到期的所有策略，再问它们 next_wakeup()；
        5. trade.execute()：汇总、核验、下单；记一笔权益；
        6. 回到第 3 步，直到唤醒时间超过回测结束时间；
        7. 每个策略 on_stop()。

    Attributes:
        env: 回测环境。
        strategies: 策略实例列表。
        end: 回测结束时间（UTC）。
        equity_curve: 权益曲线，[(时间, 权益)]，运行过程中逐条追加。
        problems: 每次执行遇到的问题，[(时间, 问题列表)]。
    """

    def __init__(self, environment, strategies, end):
        """初始化回测引擎。

        Args:
            environment: 回测环境（BacktestEnvironment）。
            strategies: 策略实例列表。
            end: 回测结束时间。字符串按 UTC 解释，带时区时间会转换为 UTC。
        """
        self.env = environment
        self.strategies = list(strategies)
        self.end = self._to_utc(end)
        self.equity_curve = []
        self.problems = []
        # 给同一时刻的唤醒排先后，也避免队列比较策略对象
        self._counter = itertools.count()

    @staticmethod
    def _to_utc(value):
        """把时间输入统一转换成带 UTC 时区的 Timestamp。"""
        ts = pd.Timestamp(value)
        if ts.tzinfo is None:
            return ts.tz_localize('UTC')
        return ts.tz_convert('UTC')

    def _schedule(self, queue, strategy):
        """问策略下一次想什么时候醒，放进队列。返回 None 表示不再唤醒。"""
        next_time = strategy.next_wakeup()

        if next_time is None:
            return

        next_time = pd.Timestamp(next_time)
        now = self.env.clock.now()

        if next_time.tzinfo is None:
            raise ValueError(
                f'{type(strategy).__name__} 返回的唤醒时间不带时区: {next_time}')

        # 必须是未来的时间，否则策略会在同一时刻被反复唤醒
        if next_time <= now:
            raise ValueError(
                f'{type(strategy).__name__} 返回的唤醒时间 {next_time} '
                f'不晚于当前时间 {now}')

        # 队列元素是 (时间, 序号, 策略)；序号让同一时刻的先后固定
        heapq.heappush(queue, (next_time, next(self._counter), strategy))

    def _execute(self, time):
        """汇总、核验、下单，并记一笔权益。"""
        try:
            problems = self.env.trade.execute()
        except ValueError as error:
            # 有策略从未提交过目标时 Trade 不执行；记下来，不中断回测
            problems = [str(error)]

        if problems:
            self.problems.append((time, problems))

        self.equity_curve.append((time, self.env.account.equity()))

    def run(self):
        """运行回测。

        Returns:
            pd.DataFrame: 权益曲线，index 为时间（UTC），列 equity。
        """
        queue = []

        # 启动：每个策略先 on_start，再问下一次唤醒时间
        for strategy in self.strategies:
            strategy.on_start()
            self._schedule(queue, strategy)

        # 启动后先执行一次
        self._execute(self.env.clock.now())

        while queue:
            # 队列里最早的唤醒时间；超过回测结束时间就停
            time = queue[0][0]
            if time > self.end:
                break

            # 取出这一时刻到期的所有策略，一起唤醒，之后只执行一次
            due = []
            while queue and queue[0][0] == time:
                due.append(heapq.heappop(queue))

            # 时钟跳到这一时刻
            self.env.advance_to(time)

            for _, _, strategy in due:
                strategy.on_wakeup()
                self._schedule(queue, strategy)

            # 汇总、核验、下单，记一笔权益
            self._execute(time)

        # 结束
        for strategy in self.strategies:
            strategy.on_stop()

        if not self.equity_curve:
            return pd.DataFrame(
                columns=['equity'],
                index=pd.DatetimeIndex([], tz='UTC', name='time'))

        curve = pd.DataFrame(self.equity_curve, columns=['time', 'equity'])
        return curve.set_index('time')

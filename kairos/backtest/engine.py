"""回测引擎：按策略声明的唤醒时间推进回测时钟，驱动策略和交易。

引擎不认识任何具体策略，只调用 BaseStrategy 规定的方法；
具体策略由入口脚本导入后传进来。

用到的两个标准库：

    heapq     最小堆。每次取队首就是最早的时间，不需要把列表整体排序。
    itertools  用来生成递增序号，给同一时刻的唤醒排先后。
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

    队列里存的是 (时间, 序号, 策略) 三元组。堆按元组第一个元素比较，
    时间相同再比较第二个，所以序号同时决定同一时刻的先后，
    也避免队列去比较两个策略对象。

    Attributes:
        env: 回测环境。
        strategies: 策略实例列表。
        end: 回测结束时间（UTC）。
        equity_curve: 权益曲线，[(时间, 权益)]，运行过程中逐条追加。
        problems: 核验未通过的执行记录，[(时间, 问题列表)]。
        skipped: 有币被跳过的执行记录，[(时间, 跳过的品种列表)]。
    """

    def __init__(self, environment, strategies, end, on_sample=None):
        """初始化回测引擎。

        Args:
            environment: 回测环境（BacktestEnvironment）。
            strategies: 策略实例列表。
            end: 回测结束时间。字符串按 UTC 解释，带时区时间会转换为 UTC。
            on_sample: 可选回调，每次估值后用它记录当时的账户快照。
        """
        self.on_sample = on_sample
        self.env = environment
        # list(strategies) 把传进来的可迭代对象变成列表，方便反复遍历
        self.strategies = list(strategies)
        # 结束时间统一转成 UTC
        self.end = self._to_utc(end)
        # 每次执行记一行：什么时间、权益多少
        self.equity_curve = []
        # 每次执行遇到什么问题；空列表表示一切正常
        self.problems = []
        # 每次执行跳过了哪些取不到成交价的币；空列表表示没有被跳过的币
        self.skipped = []
        # 给同一时刻的唤醒排先后，也避免队列比较策略对象
        # count() 每次 next() 返回 0、1、2、3……
        self._counter = itertools.count()

    @staticmethod
    def _to_utc(value):
        """把时间输入统一转换成带 UTC 时区的 Timestamp。"""
        ts = pd.Timestamp(value)
        if ts.tzinfo is None:
            # 无时区的输入按 UTC 解释
            return ts.tz_localize('UTC')
        # 带时区的输入换算成 UTC
        return ts.tz_convert('UTC')

    def _schedule(self, queue, strategy):
        """问策略下一次想什么时候醒，放进队列。返回 None 表示不再唤醒。"""
        next_time = strategy.next_wakeup()

        # 策略返回 None 表示不再唤醒，不用放进队列
        if next_time is None:
            return

        next_time = pd.Timestamp(next_time)
        now = self.env.clock.now()

        # 唤醒时间必须带时区，否则和 UTC 的时钟无法比较
        if next_time.tzinfo is None:
            raise ValueError(
                f'{type(strategy).__name__} 返回的唤醒时间不带时区: {next_time}')

        # 必须是未来的时间，否则策略会在同一时刻被反复唤醒
        if next_time <= now:
            raise ValueError(
                f'{type(strategy).__name__} 返回的唤醒时间 {next_time} '
                f'不晚于当前时间 {now}')

        # 队列元素是 (时间, 序号, 策略)；序号让同一时刻的先后固定
        # heappush 把新元素放进堆里，保持队首永远是时间最早的
        heapq.heappush(queue, (next_time, next(self._counter), strategy))

    def _execute(self, time):
        """汇总、核验、下单，并记一笔权益。"""
        try:
            # Trade 汇总所有策略的目标，核验后交给执行器下单；
            # 返回 (硬错误, 跳过的品种)，两者都为空表示一切正常
            problems, skipped = self.env.trade.execute()
        except ValueError as error:
            # 有策略从未提交过目标时 Trade 不执行；记下来，不中断回测
            problems, skipped = [str(error)], []

        if problems:
            # 核验未通过：整轮没有交易，记下原因
            self.problems.append((time, problems))

        if skipped:
            # 个别币取不到成交价被跳过：其余币照常交易，记下跳过了谁
            self.skipped.append((time, skipped))

        # 不管有没有交易，都记一笔权益
        equity = self.env.account.equity()
        self.equity_curve.append((time, equity))
        # 只观察已经完成的这一轮，不为报告额外唤醒策略或执行交易。
        if self.on_sample is not None:
            self.on_sample(self.env.clock.now(), equity, self.env.account)

    def run(self):
        """运行回测。

        Returns:
            pd.DataFrame: 权益曲线，index 为时间（UTC），列 equity。
        """
        # 按时间排序的队列，队首永远是最早的唤醒时间
        queue = []

        # 启动：每个策略先 on_start，再问下一次唤醒时间
        for strategy in self.strategies:
            strategy.on_start()
            self._schedule(queue, strategy)

        # 启动后先执行一次，让 on_start 里提交的初始目标落地
        self._execute(self.env.clock.now())

        # 队列非空就继续：还有策略等着被唤醒
        while queue:
            # 队首就是最早的唤醒时间；超过回测结束时间就停
            time = queue[0][0]
            if time > self.end:
                break

            # 取出这一时刻到期的所有策略，一起唤醒，之后只执行一次。
            # 不合并的话，A 用新目标、B 用旧目标会先调一次仓，
            # B 提交后又调一次，多付手续费。
            due = []
            while queue and queue[0][0] == time:
                due.append(heapq.heappop(queue))

            # 时钟跳到这一时刻；之后策略读到的数据受这个时刻限制
            self.env.advance_to(time)

            for _, _, strategy in due:
                strategy.on_wakeup()
                # 每次唤醒后再问一次下次什么时候醒
                self._schedule(queue, strategy)

            # 汇总、核验、下单，记一笔权益
            self._execute(time)

        # 结束：队列空了，或者最早的唤醒时间已经超过回测结束时间
        for strategy in self.strategies:
            strategy.on_stop()

        # 没有任何执行记录时返回空表，列名和正常情况一致
        if not self.equity_curve:
            return pd.DataFrame(
                columns=['equity'],
                index=pd.DatetimeIndex([], tz='UTC', name='time'))

        # 把 [(时间, 权益), ...] 变成 DataFrame，再把时间设为 index
        curve = pd.DataFrame(self.equity_curve, columns=['time', 'equity'])
        return curve.set_index('time')

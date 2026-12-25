"""回测主程序：F5 直接运行。

这个文件只做装配：读 config/backtest.toml，建环境，按配置导入并创建策略，
跑引擎，输出结果。循环逻辑在 kairos.backtest.engine.BacktestEngine 里。

用到的标准库：

    importlib  按字符串名字导入模块，让配置里写类路径就能创建策略。
    tomllib    读 TOML 配置文件。
"""
import importlib
import tomllib
from datetime import datetime
from pathlib import Path
from time import perf_counter

import pandas as pd

from kairos.backtest.engine import BacktestEngine
from kairos.backtest.report import ReportRecorder, write_report
from kairos.core.environment import BacktestEnvironment
from kairos.core.strategy import BaseStrategy

# 配置文件和输出目录都相对这个文件所在的位置，不依赖当前工作目录。
# Path(__file__).parent 就是这个 backtest.py 所在的目录。
CONFIG_PATH = Path(__file__).parent / 'config' / 'backtest.toml'
RUNS_DIR = Path(__file__).parent / 'runs'


def format_duration(seconds):
    """把秒数写成便于阅读的时长，例如 '12 分 05 秒'、'1 小时 02 分'。

    Args:
        seconds: 时长（秒）。

    Returns:
        str: 格式化后的时长。
    """
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)

    if hours:
        return f'{hours} 小时 {minutes:02d} 分'
    if minutes:
        return f'{minutes} 分 {secs:02d} 秒'
    return f'{secs} 秒'


class Progress:
    """回测进度提示。

    引擎每执行完一轮（启动一次 + 每次唤醒）调用一次 update。
    第一轮必定打印一行，之后每隔 interval 秒才打印，避免输出过多。
    """

    def __init__(self, end, label='', interval=30.0):
        """初始化进度提示。

        Args:
            end: 回测结束时间，用来计算时间进度和预计剩余时间。
            label: 每行开头的前缀，例如 '回测'、'独立对照 1/3'。
            interval: 两次打印之间至少间隔多少秒，默认 30。
        """
        self.end = pd.Timestamp(end)
        if self.end.tzinfo is None:
            self.end = self.end.tz_localize('UTC')
        self.label = label
        self.interval = interval
        self.count = 0
        self.printed = 0
        self.last_printed = 0.0
        self.started = perf_counter()
        self.start_time = None

    def update(self, time, equity, account):
        """执行完一轮后调用；到了打印时机就输出一行。

        Args:
            time: 当前模拟时间。
            equity: 当前账户权益。
            account: 虚拟账户。
        """
        self.count += 1
        if self.start_time is None:
            self.start_time = time

        now = perf_counter()

        # 第一轮必定打印；之后每隔 interval 秒才打印
        if self.printed and now - self.last_printed < self.interval:
            return
        self.last_printed = now
        self.printed += 1

        # 时间进度：当前模拟时间在回测区间里的位置
        total = (self.end - self.start_time).total_seconds()
        done = (time - self.start_time).total_seconds()
        percent = min(1.0, done / total) if total > 0 else 1.0

        # 只在要打印时统计持仓数量
        longs = sum(1 for qty in account.positions.values() if qty > 0)
        shorts = sum(1 for qty in account.positions.values() if qty < 0)

        elapsed = now - self.started
        line = (f'{self.label}进度 {percent:6.1%} | {time:%Y-%m-%d %H:%M} | '
                f'权益 {equity:,.2f} U | 多 {longs} 空 {shorts} | '
                f'累计成交 {account.order_count} 笔 | 已用 {format_duration(elapsed)}')

        # 按已用时间和进度估算还要多久
        if 0 < percent < 1:
            remaining = elapsed / percent * (1 - percent)
            line += f' | 预计剩余 {format_duration(remaining)}'

        print(line, flush=True)

    def finish(self):
        """回测结束后输出一行汇总。"""
        elapsed = perf_counter() - self.started
        print(f'{self.label}完成：共执行 {self.count} 次，用时 {format_duration(elapsed)}', flush=True)


def load_config():
    """读取回测配置。

    Returns:
        dict: 完整的配置，含 'backtest' 和 'strategies' 两项。
    """
    # TOML 要按二进制方式打开，tomllib.load 读出来是字典
    # 没有本地配置时使用示例配置，让 clone 仓库的人无需改配置即可试跑。
    path = CONFIG_PATH if CONFIG_PATH.exists() else CONFIG_PATH.with_name('backtest.example.toml')
    with open(path, 'rb') as file:
        return tomllib.load(file)


def build_strategy(strategy_config, env):
    """按配置创建一个策略。

    配置里的 class 是策略类的路径：模块路径.类名，
    例如 'strategies.buy_and_hold.BuyAndHold'。

    Args:
        strategy_config: 一条策略配置，含 id、class、weight，可选 params。
        env: 回测环境。

    Returns:
        BaseStrategy: 策略实例。

    Raises:
        TypeError: class 指向的类不是 BaseStrategy 的子类。
    """
    # rsplit('.', 1) 从右边按点切一次：
    # 'strategies.buy_and_hold.BuyAndHold'
    # → module_name = 'strategies.buy_and_hold'
    # → class_name  = 'BuyAndHold'
    module_name, class_name = strategy_config['class'].rsplit('.', 1)

    # 按字符串名字导入模块，再从这个模块里取出类
    module = importlib.import_module(module_name)
    strategy_class = getattr(module, class_name)

    # 路径指向的东西必须是类，而且是 BaseStrategy 的子类
    if not (isinstance(strategy_class, type) and issubclass(strategy_class, BaseStrategy)):
        raise TypeError(f'{strategy_config["class"]} 不是 BaseStrategy 的子类')

    # 策略的 Context：id 和资金权重在这里注册到 Trade
    context = env.create_context(strategy_config['id'], strategy_config['weight'])

    # 传给策略构造函数的参数。TOML 里的数组读出来是列表，
    # 而品种要当字典的键用，所以把列表转成元组
    params = {name: tuple(value) if isinstance(value, list) else value
              for name, value in strategy_config.get('params', {}).items()}

    # strategy_class(context, **params) 等价于 strategy_class(context, symbol=..., fraction=...)
    return strategy_class(context, **params)


def build_strategies(config, env):
    """创建配置里的所有策略。

    Args:
        config: 完整的回测配置。
        env: 回测环境。

    Returns:
        list: 策略实例列表。
    """
    # config['strategies'] 是 [[strategies]] 各条配置组成的列表
    return [build_strategy(item, env) for item in config['strategies']]


def report(curve, initial_cash, problems, skipped):
    """打印回测结果。

    Args:
        curve: 权益曲线，index 为时间，列 equity。
        initial_cash: 初始资金。
        problems: 核验未通过的执行记录，[(时间, 问题列表)]。
        skipped: 有币被跳过的执行记录，[(时间, 跳过的品种列表)]。
    """
    equity = curve['equity']
    # 最后一条权益就是回测结束时的权益
    final = equity.iloc[-1]
    total_return = final / initial_cash - 1
    # 最大回撤：每个时刻相对此前最高点跌了多少，取最深的那个
    # cummax() 是"到这一时刻为止的最高值"；equity / 最高值 - 1 是回撤
    drawdown = (equity / equity.cummax() - 1).min()

    # 权益曲线第一行是启动那一次，之后每次调仓一行
    print(f'唤醒批次（不含启动）: {len(equity) - 1}')
    print(f'最终权益: {final:,.2f} U')
    print(f'总收益:   {total_return:.2%}')
    print(f'最大回撤: {drawdown:.2%}')

    notes = problems + skipped
    if notes:
        print(f'\n有 {len(problems)} 次核验未通过、{len(skipped)} 次有个别币被跳过，前几条：')
        for time, items in notes[:5]:
            print(f'  {time}  {items}')


def save(curve):
    """把权益曲线存到 runs/。

    Args:
        curve: 权益曲线。
    """
    # 目录不存在就创建；存在就什么都不做
    RUNS_DIR.mkdir(exist_ok=True)

    # 文件名里带当前时间，避免覆盖上一次的输出
    path = RUNS_DIR / f'equity_{datetime.now():%Y%m%d_%H%M%S_%f}.csv'
    curve.to_csv(path)
    print(f'\n权益曲线已保存: {path}')
    return path


def compare_strategies(config, curve, problems):
    """为报告生成顶层策略的独立对照结果。

    对照方式是：把配置里的每个顶层策略单独拿出来，用相同的回测设置
    （起止时间、初始资金、执行器参数）各跑一遍，并把它当作权重 1.0、
    独占一个账户的策略。独跑结果只用来横向比较策略本身，不是组合收益
    归因，也不反映它在组合里实际贡献了多少盈亏。

    两个捷径：

    - 配置里只有一个策略且 weight 为 1 时，它的独跑就等于组合回测，直接
      复用传入的 curve，不再重跑；前提是组合回测没有核验未通过。
    - [report] 里的 compare_strategies 为 false 时整体跳过，返回空列表。

    某个策略独跑失败（导入失败、参数不对、核验有问题等）不会影响其他策略，
    也不会影响已经完成的组合回测结果；失败的策略只记录错误信息。

    Args:
        config: 完整的回测配置，含 'backtest'、'strategies'，可选 'report'。
        curve: 组合回测的权益曲线，index 为时间，列 equity。
        problems: 组合回测中核验未通过的执行记录，[(时间, 问题列表)]。

    Returns:
        list[dict]: 每个顶层策略一条记录，含 id、weight 和 points
        （[(时间, 权益)]）；失败的策略含 error，points 为空。
        跳过对照时返回空列表。
    """
    items = config['strategies']
    result = []
    if not config.get('report', {}).get('compare_strategies', True):
        return result
    for index, item in enumerate(items, 1):
        if len(items) == 1 and item['weight'] == 1:
            if problems:
                result.append(dict(id=item['id'], error=f'运行出现 {len(problems)} 次执行问题', points=[]))
                continue
            solo = curve  # 相同初始资金、相同权重和参数，无需重新运行
        else:
            settings = config['backtest']
            env = BacktestEnvironment(settings)
            try:
                strategy = build_strategy({**item, 'weight': 1.0}, env)
                # 独立回测也可能很慢，同样打印进度
                label = f'独立对照 {index}/{len(items)}'
                print(f'{label}：策略 {item["id"]}', flush=True)
                solo_progress = Progress(settings['end'], label=label + ' ')
                runner = BacktestEngine(env, [strategy], settings['end'], on_sample=solo_progress.update)
                solo = runner.run()
                solo_progress.finish()
                if runner.problems:
                    raise ValueError(f'独立运行出现 {len(runner.problems)} 次核验问题')
            except Exception as error:
                # 辅助对照失败不应抹掉已经完成的组合回测结果。
                result.append(dict(id=item['id'], error=str(error), points=[]))
                continue
            finally:
                env.close()
        result.append(dict(id=item['id'], weight=item['weight'], points=[
            [str(t).replace(' ', 'T'), float(v)] for t, v in solo['equity'].items()]))
    return result


def main():
    """运行一次回测。"""
    if not CONFIG_PATH.exists():
        print(f'未找到 {CONFIG_PATH}，本次使用示例配置。')
    config = load_config()
    # [backtest] 这一节：起止时间、初始资金、可选的执行器参数
    backtest = config['backtest']

    # 1. 建环境：时钟、数据服务、账户、执行器、Trade
    env = BacktestEnvironment(backtest)

    try:
        # 2. 按配置建策略
        strategies = build_strategies(config, env)

        # 3. 跑引擎；每执行一轮记录一次账户快照并打印进度
        recorder = ReportRecorder()
        progress = Progress(backtest['end'], label='回测 ')
        print(f'开始回测：{len(strategies)} 个策略，'
              f'{backtest["start"]} → {backtest["end"]}；首次读取行情可能需要一些时间', flush=True)

        def on_sample(time, equity, account):
            recorder.record(time, equity, account)
            progress.update(time, equity, account)

        engine = BacktestEngine(env, strategies, end=backtest['end'], on_sample=on_sample)
        curve = engine.run()
        progress.finish()
        problems = engine.problems
        skipped = engine.skipped
        report(curve, backtest['initial_cash'], problems, skipped)
        csv_path = save(curve)
        html_path = csv_path.with_suffix('.html')
        print('正在生成报告（多策略时会逐个独立回测做对照）…', flush=True)
        # 报告的运行记录同时显示核验未通过和有币被跳过的执行
        write_report(html_path, config, recorder.rows, problems + skipped, env.account.events,
                     compare_strategies(config, curve, problems))
        print(f'交互报告（浏览器打开）: {html_path}')
    finally:
        # 无论成功还是出错，都清空数据缓存
        env.close()


# 只有直接运行这个文件时才执行 main()；
# 被别的文件 import 时，只定义函数和常量，不触发回测。
if __name__ == '__main__':
    main()

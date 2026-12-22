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

from kairos.backtest.engine import BacktestEngine
from kairos.backtest.report import ReportRecorder, write_report
from kairos.core.environment import BacktestEnvironment
from kairos.core.strategy import BaseStrategy

# 配置文件和输出目录都相对这个文件所在的位置，不依赖当前工作目录。
# Path(__file__).parent 就是这个 backtest.py 所在的目录。
CONFIG_PATH = Path(__file__).parent / 'config' / 'backtest.toml'
RUNS_DIR = Path(__file__).parent / 'runs'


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


def report(curve, initial_cash, problems):
    """打印回测结果。

    Args:
        curve: 权益曲线，index 为时间，列 equity。
        initial_cash: 初始资金。
        problems: 引擎记录的问题列表。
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

    if problems:
        print(f'\n有 {len(problems)} 次执行遇到问题，前几条：')
        for time, items in problems[:5]:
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
    """独立运行顶层策略，各占独立账户的 100%；不把独跑结果当成组合归因。"""
    items = config['strategies']
    result = []
    if not config.get('report', {}).get('compare_strategies', True):
        return result
    for item in items:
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
                runner = BacktestEngine(env, [strategy], settings['end'])
                solo = runner.run()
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

        # 3. 跑引擎
        recorder = ReportRecorder()
        engine = BacktestEngine(env, strategies, end=backtest['end'], on_sample=recorder.record)
        curve = engine.run()
        problems = engine.problems
        report(curve, backtest['initial_cash'], problems)
        csv_path = save(curve)
        html_path = csv_path.with_suffix('.html')
        write_report(html_path, config, recorder.rows, problems, env.account.events,
                     compare_strategies(config, curve, problems))
        print(f'交互报告（浏览器打开）: {html_path}')
    finally:
        # 无论成功还是出错，都清空数据缓存
        env.close()


# 只有直接运行这个文件时才执行 main()；
# 被别的文件 import 时，只定义函数和常量，不触发回测。
if __name__ == '__main__':
    main()

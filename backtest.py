"""回测主程序：F5 直接运行。

这个文件只做装配：读 config/backtest.toml，建环境，按配置导入并创建策略，
跑引擎，输出结果。循环逻辑在 kairos.backtest.engine.BacktestEngine 里。
"""
import importlib
import tomllib
from datetime import datetime
from pathlib import Path

from kairos.backtest.engine import BacktestEngine
from kairos.core.environment import create_environment
from kairos.core.strategy import BaseStrategy

# 配置文件和输出目录都相对这个文件所在的位置，不依赖当前工作目录
CONFIG_PATH = Path(__file__).parent / 'config' / 'backtest.toml'
RUNS_DIR = Path(__file__).parent / 'runs'


def load_config():
    """读取回测配置。

    Returns:
        dict: 完整的配置，含 'backtest' 和 'strategies' 两项。
    """
    with open(CONFIG_PATH, 'rb') as file:
        return tomllib.load(file)


def build_strategy(strategy_config, env):
    """按配置创建一个策略。

    配置里的 class 是策略类的路径：模块路径.类名，
    例如 'strategies.fixed_allocation.FixedAllocation'。

    Args:
        strategy_config: 一条策略配置，含 id、class、weight，可选 params。
        env: 回测环境。

    Returns:
        BaseStrategy: 策略实例。

    Raises:
        TypeError: class 指向的类不是 BaseStrategy 的子类。
    """
    # 把类路径拆成模块路径和类名，再导入
    module_name, class_name = strategy_config['class'].rsplit('.', 1)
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

    return strategy_class(context, **params)


def build_strategies(config, env):
    """创建配置里的所有策略。

    Args:
        config: 完整的回测配置。
        env: 回测环境。

    Returns:
        list: 策略实例列表。
    """
    return [build_strategy(item, env) for item in config['strategies']]


def report(curve, initial_cash, problems):
    """打印回测结果。

    Args:
        curve: 权益曲线，index 为时间，列 equity。
        initial_cash: 初始资金。
        problems: 引擎记录的问题列表。
    """
    equity = curve['equity']
    final = equity.iloc[-1]
    total_return = final / initial_cash - 1
    # 最大回撤：每个时刻相对此前最高点跌了多少，取最深的那个
    drawdown = (equity / equity.cummax() - 1).min()

    # 权益曲线第一行是启动那一次，之后每次调仓一行
    print(f'调仓次数: {len(equity) - 1}')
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
    RUNS_DIR.mkdir(exist_ok=True)

    path = RUNS_DIR / f'equity_{datetime.now():%Y%m%d_%H%M%S}.csv'
    curve.to_csv(path)
    print(f'\n权益曲线已保存: {path}')


def main():
    """运行一次回测。"""
    config = load_config()
    backtest = config['backtest']

    # 1. 建环境：时钟、数据服务、账户、执行器、Trade
    env = create_environment('backtest', backtest)

    try:
        # 2. 按配置建策略
        strategies = build_strategies(config, env)

        # 3. 跑引擎
        engine = BacktestEngine(env, strategies, end=backtest['end'])
        curve = engine.run()
        problems = engine.problems
    finally:
        # 无论成功还是出错，都清空数据缓存
        env.close()

    # 4. 输出结果
    report(curve, backtest['initial_cash'], problems)
    save(curve)


if __name__ == '__main__':
    main()

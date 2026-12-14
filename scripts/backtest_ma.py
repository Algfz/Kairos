import pandas as pd
import matplotlib.pyplot as plt

df = pd.read_csv(r'C:\D\quant\B\data\coin-binance-swap-candle-csv-1h\SOL-USDT.csv',
                 encoding='gbk', skiprows=1, parse_dates=['candle_begin_time'])
df = df.set_index('candle_begin_time')

daily = df['close'].resample('1D').last()
daily_ret = daily.pct_change(fill_method=None)

ma = daily.rolling(24).mean()
signal = (daily > ma).astype(int)  # 请详细讲解这一行的语法结构
position = signal.shift(1).fillna(0) # position是什么意思?positon看上去只是把signal偏移了一行

strategy = position * daily_ret # 这一行我直接抄的，我完全不知道是什么意思
# 写不下去了

equity = (1 + strategy.fillna(0)).cumprod()
bh = (1 + daily_ret.fillna(0)).cumprod()
print(equity.iloc[-1], bh.iloc[-1])
# pd.DataFrame({'策略': equity, '买入持有': bh}).plot()
# plt.show()

#计算最大回撤
dd_strategy = equity / equity.cummax() - 1
dd_bh = bh / bh.cummax() - 1
max_dd_strategy = dd_strategy.min()
max_dd_bh = dd_bh.min()
print('最大回撤: ', max_dd_strategy, max_dd_bh, '\n')
print('最大回撤日: ', dd_strategy.idxmin(), dd_bh.idxmin(), '\n')


# 数交易次数
flips = position.diff().abs().sum()
print('交易次数:' , flips, '\n')

fee = 0.0005
flips = position.diff().abs()
strategy_net = strategy - flips * fee # python的语法好随意啊
equity_net = (1 + strategy_net.fillna(0)).cumprod()
dd_net = equity_net / equity_net.cummax() - 1
print('扣费后: ', equity_net.iloc[-1], '最大回撤: ', -dd_net.min())

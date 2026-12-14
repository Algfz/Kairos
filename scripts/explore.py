import pandas as pd
import matplotlib.pyplot as plt

# 读取C:\D\quant\B\data\coin-binance-swap-candle-csv-1h\BTC-USDT.csv
df = pd.read_csv(r'C:\D\quant\B\data\coin-binance-swap-candle-csv-1h\BTC-USDT.csv',
                 encoding='gbk', skiprows=1, parse_dates=['candle_begin_time'])

# print('df.shape:', df.shape, '\ndf.columns.tolist:', df.columns.tolist(), '\ndf.info:', 
#       df.info(), '\ndf.head:\n', df.head(3), '\ndf.tail:\n', df.tail(3))

df = df.set_index('candle_begin_time')

# print('\ndf.index: ', df.index, '\n')
# print('df.index[0]: ', df.index[0], '\n')
# print('df.index[-1]: ', df.index[-1], '\n')
# print('df.index.is_montonic_increasing: ', df.index.is_monotonic_increasing, '\n')
# print('df.index.has_duplicates: ', df.index.has_duplicates, '\n')
# print('pd.infer_freq(df.index): ', pd.infer_freq(df.index), '\n')

# 计算收益率
df['ret'] = df['close'] / df['close'].shift(1) - 1
# df['ret2'] = df['close'].pct_change(fill_method=None)

# print('rest.isna().sum(): ', df['ret'].isna().sum(), '\n', 
#       'ret.max(): ', df['ret'].max(), '\n',
#       'ret.idmax(): ', df['ret'].idxmax(), '\n',
#       'ret.min(): ', df['ret'].min(), '\n',
#       'ret.idxmin(): ', df['ret'].idxmin(), '\n',
#       'ret.describe(): ', df['ret'].describe(), '\n')

#
daily = df['close'].resample('1D').last()
daily_ret = daily.pct_change(fill_method=None)
# print('daily_ret.describe(): ', daily_ret.describe(), '\n')

growth = 1 + daily_ret.fillna(0)
equality = growth.cumprod()
print('growth.head(): ', growth.head(), '\n')
equality.plot()
plt.show()

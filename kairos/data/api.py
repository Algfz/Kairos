import pandas as pd


#获取多币宽表(返回：index 为时间，columns 为 symbol，值为 field。)
def get_panel(interval: str,
              field: str,
              start: str | datetime,
              end: str | datetime,
              symbol: list[str] | None = None,
              exchange: str = 'binance',
              market: str = 'um'):

    # -> pd.dataframe

#获取区间资金费率(返回该区间内每一次资金费率结算记录，不是 K 线频率。)
def get_fundings(symbol: str,
                 start: str | datetime,
                 end: str | datetime,
                 exchange: str = 'binance',
                 market: str = 'um'):

    # -> pd.dataframe

#查询某时刻的最新资金费率(实盘便捷接口。at=None 表示当前时间；回测必须显式传历史时刻。)
def get_latest_funding(symbol: str,
                       at: str | datetime | None = None,
                       exchange: str = 'binance',
                       market: str = 'um'):

    # -> float | None


#写入或更新资金费率(与 upsert_bars 同理，只是数据表不同。)
def upsert_fundings(df: pd.dataframe,
                    symbol: str,
                    exchange: str = 'binance',
                    market: str = 'um'):

    # -> None


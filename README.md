#

## Todo

- [] 新旧列不一致：现在 pd.concat([old, df]) 遇到列不同，会自动补 NaN 或多出列。第一版可以接受，但要保证导入器和下载器总是产出同一套列。
- [] 临时文件名：TESTUSDT.parquet.tmp.parquet 能用，也不算错，只是 TESTUSDT.tmp.parquet 更清爽一点。
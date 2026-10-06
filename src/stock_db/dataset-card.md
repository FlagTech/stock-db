---
language:
  - zh
tags:
  - taiwan
  - stocks
  - sqlite
---

# 台股上市普通股 SQLite 資料庫

來源為臺灣證券交易所與公開資訊觀測站。2013 年起的上市普通股資料；不含上櫃、ETF、權證及特別股。`stock.db` 為 SQLite，`manifest.json` 記錄校驗值、各表筆數、最新完整交易日與財報期間。

程式與每日更新紀錄：https://github.com/FlagTech/stock-db

## Colab 下載與分析

```python
!pip -q install huggingface_hub

from huggingface_hub import HfApi, hf_hub_download
import sqlite3
import pandas as pd

repo_id = "{{REPO_ID}}"
revision = HfApi().repo_info(repo_id, repo_type="dataset").sha
path = hf_hub_download(repo_id, "stock.db", repo_type="dataset", revision=revision)
with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
    prices = pd.read_sql_query(
        'SELECT 日期, 收盤價, 還原收盤價, 成交股數 FROM 日頻 '
        'WHERE 股號=? AND 日期>=? ORDER BY 日期',
        conn, params=("2330", "2024-01-01"),
    )
prices.head()
```

請記錄 `revision` 以重現分析結果。私人資料集需要先登入。

## 資料表與單位

- 公司：最新上市公司名單、產業、股本與市值。
- 日頻：行情、估值、法人、融資融券、還原收盤價。成交股數與法人為股；融資融券為張；成交金額為元。
- 季頻：單季損益與 EPS；季頻累計保留官方年初累計值。財報金額為千元，EPS 為元。
- 月營收：當月、同比、環比與官方累計值，金額為千元。
- 除權息、股本變動：計算還原價的事件。
- 交易日、抓取紀錄：來源狀態及涵蓋範圍。

## 更新與限制

預定每日台北時間 19:00 更新；排程可能延遲，實際涵蓋請以 manifest 為準。更新失敗不取代上一個已驗證版本。

- 未公告的月份或季度不會提前收錄，官方缺值保持 NULL。
- 新除權息或股本事件會重算歷史還原價，因此不同發布版本的歷史還原價可能不同。
- 公司表只涵蓋目前上市公司；歷史行情包含部分已下市公司，回測需注意倖存者偏誤。
- 財報未保存逐筆公告時間，不能僅依季度標記當作當時已知資訊。
- 月營收加總與年報可能因更正、合併範圍及停業單位而不同；不強行改值使兩者相等。
- 11 個早年週六交易日的法人筆數偏低，已在 2026-10-02 逐日核對官方值一致。
- 僅供研究與教學。資料權利與使用條件以官方來源公告為準，本專案不宣稱額外授予原始資料權利。

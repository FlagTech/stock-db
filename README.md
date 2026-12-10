# stock-db

以證交所與公開資訊觀測站官方資料建立台股上市普通股 SQLite 資料庫。

資料庫下載與 Colab 範例：https://huggingface.co/datasets/kknono668/stock-db

## ETF 資料

ETF 合併版本另含上市、上櫃及已下市商品的已取得行情、官方事件、正式淨值、折溢價與已核實還原價。這不代表所有歷史資料完整；普通股的 `complete_through` 不代表 ETF 全部表的資料日期。

請查閱 `manifest.etf.coverage`、`manifest.etf.limitations` 與資料庫的 `ETF發布限制`、`ETF資料缺漏`、`ETF配息資料狀態`、`ETF還原未完成`。配息未知使用 `NULL`，不當作零；原始已知事件保留。只有 `ETF還原價.可用=1` 可供價格還原分析，該價格並非配息再投資總報酬。歷史淨值不估值，公告時間未知保持 `NULL`。首末行情觀測日不取代官方掛牌或最後交易日。

每日發布在普通股更新後執行 ETF 增量：現行名單、官方交易日行情、配息及分割報表、近期正式淨值與折溢價。已核實區間重算還原價；新分割的比例／停牌日期或事件來源未核實時，保留原始觀測並將受影響還原價設為不可用。淨值會重查近期日期，避免把當晚尚未出齊的資料永久標記完成。來源封鎖或解析失敗會停止整次發布，保留上一個線上版本。ETF 資料日期與缺漏仍須另核對，不能把普通股最新交易日當作 ETF 全表完整日期。

配息公告年度可能早於除息年度，因此公告查詢涵蓋歷史年度後，再按實際除息日篩選。若完整適用範圍的官方報表不再包含舊事件，原始紀錄仍保留，但受影響還原價會撤銷可用標記並列入待核實，避免沿用失效事件。

## 每日發布

GitHub Actions 每日台北時間 **19:00** 執行，也可在 Actions 手動執行。排程可能延遲。下載 Hugging Face 上次發布的資料庫，补抓中斷期間全部交易日、更新近期資料、檢查並以單一 commit 發布 `stock.db`、`manifest.json` 與資料集說明。失敗時不改動線上的上一版。

手動執行可勾選 `validate_only`，僅測試從 Hugging Face 下載及資料驗證，適合交易日尚未收盤或初次設定時確認環境。每日排程仍會執行完整更新。

在 GitHub 的 Settings → Secrets and variables → Actions 設定：

- Secret `HF_TOKEN`：有權寫入目標 Dataset 的 Hugging Face Token。
- Variable `HF_REPO_ID`：例如 `kknono668/stock-db`，使用實際目標 Dataset 名稱。

首次須先建立 Dataset 並上傳完整歷史快照，Action 不會從空資料庫重抓歷史。若中斷多個月，也會依抓取紀錄補齊未完成的月份與季度。

```bash
uv sync --locked
uv run python -m stock_db.publish prepare --repo-id kknono668/stock-db --db /path/to/stock.db --end 2026-10-01
uv run python -m stock_db.publish upload --repo-id kknono668/stock-db
```

請透過環境變數或 `hf auth login` 設定憑證，不將 token 寫入程式或版本庫。

## 本機抓取

```bash
uv run stock-db build --start 2013-01-01
uv run stock-db update
uv run stock-db check
```

完整欄位與抓取規則見 AGENT.md。每日發布另有嚴格檢查，抓取失敗、涵蓋缺口、未完成還原價、主鍵錯誤、來源收盤價不一致與季頻加總錯誤會阻止上傳。一般 `check` 的月報／年報口徑差異與股票數量提醒會保留在日誌，不能僅以退出碼判定資料品質。

網路來源封鎖、尚未出表或 GitHub runner 無法連線時，工作流程會失敗並保留上次發布，下一次補抓。不要密集重試或繞過封鎖。GitHub Hosted Runner 每次為新的環境，不將資料庫 cache 當作可靠來源。

公開儲存庫的 schedule 長期無活動可能被 GitHub 停用；請定期查看 Actions 是否啟用。資料來源條件、缺值、倖存者偏誤與月報／年報口徑差異見 Hugging Face Dataset Card。

期貨 ETF 正式淨值另支援元大官方基金頁的 11 檔期貨 ETF 歷史資料（黃金、石油及已核實目錄中的相關商品／外匯類別），以原始淨值日期及臺幣幣別入庫，公告時間未知保留 NULL。與既有獨立來源重疊值不符時停止發布；即時估計淨值不作正式淨值。

街口銅及布蘭特正2兩檔期貨 ETF 另依官方基金身分與歷史淨值介面更新。僅使用正式淨值，保留反分割前後原始值，不以盤中估值、收盤價或目前不配息政策回推歷史。

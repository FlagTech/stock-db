-- stock-db 資料表定義（欄位說明見 CLAUDE.md 第四節）
-- 日期一律為西元 YYYY-MM-DD；財報與月營收單位為新台幣千元。

CREATE TABLE IF NOT EXISTS 公司 (
    股號       TEXT PRIMARY KEY,
    股名       TEXT,
    公司名稱   TEXT,
    市場別     TEXT,
    產業別     TEXT,
    上市日期   TEXT,
    實收資本額 INTEGER,          -- 元
    已發行股數 INTEGER,          -- 普通股股數
    市值       INTEGER,          -- 已發行股數 × 最新收盤價（元），程式計算
    資料日期   TEXT              -- OpenAPI 出表日期
);

CREATE TABLE IF NOT EXISTS 日頻 (
    股號           TEXT NOT NULL,
    日期           TEXT NOT NULL,
    開盤價         REAL,
    最高價         REAL,
    最低價         REAL,
    收盤價         REAL,
    成交股數       INTEGER,      -- 股
    成交金額       INTEGER,      -- 元
    還原收盤價     REAL,         -- 向後調整，最新一天等於收盤價
    殖利率         REAL,         -- %
    本益比         REAL,
    股價淨值比     REAL,
    外資買賣超     INTEGER,      -- 股
    投信買賣超     INTEGER,      -- 股
    自營商買賣超   INTEGER,      -- 股
    三大法人買賣超 INTEGER,      -- 股
    融資買進       INTEGER,      -- 張
    融資賣出       INTEGER,      -- 張
    融資餘額       INTEGER,      -- 張
    融券賣出       INTEGER,      -- 張
    融券買進       INTEGER,      -- 張
    融券餘額       INTEGER,      -- 張
    PRIMARY KEY (股號, 日期)
);
CREATE INDEX IF NOT EXISTS 日頻_日期 ON 日頻 (日期);

-- 單季數字（由 季頻累計 相減而得），單位千元，每股盈餘為元
CREATE TABLE IF NOT EXISTS 季頻 (
    股號       TEXT NOT NULL,
    年度       INTEGER NOT NULL,
    季度       INTEGER NOT NULL,
    營業收入   INTEGER,
    營業毛利   INTEGER,
    營業費用   INTEGER,
    營業利益   INTEGER,
    稅前淨利   INTEGER,
    本期淨利   INTEGER,
    母公司淨利 INTEGER,
    每股盈餘   REAL,
    PRIMARY KEY (股號, 年度, 季度)
);

-- 輔助：公開資訊觀測站原始的年初累計數，用來換算單季與檢查加總
CREATE TABLE IF NOT EXISTS 季頻累計 (
    股號       TEXT NOT NULL,
    年度       INTEGER NOT NULL,
    季度       INTEGER NOT NULL,
    營業收入   INTEGER,
    營業毛利   INTEGER,
    營業費用   INTEGER,
    營業利益   INTEGER,
    稅前淨利   INTEGER,
    本期淨利   INTEGER,
    母公司淨利 INTEGER,
    每股盈餘   REAL,
    PRIMARY KEY (股號, 年度, 季度)
);

-- 單位千元
CREATE TABLE IF NOT EXISTS 月營收 (
    股號         TEXT NOT NULL,
    年度         INTEGER NOT NULL,
    月份         INTEGER NOT NULL,
    營業收入     INTEGER,
    上月營收     INTEGER,
    去年同月營收 INTEGER,
    月增率       REAL,           -- %
    年增率       REAL,           -- %
    累計營收     INTEGER,
    去年累計營收 INTEGER,
    累計年增率   REAL,           -- %
    備註         TEXT,
    PRIMARY KEY (股號, 年度, 月份)
);

CREATE TABLE IF NOT EXISTS 除權息 (
    股號           TEXT NOT NULL,
    日期           TEXT NOT NULL,
    除權息前收盤價 REAL,
    除權息參考價   REAL,
    權值息值       REAL,
    類型           TEXT,
    PRIMARY KEY (股號, 日期)
);

-- 輔助：減資（TWTAUU）與變更面額（TWTB8U），和除權息一起用來計算還原收盤價
CREATE TABLE IF NOT EXISTS 股本變動 (
    股號             TEXT NOT NULL,
    日期             TEXT NOT NULL,  -- 恢復買賣日期
    停止買賣前收盤價 REAL,
    恢復買賣參考價   REAL,
    類型             TEXT,           -- 減資、變更面額
    原因             TEXT,           -- 減資原因（彌補虧損、退還股款等）
    PRIMARY KEY (股號, 日期)
);

-- 輔助：交易日（FMTQIK），含早年的週六補班交易日
CREATE TABLE IF NOT EXISTS 交易日 (
    日期 TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS 抓取紀錄 (
    來源     TEXT NOT NULL,
    日期     TEXT NOT NULL,
    狀態     TEXT NOT NULL,      -- 成功、無資料、失敗、待更新（FMTQIK 當月）
    筆數     INTEGER,
    訊息     TEXT,
    抓取時間 TEXT,               -- 台北時間
    PRIMARY KEY (來源, 日期)
);

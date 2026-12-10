"""Merge a fully reviewed ETF staging DB into a fresh stock DB backup atomically."""
import sqlite3
from pathlib import Path

REQUIRED = ('上市行情', '上櫃行情', '歷史商品涵蓋', '配息事件', '分割事件', '還原價', '淨值涵蓋說明')


def merge(stock, etf, output):
    # Import here because release metadata also uses REQUIRED from this module.
    from .etf_release import review
    stock, etf, output = map(lambda x: Path(x).resolve(), (stock, etf, output))
    if output in (stock, etf) or output.exists():
        raise ValueError('合併必須使用不存在的新工作副本，不得覆寫來源')
    with sqlite3.connect(etf.as_uri()+'?mode=ro', uri=True) as src:
        if src.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError('ETF資料庫完整性錯誤')
        review(src)
    with sqlite3.connect(stock.as_uri()+'?mode=ro', uri=True) as original, sqlite3.connect(output.as_uri(), uri=True) as dst:
        original.backup(dst)
        dst.execute('ATTACH DATABASE ? AS etf', (etf.as_uri()+'?mode=ro',))
        definitions = dst.execute("SELECT name,sql FROM etf.sqlite_master WHERE type='table' AND name LIKE 'ETF%' ORDER BY name").fetchall()
        try:
            dst.execute('BEGIN IMMEDIATE')
            for name, sql in definitions:
                # Tables are created with their original PKs/constraints, not CTAS.
                dst.execute(sql)
                quoted = '"'+name.replace('"','""')+'"'
                dst.execute(f'INSERT INTO main.{quoted} SELECT * FROM etf.{quoted}')
            # Recheck the copied payload, including source-price consistency;
            # coverage labels alone cannot authorize a merge.
            review(dst)
            if dst.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError('合併資料庫完整性錯誤')
            dst.commit()
        except Exception:
            dst.rollback()
            raise
    return output

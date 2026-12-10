"""Validated SQLite snapshots and atomic Hugging Face publication."""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

from huggingface_hub import CommitOperationAdd, HfApi, hf_hub_download

from . import check, cli, db, daily, exright, monthly, quarterly, etf_release
from .fetch import Fetcher
from .parse import today_taipei

TABLES = ('公司', '日頻', '季頻', '季頻累計', '月營收', '除權息', '股本變動', '交易日', '抓取紀錄')
START = '2013-01-01'


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def complete_days(conn, end):
    return conn.execute('''SELECT COUNT(*), MAX(日期) FROM (
        SELECT 日期 FROM 抓取紀錄 WHERE 日期 BETWEEN ? AND ?
        AND 來源 IN ('MI_INDEX','BWIBBU_d','T86','MI_MARGN') AND 狀態='成功'
        GROUP BY 日期 HAVING COUNT(DISTINCT 來源)=4)''', (START, end)).fetchone()


def validate(conn, end):
    """Block unsafe releases; comparison warnings stay visible in check reports."""
    errors = []
    if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        errors.append('SQLite 完整性檢查失敗')
    for table, keys in check.KEYS.items():
        cols = ','.join(keys)
        if conn.execute(f'SELECT COUNT(*) FROM (SELECT {cols} FROM "{table}" GROUP BY {cols} HAVING COUNT(*)>1)').fetchone()[0]:
            errors.append(f'{table} 主鍵重複')
        condition = ' OR '.join(f'"{key}" IS NULL' for key in keys)
        if conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE {condition}').fetchone()[0]:
            errors.append(f'{table} 主鍵有缺值')
        if conn.execute(f"SELECT COUNT(*) FROM \"{table}\" WHERE 股號 NOT GLOB '[1-9][0-9][0-9][0-9]'").fetchone()[0]:
            errors.append(f'{table} 股號格式錯誤')
    if conn.execute("SELECT COUNT(*) FROM 抓取紀錄 WHERE 狀態='失敗'").fetchone()[0]:
        errors.append('仍有抓取失敗項目')
    if conn.execute('SELECT COUNT(*) FROM 日頻 WHERE 收盤價 IS NOT NULL AND 還原收盤價 IS NULL').fetchone()[0]:
        errors.append('還原價尚未完成')
    total = conn.execute('SELECT COUNT(*) FROM 交易日 WHERE 日期 BETWEEN ? AND ?', (START, end)).fetchone()[0]
    n, last = complete_days(conn, end)
    gaps = conn.execute('''SELECT COUNT(*) FROM 交易日 t WHERE t.日期 BETWEEN ? AND ?
        AND (SELECT COUNT(DISTINCT 來源) FROM 抓取紀錄 r WHERE r.日期=t.日期
        AND r.來源 IN ('MI_INDEX','BWIBBU_d','T86','MI_MARGN') AND r.狀態='成功') != 4''',
        (START, end)).fetchone()[0]
    if not total or n != total or gaps:
        errors.append(f'日頻來源未完整：{n}/{total}')
    for table in TABLES[:5]:
        if not conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]:
            errors.append(f'{table} 為空')
    cutoff = dt.date.fromisoformat(end)
    for source, expected in [
        ('t163sb04', [quarterly.key(y,q) for y,q in quarterly.ready_quarters(2013, cutoff)]),
        ('t21sc03', [monthly.key(y,m) for y,m in monthly.ready_months(2013, cutoff)]),
        ('FMTQIK', [f'{y}-{m:02d}' for y in range(2013, cutoff.year+1) for m in range(1,13)
                    if (y,m) <= (cutoff.year,cutoff.month)]),
    ]:
        states = db.statuses(conn, source)
        allowed = {'成功', '待更新'} if source == 'FMTQIK' else {'成功'}
        missing = [k for k in expected if states.get(k) not in allowed]
        if missing:
            errors.append(f'{source} 未完成：{", ".join(missing[:5])}')
    for source in exright.SOURCES:
        states = db.statuses(conn, source)
        if any(states.get(str(y)) not in db.FINISHED for y in range(2013, cutoff.year+1)):
            errors.append(f'{source} 年度事件未完整')
    mismatch = conn.execute('''SELECT COUNT(*) FROM (
        SELECT s.股號,s.年度 FROM 季頻 s JOIN 季頻累計 c
        ON c.股號=s.股號 AND c.年度=s.年度 AND c.季度=4
        GROUP BY s.股號,s.年度 HAVING COUNT(s.營業收入)=4 AND SUM(s.營業收入)!=c.營業收入)''').fetchone()[0]
    if mismatch:
        errors.append('季頻加總與年度累計不一致')
    if conn.execute("SELECT COUNT(*) FROM 抓取紀錄 WHERE 來源='BWIBBU_d' AND 訊息 LIKE '收盤價%不一致%'").fetchone()[0]:
        errors.append('兩來源收盤價不一致')
    if errors:
        raise ValueError('發布檢查失敗：' + '；'.join(errors))
    etf_release.review(conn)
    return n, last


def prepare(source, folder, end, repo_id):
    """Use SQLite backup so a live database is never copied inconsistently."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / 'stock.db'
    if Path(source).resolve() == target.resolve():
        raise ValueError('發布快照不得覆寫來源資料庫')
    with readonly(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    with readonly(target) as conn:
        n, last = validate(conn, end)
        counts = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in TABLES}
        etf = etf_release.review(conn)
        if etf:
            counts.update(etf['tables'])
        periods = {t: conn.execute(f'SELECT 年度,{col} FROM "{t}" ORDER BY 年度 DESC,{col} DESC LIMIT 1').fetchone()
                   for t,col in [('季頻','季度'),('月營收','月份')]}
    manifest = dict(schema_version=1, filename='stock.db', bytes=target.stat().st_size,
                    sha256=sha256(target), published_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                    scope_start=START, requested_end=end, complete_days=n,
                    complete_through=last, tables=counts, latest_periods=periods)
    if etf:
        manifest['etf'] = etf
    (folder/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n')
    template = Path(__file__).with_name('dataset-card.md').read_text()
    if etf:
        template = template.replace('# 台股上市普通股 SQLite 資料庫', '# 台股普通股與 ETF SQLite 資料庫')
        template = template.replace('不含上櫃、ETF、權證及特別股。',
                                    '普通股不含上櫃、權證及特別股；另含上市、上櫃 ETF，涵蓋範圍與缺漏詳見下文。')
        template += ('\n## ETF 涵蓋與缺漏\n\n'
                     'ETF 資料日期以各表為準，普通股 complete_through 不代表 ETF 全部資料完整。'
                     '請查閱 manifest.etf.coverage、manifest.etf.limitations 及 ETF資料缺漏、ETF配息資料狀態、ETF還原未完成。'
                     '配息未知為 NULL，不代表零配息；只有 ETF還原價.可用=1 可供價格還原分析，該序列並非配息再投資總報酬。'
                     '歷史 NAV 不補估值；公告時間 NULL 表示未知。\n')
    (folder/'README.md').write_text(template.replace('{{REPO_ID}}', repo_id))
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def download(repo_id, destination):
    api = HfApi()
    revision = api.repo_info(repo_id, repo_type='dataset').sha
    meta_path = hf_hub_download(repo_id, 'manifest.json', repo_type='dataset', revision=revision)
    manifest = json.loads(Path(meta_path).read_text())
    cached = hf_hub_download(repo_id, 'stock.db', repo_type='dataset', revision=revision)
    if Path(cached).stat().st_size != manifest['bytes'] or sha256(cached) != manifest['sha256']:
        raise ValueError('下載資料庫與 manifest 校驗值不一致')
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise ValueError('下載目的地已存在；請使用新的工作路徑')
    shutil.copyfile(cached, dest)  # Never update a Hugging Face cache file in place.
    with readonly(dest) as conn:
        validate(conn, manifest['requested_end'])
    return revision, manifest


def upload(repo_id, folder, parent=None):
    folder = Path(folder)
    manifest = json.loads((folder/'manifest.json').read_text())
    if sha256(folder/'stock.db') != manifest['sha256']:
        raise ValueError('發布快照已變更')
    api = HfApi()
    api.auth_check(repo_id=repo_id, repo_type='dataset', write=True)
    result = api.create_commit(repo_id=repo_id, repo_type='dataset', parent_commit=parent,
        commit_message=f"Update stock.db through {manifest['complete_through']}",
        operations=[CommitOperationAdd(path_in_repo=name, path_or_fileobj=str(folder/name))
                    for name in ['stock.db','manifest.json','README.md']])
    print('Published:', result.commit_url)
    return result


def run_update(repo_id, work):
    work = Path(work)
    source = work/'stock.db'
    revision, previous = download(repo_id, source)
    fetcher = Fetcher()
    conn = db.connect(source)
    try:
        # Catch up missing days, months and quarters after any interruption.
        # Successful history is skipped using fetch records.
        today = today_taipei()
        cli.build(conn, fetcher, dt.date.fromisoformat(START), today,
                  {'daily', 'quarterly', 'monthly'})
        cli.update(conn, fetcher)
        # ETF updates share this downloaded work copy and workflow concurrency;
        # source failures abort publication of both datasets.
        from .etf_increment import update as update_etf
        update_etf(conn, today.isoformat(), work/'etf-increment')
        check.run(conn)  # Advisory comparisons remain in the job log.
        validate(conn, today.isoformat())
    finally:
        conn.close()
    prepare(source, work/'release', today.isoformat(), repo_id)
    upload(repo_id, work/'release', parent=revision)


def main():
    parser = argparse.ArgumentParser(description='發布 SQLite 到 Hugging Face')
    parser.add_argument('command', choices=['prepare','upload','update','verify'])
    parser.add_argument('--repo-id', default=os.environ.get('HF_REPO_ID'))
    parser.add_argument('--db', default='data/stock.db')
    parser.add_argument('--folder', default='data/release')
    parser.add_argument('--end', default=today_taipei().isoformat())
    parser.add_argument('--work', default='data/action')
    args = parser.parse_args()
    if not args.repo_id:
        parser.error('請設定 --repo-id 或 HF_REPO_ID')
    if args.command == 'prepare':
        prepare(args.db, args.folder, args.end, args.repo_id)
    elif args.command == 'upload':
        upload(args.repo_id, args.folder)
    elif args.command == 'verify':
        revision, manifest = download(args.repo_id, Path(args.work)/'stock.db')
        print('Download and validation passed:', revision, manifest['complete_through'])
    else:
        run_update(args.repo_id, args.work)


if __name__ == '__main__':
    main()

"""Resume annual official ETF announcement indexes without assuming lifecycle dates."""
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import html
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs

import requests

from .fetch import Fetcher


FIELDS = ['項次', '資料日期', '發文字號', '主旨', '詳細資料']


def twse_name_cancellation_event(raw_html, source):
    """Identify an explicit withdrawal, without turning its date into a rename."""
    parsed = urlparse(source)
    codes = parse_qs(parsed.query).get('fund', [])
    if (parsed.scheme != 'https' or parsed.netloc != 'www.twse.com.tw' or
            parsed.path != '/zh/ETFortune/announcement'):
        raise ValueError('非TWSE官方公告來源')
    if len(codes) != 1 or not re.fullmatch(r'\d{4,6}[A-Z]?', codes[0]):
        raise ValueError('公告商品代號不明')
    main = re.search(r'<main>(.*?)</main>', raw_html, re.S)
    if main is None:
        raise ValueError('公告主文缺漏')
    text = re.sub(r'\s+', '', html.unescape(re.sub('<[^>]*>', ' ', main.group(1))))
    matches = set(re.findall(
        r'原於(\d{2,4})年(\d+)月(\d+)日起變更中文簡稱事項停止適用，自(\d{2,4})年(\d+)月(\d+)日起中文簡稱仍為「([^」]+)」', text))
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError('撤銷名稱事件不唯一')
    values = next(iter(matches))
    def iso(parts):
        y, m, d = map(int, parts)
        return dt.date(y + 1911 if y < 1911 else y, m, d).isoformat()
    effective = iso(values[:3])
    if effective != iso(values[3:6]):
        raise ValueError('撤銷及維持原名日期不一致')
    notice = re.search(r'發言日期(\d{4})\.(\d{2})\.(\d{2})發言時間(\d{2}:\d{2}:\d{2})', text)
    if notice is None:
        raise ValueError('撤銷公告時間未明')
    date = dt.date(*map(int, notice.groups()[:3])).isoformat()
    return {'code': codes[0], 'market': '上市', 'effective_date': effective,
            'retained_name': values[6], 'announcement_date': date,
            'announcement_time': date + 'T' + notice.group(4) + '+08:00', 'source': source}


def twse_name_change_event(raw_html, source):
    """Require an explicit effective date and paired old/new listed ETF names."""
    parsed = urlparse(source)
    codes = parse_qs(parsed.query).get('fund', [])
    if (parsed.scheme != 'https' or parsed.netloc != 'www.twse.com.tw' or
            parsed.path != '/zh/ETFortune/announcement'):
        raise ValueError('非TWSE官方公告來源')
    if len(codes) != 1 or not re.fullmatch(r'\d{4,6}[A-Z]?', codes[0]):
        raise ValueError('公告商品代號不明')
    main = re.search(r'<main>(.*?)</main>', raw_html, re.S)
    if main is None:
        raise ValueError('公告主文缺漏')
    plain = html.unescape(re.sub('<[^>]*>', ' ', main.group(1)))
    text = re.sub(r'\s+', '', plain)
    matches = set(re.findall(
        r'(?<!\d)(?:自(?:中華民國)?)?(\d{2,4})年(\d+)月(\d+)日起[，,]?(?:本基金|旨揭基金)?上市(?:ETF(?:中文)?|中文(?:證券)?|證券(?:中文)?)?簡稱由「([^」]+)」(?:\([^()]{1,100}\))?變更為「([^」]+)」', text))
    # These two same-issuer notices state the product name instead of "listed ETF".
    product_labels = {'006205': '富邦上証180基金',
                      '00625K': '富邦上証180基金-加掛人民幣ETF受益憑證'}
    if codes[0] in product_labels:
        matches.update(re.findall(
            r'(?<!\d)(\d{2,4})年(\d+)月(\d+)日起' + re.escape(product_labels[codes[0]]) +
            r'簡稱由「([^」]+)」變更為「([^」]+)」', text))
    names = set(re.findall(r'上市證券(?:中文)?簡稱由「([^」]+)」變更為「([^」]+)」', text))
    dates = set(re.findall(
        r'上市(?:有價)?證券[^。；;]{0,40}?(?:變更|更名)(?:生效基準|生效|基準)日[，,]?(?:謹訂於|為)(\d+)年(\d+)月(\d+)日', text))
    # Require the exact column order, preserving tabs/newlines before reading cells.
    tables = re.findall(r'項目\t變更後\t變更前\s*\n[ \t]*上市證券簡稱\t([^\t\n]+)\t([^\t\n]+)', plain)
    if tables:
        if len(tables) != 1:
            raise ValueError('名稱對照表不唯一')
        new, old = (value.strip() for value in tables[0])
        names.add((old, new))
    if names and dates:
        if len(names) != 1 or len(dates) != 1:
            raise ValueError('名稱異動依據不唯一')
        matches.add(next(iter(dates)) + next(iter(names)))
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError('名稱異動依據不唯一')
    y, m, d, old, new = next(iter(matches))
    if old == new:
        raise ValueError('新舊簡稱相同')
    y = int(y)
    effective = dt.date(y + 1911 if y < 1911 else y, int(m), int(d)).isoformat()
    notice = re.search(r'發言日期(\d{4})\.(\d{2})\.(\d{2})發言時間(\d{2}:\d{2}:\d{2})', text)
    if notice is None:
        raise ValueError('名稱異動公告時間未明')
    date = dt.date(*map(int, notice.groups()[:3])).isoformat()
    return {'code': codes[0], 'market': '上市', 'effective_date': effective,
            'old_name': old, 'new_name': new, 'announcement_date': date,
            'announcement_time': date + 'T' + notice.group(4) + '+08:00', 'source': source}


def twse_termination_event(raw_html, source, known_etf_codes=()):
    """Read explicit issuer dates from a TWSE announcement, preserving raw HTML."""
    parsed=urlparse(source);params=parse_qs(parsed.query)
    if parsed.scheme!='https' or parsed.netloc!='www.twse.com.tw' or parsed.path!='/zh/ETFortune/announcement':
        raise ValueError('非TWSE官方公告來源')
    codes=params.get('fund',[])
    if len(codes)!=1 or not re.fullmatch(r'\d{4,6}[A-Z]?',codes[0]):raise ValueError('公告商品代號不明')
    main=re.search(r'<main>(.*?)</main>',raw_html,re.S)
    if main is None:raise ValueError('公告主文缺漏')
    text=re.sub(r'\s+','',html.unescape(re.sub('<[^>]*>',' ',main.group(1))))
    if ('ETF' not in text and codes[0] not in known_etf_codes) or not re.search(r'終止(?:在臺灣?)?上市',text):return None
    def dates(pattern):
        result=set()
        for y,m,d in re.findall(pattern+r'[：:](\d+)年(\d+)月(\d+)日',text):
            y=int(y);result.add(dt.date(y+1911 if y<1911 else y,int(m),int(d)).isoformat())
        if len(result)>1:raise ValueError('公告事件日期不唯一')
        return next(iter(result)) if result else None
    effective=dates(r'終止上市(?:買賣)?日(?:期)?(?:[（(]即下市日[）)])?')
    last=dates(r'最後(?:上市)?交易日')
    narrative=re.findall(r'最後交易日為(\d+)年(\d+)月(\d+)日，次一營業日[（(]即(\d+)年(\d+)月(\d+)日[）)]為終止在臺上市日',text)
    if len(narrative)>1:raise ValueError('跨境基金終止日期不唯一')
    if narrative:
        def iso(values):
            y,m,d=map(int,values);return dt.date(y+1911 if y<1911 else y,m,d).isoformat()
        stated_last=iso(narrative[0][:3]);stated_end=iso(narrative[0][3:])
        if (last and last!=stated_last) or (effective and effective!=stated_end):
            raise ValueError('主文明示日期與日期欄不一致')
        last,effective=stated_last,stated_end
    if effective is None or last is None:return None
    if last>=effective:raise ValueError('最後交易日須早於終止日')
    notice=re.search(r'發言日期(\d{4})\.(\d{2})\.(\d{2})發言時間(\d{2}:\d{2}:\d{2})',text)
    if notice is None:raise ValueError('公告發言時間不明')
    y,m,d,t=notice.groups();published=dt.datetime.fromisoformat(f'{y}-{m}-{d}T{t}+08:00')
    return {'code':codes[0],'market':'上市','event':'終止上市','effective_date':effective,
            'last_trading_day':last,'announcement_time':published.isoformat(),'source':source}


def announcement_index(data, start, end):
    if data.get('stat') != 'ok' or data.get('date') != start.replace('-', '')+'~'+end.replace('-', ''):
        raise ValueError('公告索引回應日期或狀態不符')
    tables = data.get('tables', [])
    if len(tables) != 1 or tables[0].get('fields') != FIELDS:
        raise ValueError('公告索引欄位不符')
    table = tables[0]
    rows = table.get('data', [])
    if table.get('totalCount') != len(rows):
        raise ValueError('公告索引未完整回傳；不可略過分頁')
    result = []
    seen = set()
    for row in rows:
        if len(row) != 5:
            raise ValueError('公告索引列欄位不符')
        number, subject, link = row[2:]
        if not number or not subject or not link.startswith('./announce/detail.html?') or number in seen:
            raise ValueError('公告索引缺少依據或文號重複')
        year, month, day = map(int, row[1].split('/'))
        date = dt.date(year+1911, month, day).isoformat()
        if not start <= date <= end:
            raise ValueError('公告索引日期超出查詢區間')
        seen.add(number)
        result.append({'announcement_date':date, 'number':number, 'subject_preview':subject, 'detail_link':link})
    return result


def detail_text(body):
    """Read both official content and notes without rewriting source fields."""
    return html.unescape(re.sub('<[^>]+>','',body.get('content','')+' '+body.get('notes',''))).strip()


def complete_subject_evidence(body):
    """A complete official subject may be the entire notice, not an IPO proof."""
    subject=body.get('subject','')
    return bool(body.get('depend') and re.search(r'\d+年\d+月\d+日',body.get('date',''))
                and len(subject)>=20 and subject.endswith('。')
                and '...' not in subject and '…' not in subject)


def announcement_detail(data, expected_number):
    body = data.get('data', {})
    if (data.get('stat') != 'ok' or body.get('number') != expected_number
            or not body.get('subject') or not isinstance(body.get('content'),str)):
        raise ValueError('公告全文文號/內容不符，不能作為核實依據')
    # Some official rename notices contain the complete decision in the subject
    # and legitimately have an empty content field. Require a fully parseable
    # rename plus its stated basis; never accept an empty generic notice.
    if not detail_text(body) and not complete_subject_evidence(body):
        raise ValueError('公告全文缺少可核實內容')
    return body


def name_change_event(body):
    subject=body.get('subject','')
    pattern=r'「([^」]+)」\s*ETF\s*[（(]證券代號[：:]\s*([0-9]{4,6}[A-Z]?)[）)]，自(\d+)年(\d+)月(\d+)日起中文簡稱變更為「([^」]+)」。'
    match=re.search(pattern,subject)
    if match is None:return None
    notice=re.search(r'(\d+)年(\d+)月(\d+)日',body.get('date',''))
    if notice is None:raise ValueError('名稱異動公告日期未明')
    old,code,y,m,d,new=match.groups()
    ny,nm,nd=map(int,notice.groups())
    return {'code':code,'market':'上櫃','old_name':old,'new_name':new,
            'effective_date':dt.date(int(y)+1911,int(m),int(d)).isoformat(),
            'announcement_date':dt.date(ny+1911,nm,nd).isoformat(),
            'announcement_time':None,'notice_number':body['number']}


def termination_events(body):
    """Extract one shared explicit boundary, including multi-fund notices."""
    subject=body['subject'];text=detail_text(body)
    if 'ETF' not in subject or '終止櫃檯買賣日期' not in text:
        return []
    codes=set(re.findall(r'證券代號[：:]\s*([0-9]{4,6}[A-Z]?)',subject))
    pairs=re.findall(r'終止櫃檯買賣日期[：:]\s*(\d+)年(\d+)月(\d+)日[（(]最後交易日[：:]\s*(\d+)年(\d+)月(\d+)日[）)]',text)
    notice=re.search(r'(\d+)年(\d+)月(\d+)日',body['date'])
    if not codes or len(pairs)!=1 or notice is None or any(code not in text for code in codes):
        raise ValueError('終止公告日期或代號無法明確配對')
    def iso(values):
        y,m,d=map(int,values);return dt.date(y+1911,m,d).isoformat()
    effective,last=iso(pairs[0][:3]),iso(pairs[0][3:])
    if last>=effective:raise ValueError('最後交易日須早於終止日')
    return [{'code':code,'market':'上櫃','event':'終止上櫃','effective_date':effective,
            'last_trading_day':last,'announcement_date':iso(notice.groups()),'announcement_time':None,
            'notice_number':body['number'],'listing_date':None} for code in sorted(codes)]


def termination_event(body):
    events=termination_events(body)
    if len(events)>1:raise ValueError('多商品公告請使用termination_events逐筆保存')
    return events[0] if events else None


def listing_events(body):
    """Read the explicit first trading date, never the fund establishment date."""
    text=detail_text(body)
    classified_in_body=bool(re.search(r'上櫃受益憑證種類[：:]\s*指數股票型基金受益憑證\s*[（(]ETF[）)]',text))
    if 'ETF' not in body.get('subject','') and not classified_in_body:return []
    dates=list(re.finditer(r'開始櫃檯買賣日期[：:]\s*(?:民國)?(\d+)年(\d+)月(\d+)日',text))
    subject_dates=list(re.finditer(r'(?:於|自)(?:民國)?(\d+)年(\d+)月(\d+)日起在證券商營業處所開始櫃檯買賣',body.get('subject','')))
    if len(subject_dates)>1:raise ValueError('主旨開始交易日期不唯一')
    if dates and subject_dates and any(m.groups()!=subject_dates[0].groups() for m in dates):
        raise ValueError('主旨與內文開始交易日期不一致')
    if not dates:dates=subject_dates
    if not dates:return []
    codes=re.findall(r'證券代號[：:]\s*([0-9]{4,6}[A-Z]?)',text)
    notice=re.search(r'(\d+)年(\d+)月(\d+)日',body.get('date',''))
    if not dates or not codes or len(set(codes))!=len(codes) or notice is None:
        raise ValueError('初次上櫃公告日期或代號無法明確配對')
    def iso(values):
        y,m,d=map(int,values);return dt.date(y+1911,m,d).isoformat()
    if len(dates)==1:
        paired=[(k,dates[0].groups()) for k in codes]
    else:
        paired=[]
        for i,match in enumerate(dates):
            block=text[match.end():dates[i+1].start() if i+1<len(dates) else len(text)]
            block_codes=re.findall(r'證券代號[：:]\s*([0-9]{4,6}[A-Z]?)',block)
            if len(block_codes)!=1:
                raise ValueError('多日期初次上櫃公告須逐商品明確配對')
            paired.append((block_codes[0],match.groups()))
        if {k for k,d in paired}!=set(codes):raise ValueError('初次上櫃公告有未配對商品')
    return [{'code':k,'market':'上櫃','event':'初次上櫃','effective_date':iso(day),
             'last_trading_day':None,'announcement_date':iso(notice.groups()),
             'announcement_time':None,'notice_number':body['number']} for k,day in paired]


def run_details(root, year):
    root=Path(root);now=lambda:dt.datetime.now(dt.timezone.utc).isoformat()
    with (root/'build.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        active={'pid':os.getpid(),'command':'stock_db.etf_lifecycle --details-year '+str(year),
                'db':str(root/'etf.db'),'log':str(root/'lifecycle-details.log'),'status':'running','started_at':now()}
        (root/'active-build.json').write_text(json.dumps(active,ensure_ascii=False,indent=2))
        saved=json.loads((root/'lifecycle-index'/f'{year}.json').read_text());data=saved['response']
        start=f'{year}-01-01';end=data['date'].split('~')[1];end=f'{end[:4]}-{end[4:6]}-{end[6:]}'
        rows=announcement_index(data,start,end);folder=root/'lifecycle-details';folder.mkdir(exist_ok=True)
        f=Fetcher(retries=1);f.session=BoundedSession();f.session.headers.update({'User-Agent':'Mozilla/5.0'})
        progress={'stage':'上櫃ETF公告全文','year':year,'total':len(rows),'completed':0,
                  'query_scope':'主旨ETF關鍵字索引；非所有ETF公告保證涵蓋','lifecycle_dates_verified':False}
        try:
            for i,row in enumerate(rows,1):
                params=parse_qs(urlparse(row['detail_link']).query)
                if set(params) != {'content_file','docId'} or any(len(v)!=1 for v in params.values()):
                    raise ValueError('未知公告全文連結格式')
                doc=params['docId'][0];path=folder/(doc.replace('/','_')+'.json')
                if path.exists():detail=json.loads(path.read_text())['response']
                else:
                    url='https://www.tpex.org.tw/www/zh-tw/bulletin/annDetail?'+urlencode({k:v[0] for k,v in params.items()})
                    detail=f.get_json(url,'公告全文 '+row['number'])
                    try:announcement_detail(detail,row['number'])
                    except ValueError:
                        (root/'lifecycle-detail-rejected.json').write_text(json.dumps({'source':url,'acquired_at':now(),'response':detail},ensure_ascii=False,indent=2))
                        raise
                    path.write_text(json.dumps({'source':url,'acquired_at':now(),'response':detail},ensure_ascii=False,indent=2))
                announcement_detail(detail,row['number'])
                progress.update(completed=i,checked_at=now())
                if not detail_text(detail['data']):
                    progress['subject_only_not_full_event_text']=progress.get('subject_only_not_full_event_text',0)+1
                (root/'lifecycle-detail-progress.json').write_text(json.dumps(progress,ensure_ascii=False,indent=2))
                print(f'{i}/{len(rows)} {row["number"]}',flush=True)
        except Exception as error:
            active.update(status='stopped_source_error',error=str(error),checked_at=now())
            progress.update(error=str(error),checked_at=now())
            (root/'lifecycle-detail-progress.json').write_text(json.dumps(progress,ensure_ascii=False,indent=2))
            raise
        else:active.update(status='completed_details_only',checked_at=now())
        finally:(root/'active-build.json').write_text(json.dumps(active,ensure_ascii=False,indent=2))


class BoundedSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs['timeout'] = 20
        return super().request(method, url, **kwargs)


def run(root, end):
    root = Path(root)
    now = lambda: dt.datetime.now(dt.timezone.utc).isoformat()
    with (root/'build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        active = {'pid':os.getpid(), 'command':'stock_db.etf_lifecycle', 'db':str(root/'etf.db'),
                  'log':str(root/'lifecycle-index.log'), 'status':'running', 'started_at':now()}
        (root/'active-build.json').write_text(json.dumps(active,ensure_ascii=False,indent=2))
        folder = root/'lifecycle-index';folder.mkdir(exist_ok=True)
        f = Fetcher(retries=1);f.session = BoundedSession();f.session.headers.update({'User-Agent':'Mozilla/5.0'})
        total_years = int(end[:4])-2013+1
        completed, count = 0, 0
        progress = {'stage':'上櫃ETF分年度公告索引','total_years':total_years,'end':end,
                    'lifecycle_dates_verified':False,'all_etfs_complete':False}
        try:
            for year in range(2013,int(end[:4])+1):
                start = f'{year}-01-01';stop = min(f'{year}-12-31',end)
                path = folder/f'{year}.json'
                if path.exists():
                    saved = json.loads(path.read_text());data = saved['response']
                else:
                    url = 'https://www.tpex.org.tw/www/zh-tw/bulletin/announcement?'+urlencode({
                        'startDate':start.replace('-','/'),'endDate':stop.replace('-','/'),
                        'cate':'all','txtKeyword':'ETF','response':'json'})
                    data = f.get_json(url,'上櫃ETF公告 '+str(year))
                    announcement_index(data,start,stop)
                    path.write_text(json.dumps({'source':url,'acquired_at':now(),'response':data},ensure_ascii=False,indent=2))
                rows = announcement_index(data,start,stop)
                completed += 1;count += len(rows)
                progress.update(completed_years=completed,through_year=year,announcement_rows=count,checked_at=now())
                (root/'lifecycle-progress.json').write_text(json.dumps(progress,ensure_ascii=False,indent=2))
                print(f'{completed}/{total_years} {year}: {len(rows)} announcements',flush=True)
        except Exception as error:
            active.update(status='stopped_source_error',error=str(error),checked_at=now())
            progress.update(completed_years=completed,announcement_rows=count,error=str(error),checked_at=now())
            (root/'lifecycle-progress.json').write_text(json.dumps(progress,ensure_ascii=False,indent=2))
            raise
        else:
            active.update(status='completed_index_only',checked_at=now())
        finally:
            (root/'active-build.json').write_text(json.dumps(active,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',default='data/etf-build');p.add_argument('--end');p.add_argument('--details-year',type=int)
    a=p.parse_args()
    if a.details_year:run_details(a.root,a.details_year)
    elif a.end:run(a.root,a.end)
    else:p.error('請提供 --end 或 --details-year')

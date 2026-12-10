import unittest
import sqlite3
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from stock_db.etf_adjust_batch import run, verify_split_inventory
from stock_db.etf_adjust_batch import revoke_failed_window
from stock_db.etf_adjust_batch import verify_window, verified_cash_dates, verified_window_end, verified_listing_date


class WindowTests(unittest.TestCase):
    def test_split_inventory_accepts_new_thirteenth_verified_event(self):
        report = {'data': [['115/12/08', f'{i:05}', 'ETF', '分割', '80', '10']
                           for i in range(13)]}
        known = [(f'{i:05}', '2026-12-08', 10.0) for i in range(13)]
        verify_split_inventory(report, known)
        with self.assertRaises(ValueError):
            verify_split_inventory(report, known[:-1])

    def test_split_inventory_rejects_duplicate_events_and_changed_reference(self):
        row = ['115/12/08', '0053', '元大科技市值', '分割', '214.75', '26.84']
        for report, known in [({'data': [row, row]}, [('0053', '2026-12-08', 26.84)]),
                              ({'data': [row]}, [('0053', '2026-12-08', 26.85)]),
                              ({'data': [row]}, [('0053', '2026-12-08', 26.84)] * 2)]:
            with self.assertRaises(ValueError):
                verify_split_inventory(report, known)

    def test_preflight_failure_marks_worker_failed_without_changing_prices(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = root/'etf.db'
            with sqlite3.connect(db) as c:
                c.execute('CREATE TABLE preserved_price(value)')
                c.execute('INSERT INTO preserved_price VALUES(42)')
            # Missing report fails before any price calculation or writes.
            with self.assertRaises(FileNotFoundError):
                run(db, root/'unused-base.db', root, '2026-12-07')
            active = json.loads((root/'active-build.json').read_text())
            self.assertEqual(active['status'], 'failed')
            self.assertIn('FileNotFoundError', active['error'])
            with sqlite3.connect(db) as c:
                self.assertEqual(c.execute('SELECT value FROM preserved_price').fetchall(), [(42,)])

    def test_failure_does_not_overwrite_another_workers_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            other = {'pid': os.getpid()+1, 'status': 'running', 'command': 'other-worker'}
            meta = root/'active-build.json'
            meta.write_text(json.dumps(other))
            with patch('stock_db.etf_adjust_batch._run_locked', side_effect=RuntimeError('preflight')):
                with self.assertRaisesRegex(RuntimeError, 'preflight'):
                    run(root/'unused.db', root/'base.db', root, '2026-12-07')
            self.assertEqual(json.loads(meta.read_text()), other)

    def test_termination_without_explicit_last_trade_stays_unverified(self):
        with self.assertRaisesRegex(ValueError,'最後交易日'):
            verified_window_end('2026-12-04',[('2013-05-20',25)],{'2013-05-20'},
                                [('2013-05-21',None,'official termination notice')])

    def test_failed_revalidation_revokes_delisted_coverage_and_preserves_other_windows(self):
        c=sqlite3.connect(':memory:')
        self.addCleanup(c.close)
        c.executescript('CREATE TABLE ETF還原涵蓋(代號,市場,起日,迄日,狀態); CREATE TABLE ETF還原價(代號,市場,日期,可用);')
        c.executemany('INSERT INTO ETF還原涵蓋 VALUES(?,?,?,?,?)',[
            ('00838B','上櫃','2013-01-01','2022-05-30','區間驗證完成'),
            ('00838B','上櫃','2027-01-01','2027-02-01','區間驗證完成'),
            ('OTHER','上櫃','2013-01-01','2022-05-30','區間驗證完成')])
        c.executemany('INSERT INTO ETF還原價 VALUES(?,?,?,?)',[
            ('00838B','上櫃','2022-05-30',1),('OTHER','上櫃','2022-05-30',1)])
        revoke_failed_window(c,'00838B','上櫃','2013-01-01','2026-12-04')
        self.assertEqual([x[0] for x in c.execute('SELECT 狀態 FROM ETF還原涵蓋 ORDER BY rowid')],
                         ['重新驗證未通過','區間驗證完成','區間驗證完成'])
        self.assertEqual(c.execute('SELECT 可用 FROM ETF還原價 WHERE 代號=?',('00838B',)).fetchone()[0],0)
        self.assertEqual(c.execute('SELECT 可用 FROM ETF還原價 WHERE 代號=?',('OTHER',)).fetchone()[0],1)

    def test_historical_ipo_requires_explicit_consistent_official_notice(self):
        self.assertIsNone(verified_listing_date(None,[]))
        self.assertEqual(verified_listing_date(None,[('2020-01-09','official notice')]),'2020-01-09')
        with self.assertRaises(ValueError):verified_listing_date('2020-01-08',[('2020-01-09','official notice')])
        with self.assertRaises(ValueError):verified_listing_date(None,[('2020-01-09','')])

    def test_verified_delisting_bounds_window_without_inventing_later_prices(self):
        q=[('2022-05-27',10),('2022-05-30',10)]
        days={'2022-05-27','2022-05-30','2022-05-31','2022-06-01'}
        events=[('2022-05-31','2022-05-30','https://official.example/announcement')]
        end,proof=verified_window_end('2026-12-04',q,days,events)
        self.assertEqual(end,'2022-05-30')
        self.assertEqual(proof['effective_date'],'2022-05-31')
        self.assertEqual(verified_window_end('2026-12-04',q,days,[]),('2026-12-04',None))

    def test_delisting_rejects_conflicting_quote_or_unproved_last_day(self):
        days={'2022-05-27','2022-05-30','2022-05-31'}
        for events,q in [([('2022-05-31','2022-05-30','source')],[('2022-05-31',10)]),
                         ([('2022-05-31','2022-05-27','source')],[]),
                         ([('2022-05-31','2022-05-30','')],[])]:
            with self.assertRaises(ValueError):verified_window_end('2026-12-04',q,days,events)

    def test_official_cash_reference_with_null_prior_close_keeps_null(self):
        out,proof=self.run_window([('2025-01-02',100),('2025-01-03',None),('2025-01-06',98)],
            ['2025-01-02','2025-01-03','2025-01-06'],[('2025-01-06',100,2)],[('2025-01-06',2)])
        self.assertEqual(out[0][2],98)
        self.assertIsNone(out[1][2])
        self.assertEqual(proof['official_cash_bases_with_null_closes'][0]['official_basis'],100)
        self.assertEqual(proof['null_closes_preserved'],1)

    def test_issuer_verified_ex_date_preserves_raw_rows_and_checks_amount(self):
        refs=[('2024-07-25',33.73,1.7)]
        paid=[('2024-07-25',1.7)]
        resolution=[('2024-07-25','2024-07-26',1.7,'https://issuer.example/report.pdf','page 2: 2024/7/26 1.700')]
        r,p=verified_cash_dates(refs,paid,resolution,{'2024-07-23','2024-07-26'})
        self.assertEqual(r,[('2024-07-26',33.73,1.7)])
        self.assertEqual(p,[('2024-07-26',1.7)])
        self.assertEqual(refs[0][0],'2024-07-25')
        self.assertEqual(paid[0][0],'2024-07-25')
        with self.assertRaisesRegex(ValueError,'金額'):
            verified_cash_dates(refs,paid,[(*resolution[0][:2],1.8,*resolution[0][3:])],{'2024-07-26'})

    def test_date_resolution_rejects_unsupported_calendar_or_collision(self):
        ref=[('2024-07-25',33.73,1.7)]
        paid=[('2024-07-25',1.7)]
        evidence=('2024-07-25','2024-07-26',1.7,'source','page 2')
        for rows,days in [([evidence],{'2024-07-25','2024-07-26'}),
                          ([evidence],set()),([(*evidence[:4],'')],{'2024-07-26'}),
                          ([evidence,evidence],{'2024-07-26'})]:
            with self.assertRaises(ValueError):
                verified_cash_dates(ref,paid,rows,days)
        with self.assertRaisesRegex(ValueError,'日期衝突'):
            verified_cash_dates(ref+[('2024-07-26',34,1)],paid,[evidence],{'2024-07-26'})

    def run_window(self, quotes, calendar, cash=(), payouts=(), splits=(), listing='2025-01-02'):
        return verify_window(quotes,set(calendar),listing,'2013-01-01','2025-01-06',list(cash),list(payouts),list(splits))

    def test_verified_halt_removes_expected_dates_but_random_gap_is_rejected(self):
        quotes=[('2025-01-02',100),('2025-01-06',25)]
        days=['2025-01-02','2025-01-03','2025-01-06']
        with self.assertRaisesRegex(ValueError,'涵蓋不完整'):
            self.run_window(quotes,days)
        out,proof=self.run_window(quotes,days,splits=[('2025-01-02','2025-01-03','2025-01-03','2025-01-06',4)])
        self.assertEqual(proof['suspension_days'],1)
        self.assertEqual(out[0][2],25)

    def test_prelisting_days_not_missing_and_null_closes_remain_null(self):
        out,proof=self.run_window([('2025-01-03',None),('2025-01-06',10)],
            ['2025-01-02','2025-01-03','2025-01-06'],listing='2025-01-03')
        self.assertIsNone(out[0][2])
        self.assertEqual(proof['calendar_days'],2)

    def test_cash_amount_or_official_previous_price_disagreement_blocks_window(self):
        q=[('2025-01-02',100),('2025-01-06',98)]
        for refs,payouts in [([('2025-01-06',100,2)],[('2025-01-06',1)]),
                             ([('2025-01-06',99,2)],[('2025-01-06',2)])]:
            with self.assertRaises(ValueError):
                self.run_window(q,[d for d,v in q],refs,payouts)

    def test_complete_cash_window_latest_factor_is_one(self):
        out,proof=self.run_window([('2025-01-02',100),('2025-01-06',98)],
             ['2025-01-02','2025-01-06'],[('2025-01-06',100,2)],[('2025-01-06',2)])
        self.assertEqual([v for d,f,v in out],[98,98])
        self.assertEqual(out[-1][1],1)

class CashCurrencyBasisTests(unittest.TestCase):
    def evidence(self):
        before='https://www.twse.com.tw/zh/ETFortune/announcement?date=20130606&fund=0081'
        after='https://www.twse.com.tw/zh/ETFortune/announcement?date=20130726&fund=0081'
        proof={}
        for key,date,cash,source in [('reference_notice','2013-06-06',16.956,before),('payment_notice','2013-07-26',17.217,after)]:
            proof[key]={'code':'0081','event_date':'2013-06-27','currency':'HKD','cash_hkd':4.5,'cash_twd':cash,'date':date,'source':source,'raw_sha256':'a'*64}
        return ('2013-06-27',16.956,17.217,4.5,before,after,json.dumps(proof))

    def test_paired_primary_notices_resolve_price_cash_without_overwriting_payment(self):
        from stock_db.etf_adjust_batch import verified_price_cash
        paid=[('2013-06-27',17.217)]
        self.assertEqual(verified_price_cash('0081',[('2013-06-27',100,16.956)],paid,[self.evidence()]),[('2013-06-27',16.956)])
        self.assertEqual(paid,[('2013-06-27',17.217)])

    def test_rejects_different_hkd_distribution_or_missing_second_notice(self):
        from stock_db.etf_adjust_batch import verified_price_cash
        row=list(self.evidence());proof=json.loads(row[-1]);proof['payment_notice']['cash_hkd']=4.6;row[-1]=json.dumps(proof)
        with self.assertRaisesRegex(ValueError,'雙份官方公告'):verified_price_cash('0081',[('2013-06-27',100,16.956)],[('2013-06-27',17.217)],[row])
        proof.pop('payment_notice');row[-1]=json.dumps(proof)
        with self.assertRaisesRegex(ValueError,'雙份官方公告'):verified_price_cash('0081',[('2013-06-27',100,16.956)],[('2013-06-27',17.217)],[row])

    def test_rejects_amount_mismatch_and_duplicate_resolution(self):
        from stock_db.etf_adjust_batch import verified_price_cash
        row=self.evidence()
        with self.assertRaisesRegex(ValueError,'原始金額'):verified_price_cash('0081',[('2013-06-27',100,16.955)],[('2013-06-27',17.217)],[row])
        with self.assertRaisesRegex(ValueError,'重複'):verified_price_cash('0081',[('2013-06-27',100,16.956)],[('2013-06-27',17.217)],[row,row])

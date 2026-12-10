import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stock_db import db, publish
from stock_db.fetch import Blocked


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root/'source.db'
        self.conn = db.connect(self.source)
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO 公司 (股號) VALUES ('2330')")
        self.conn.execute("INSERT INTO 日頻 (股號,日期,收盤價,還原收盤價) VALUES ('2330','2013-01-02',100,100)")
        self.conn.execute("INSERT INTO 交易日 VALUES ('2013-01-02')")
        self.conn.execute("INSERT INTO 季頻 (股號,年度,季度) VALUES ('2330',2013,1)")
        self.conn.execute("INSERT INTO 季頻累計 (股號,年度,季度) VALUES ('2330',2013,1)")
        self.conn.execute("INSERT INTO 月營收 (股號,年度,月份) VALUES ('2330',2013,1)")
        self.conn.commit()
        for source in ['MI_INDEX','BWIBBU_d','T86','MI_MARGN']:
            db.log(self.conn, source, '2013-01-02', '成功', 1)
        db.log(self.conn, 'FMTQIK', '2013-01', '待更新', 1)
        for source in ['TWT49U','TWTAUU','TWTB8U']:
            db.log(self.conn, source, '2013', '無資料', 0)

    def test_snapshot_preserves_source_and_matches_manifest(self):
        before = publish.sha256(self.source)
        m = publish.prepare(self.source, self.root/'release', '2013-01-02', 'owner/test')
        self.assertEqual(publish.sha256(self.source), before)
        self.assertEqual(m['sha256'], publish.sha256(self.root/'release/stock.db'))
        self.assertEqual(m['complete_days'], 1)
        self.assertNotIn('etf', m)
        self.assertEqual(set(m['tables']), set(publish.TABLES))

    def test_partial_etf_payload_cannot_publish_as_stock_only(self):
        self.conn.execute('CREATE TABLE ETF候選(代號 TEXT)')
        self.conn.commit()
        with self.assertRaisesRegex(ValueError, 'ETF發布缺少必要表'):
            publish.prepare(self.source, self.root/'partial-etf-release', '2013-01-02', 'owner/test')
        self.assertFalse((self.root/'partial-etf-release/manifest.json').exists())

    def test_failed_source_blocks_publication(self):
        db.log(self.conn, 'T86', '2013-01-02', '失敗')
        with self.assertRaisesRegex(ValueError, '抓取失敗'):
            publish.validate(self.conn, '2013-01-02')

    def test_calendar_gap_blocks_publication(self):
        self.conn.execute("INSERT INTO 交易日 VALUES ('2013-01-03')")
        with self.assertRaisesRegex(ValueError, '日頻來源未完整'):
            publish.validate(self.conn, '2013-01-03')

    def test_missing_adjusted_price_blocks_publication(self):
        self.conn.execute('UPDATE 日頻 SET 還原收盤價=NULL')
        with self.assertRaisesRegex(ValueError, '還原價'):
            publish.validate(self.conn, '2013-01-02')

    def test_new_ready_month_must_be_present(self):
        with self.assertRaisesRegex(ValueError, 't21sc03 未完成'):
            publish.validate(self.conn, '2013-02-11')

    def test_three_files_use_single_commit_and_parent_revision(self):
        folder = self.root/'release'
        publish.prepare(self.source, folder, '2013-01-02', 'owner/test')
        with patch.object(publish, 'HfApi') as api:
            publish.upload('owner/test', folder, parent='base-sha')
            args = api.return_value.create_commit.call_args.kwargs
            self.assertEqual(args['parent_commit'], 'base-sha')
            self.assertEqual([op.path_in_repo for op in args['operations']],
                             ['stock.db','manifest.json','README.md'])

    def test_download_does_not_overwrite_existing_database(self):
        with patch.object(publish, 'HfApi') as api, patch.object(publish, 'hf_hub_download') as download:
            api.return_value.repo_info.return_value.sha='base-sha'
            mf=self.root/'manifest.json'; mf.write_text(json.dumps({'bytes':self.source.stat().st_size,'sha256':publish.sha256(self.source)}))
            download.side_effect=[str(mf),str(self.source)]
            before=publish.sha256(self.source)
            with self.assertRaisesRegex(ValueError, '已存在'):
                publish.download('owner/test', self.source)
            self.assertEqual(before,publish.sha256(self.source))

    def test_blocked_update_never_publishes(self):
        import shutil
        shutil.copyfile(self.source, self.root/'stock.db')
        with patch.object(publish, 'download', return_value=('base-sha', {})), \
             patch.object(publish.cli, 'build', side_effect=Blocked('HTTP 429')), \
             patch.object(publish, 'upload') as upload:
            with self.assertRaises(Blocked):
                publish.run_update('owner/test', self.root)
            upload.assert_not_called()

    def test_etf_source_failure_aborts_combined_publication(self):
        import shutil
        shutil.copyfile(self.source, self.root/'stock.db')
        with patch.object(publish, 'download', return_value=('base-sha', {})), \
             patch.object(publish.cli, 'build'), patch.object(publish.cli, 'update'), \
             patch('stock_db.etf_increment.update', side_effect=Blocked('ETF HTTP 429')) as update_etf, \
             patch.object(publish, 'upload') as upload:
            with self.assertRaises(Blocked):publish.run_update('owner/test',self.root)
            update_etf.assert_called_once()
            upload.assert_not_called()


if __name__ == '__main__':
    unittest.main()

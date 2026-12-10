import copy
import unittest
from stock_db.etf_lifecycle import announcement_index, announcement_detail, termination_event, termination_events, name_change_event, listing_events, twse_termination_event, twse_name_change_event, twse_name_cancellation_event, FIELDS


class TwseNameChangeTests(unittest.TestCase):
    source = 'https://www.twse.com.tw/zh/ETFortune/announcement?fund=00716R'
    raw = '<main>發言日期2018.02.09 發言時間11:00:44 自中華民國107年3月1日起，上市ETF簡稱由「華頓S&amp;P原油反一」變更為「華頓S&amp;P布蘭特反1」。</main>'

    def test_effective_date_differs_from_announcement_and_decodes_names(self):
        event = twse_name_change_event(self.raw, self.source)
        self.assertEqual(event['effective_date'], '2018-03-01')
        self.assertEqual(event['old_name'], '華頓S&P原油反一')
        self.assertEqual(event['announcement_time'], '2018-02-09T11:00:44+08:00')

    def test_missing_effective_date_cannot_use_announcement_date(self):
        self.assertIsNone(twse_name_change_event(self.raw.replace('自中華民國107年3月1日起，', ''), self.source))

    def test_explicit_date_without_intro_or_comma(self):
        raw = self.raw.replace('自中華民國107年3月1日起，', '因應措施:105年12月2日起')
        self.assertEqual(twse_name_change_event(raw, self.source)['effective_date'], '2016-12-02')

    def test_adjacent_long_number_is_not_treated_as_effective_year(self):
        raw = self.raw.replace('自中華民國107年3月1日起，', '44105年12月2日起')
        self.assertIsNone(twse_name_change_event(raw, self.source))

    def test_chinese_short_name_label(self):
        raw = self.raw.replace('上市ETF簡稱', '上市ETF中文簡稱')
        self.assertEqual(twse_name_change_event(raw, self.source)['new_name'], '華頓S&P布蘭特反1')

    def test_conflicting_changes_rejected(self):
        raw = self.raw.replace('</main>', '自107年3月2日起，上市ETF簡稱由「甲」變更為「乙」。</main>')
        with self.assertRaises(ValueError):
            twse_name_change_event(raw, self.source)

    def test_unofficial_source_rejected(self):
        with self.assertRaises(ValueError):
            twse_name_change_event(self.raw, self.source.replace('www.twse.com.tw', 'example.com'))

    def test_separate_effective_label_and_chinese_names_ignore_english_and_full_name(self):
        raw = '<main>發言日期2026.03.09發言時間10:11:12上市證券中文、英文名稱變更基準日，謹訂於115年4月15日；上市證券中文全稱由「基金甲」變更為「基金乙」；上市證券中文簡稱由「甲」變更為「乙」；上市證券英文簡稱由「A」變更為「B」。</main>'
        event = twse_name_change_event(raw, self.source)
        self.assertEqual((event['effective_date'], event['old_name'], event['new_name']), ('2026-04-15', '甲', '乙'))

    def test_conflicting_separate_effective_dates_rejected(self):
        raw = '<main>發言日期2026.03.09發言時間10:11:12上市證券簡稱變更生效日為115年4月15日；上市證券簡稱變更生效日為115年4月16日；上市證券中文簡稱由「甲」變更為「乙」。</main>'
        with self.assertRaises(ValueError):
            twse_name_change_event(raw, self.source)


class LifecycleIndexTests(unittest.TestCase):
    def test_crossborder_notice_requires_both_explicit_taiwan_trading_dates(self):
        raw='<main>ETF 發言日期2022.07.11 發言時間20:45:43 本基金在臺灣之最後交易日為111年8月10日，次一營業日(即111年8月11日)為終止在臺上市日。</main>'
        source='https://www.twse.com.tw/zh/ETFortune/announcement?fund=008201'
        event=twse_termination_event(raw,source)
        self.assertEqual((event['effective_date'],event['last_trading_day']),('2022-08-11','2022-08-10'))
        self.assertIsNone(twse_termination_event(raw.replace('(即111年8月11日)',''),source))

    def test_twse_delisting_label_parenthesis_does_not_pick_contract_date(self):
        raw='<main>ETF 發言日期2022.04.25 發言時間18:15:31 終止上市日(即下市日)：111年5月27日 最後交易日：111年5月26日 契約終止日：111年5月30日</main>'
        source='https://www.twse.com.tw/zh/ETFortune/announcement?fund=0054'
        self.assertEqual(twse_termination_event(raw,source)['effective_date'],'2022-05-27')

    def test_twse_futures_fund_requires_official_classification_if_etf_absent(self):
        raw='<main>期貨基金 發言日期2021.04.29 發言時間18:15:31 終止上市日：110年6月3日 最後交易日：110年6月2日</main>'
        source='https://www.twse.com.tw/zh/ETFortune/announcement?fund=00677U'
        self.assertIsNone(twse_termination_event(raw,source))
        self.assertEqual(twse_termination_event(raw,source,{'00677U'})['effective_date'],'2021-06-03')

    def test_twse_explicit_last_trade_and_termination_preserve_notice_time(self):
        raw='<main>ETF 發言日期2025.04.29 發言時間18:15:31 終止上市日：114年06月05日 證券交易市場最後上市交易日：114年06月04日 契約終止日：114年06月06日</main>'
        source='https://www.twse.com.tw/zh/ETFortune/announcement?fund=00925'
        e=twse_termination_event(raw,source)
        self.assertEqual((e['effective_date'],e['last_trading_day']),('2025-06-05','2025-06-04'))
        self.assertEqual(e['announcement_time'],'2025-04-29T18:15:31+08:00')

    def test_twse_missing_last_trade_is_not_derived_from_termination(self):
        raw='<main>ETF 終止上市日：114年06月05日</main>'
        self.assertIsNone(twse_termination_event(raw,'https://www.twse.com.tw/zh/ETFortune/announcement?fund=00925'))

    def test_twse_conflicting_dates_and_nonofficial_sources_are_rejected(self):
        raw='<main>ETF 終止上市日：114年06月05日 終止上市日：114年06月06日 最後交易日：114年06月04日</main>'
        with self.assertRaises(ValueError):twse_termination_event(raw,'https://www.twse.com.tw/zh/ETFortune/announcement?fund=00925')
        with self.assertRaises(ValueError):twse_termination_event(raw,'https://example.com/announcement?fund=00925')

    def test_explicit_subject_listing_date_is_distinct_from_establishment(self):
        body={'subject':'甲ETF基金及乙ETF基金受益憑證於108年12月13日起在證券商營業處所開始櫃檯買賣，並得辦理融資融券。',
              'date':'中華民國108年12月10日','number':'公告123',
              'content':'證券代號：00868B；基金成立日期：民國108年12月6日；證券代號：00869B；基金成立日期：民國108年12月6日'}
        self.assertEqual({e['code']:e['effective_date'] for e in listing_events(body)},
                         {'00868B':'2019-12-13','00869B':'2019-12-13'})
        body['content']+='；開始櫃檯買賣日期：108年12月12日'
        with self.assertRaisesRegex(ValueError,'不一致'):listing_events(body)

    def test_fund_classification_in_body_allows_listing_without_etf_in_subject(self):
        body={'subject':'凱基受益憑證開始櫃檯買賣','date':'中華民國110年5月4日','number':'公告123',
              'content':'上櫃受益憑證種類：指數股票型基金受益憑證(ETF)；開始櫃檯買賣日期：民國110年5月10日；證券代號：00889B；證券代號：00890B'}
        self.assertEqual({e['code']:e['effective_date'] for e in listing_events(body)},
                         {'00889B':'2021-05-10','00890B':'2021-05-10'})

    def test_incidental_etf_mention_does_not_classify_a_different_security(self):
        body={'subject':'認購權證開始櫃檯買賣','date':'中華民國110年5月4日','number':'公告123',
              'content':'連結ETF；上櫃受益憑證種類：權證；開始櫃檯買賣日期：民國110年5月10日；證券代號：123456'}
        self.assertEqual(listing_events(body),[])

    def test_complete_official_subject_is_not_initial_listing_evidence(self):
        d={'stat':'ok','data':{'number':'公告123','date':'中華民國106年5月2日','content':'','notes':'',
           'subject':'增列已上櫃之債券ETF（證券代號：00679B）為上櫃認購（售）權證標的證券，自即日起實施。','depend':'權證審查準則'}}
        body=announcement_detail(d,'公告123')
        self.assertEqual(listing_events(body),[])
        self.assertEqual(termination_events(body),[])

    def test_truncated_subject_only_notice_is_rejected(self):
        d={'stat':'ok','data':{'number':'公告123','date':'中華民國106年5月2日','content':'','notes':'',
           'subject':'增列已上櫃之債券ETF（證券代號：00679B）為上櫃認購...', 'depend':'權證審查準則'}}
        with self.assertRaises(ValueError):announcement_detail(d,'公告123')

    def test_official_notes_are_content_without_overwriting_raw_fields(self):
        d={'stat':'ok','data':{'number':'公告123','date':'中華民國106年6月27日',
           'subject':'配合ETF修訂電腦作業手冊','content':'','notes':'<br>修訂手冊，詳附件。'}}
        body=announcement_detail(d,'公告123')
        self.assertEqual(body['content'],'')
        self.assertEqual(listing_events(body),[])
        self.assertEqual(termination_events(body),[])

    def test_listing_evidence_in_notes_is_parsed_explicitly(self):
        d={'subject':'ETF開始櫃檯買賣','date':'中華民國106年6月27日','number':'公告123','content':'',
           'notes':'<p>開始櫃檯買賣日期：民國106年7月3日。證券代號：00700。</p>'}
        self.assertEqual(listing_events(d)[0]['effective_date'],'2017-07-03')

    def test_multi_fund_different_ipo_dates_match_each_fund_block(self):
        d={'subject':'ETF分別開始櫃檯買賣','date':'中華民國108年4月3日','number':'公告123',
           'content':'開始櫃檯買賣日期：民國108年4月11日。證券代號：00795B。開始櫃檯買賣日期：民國108年4月11日。證券代號：00797B。開始櫃檯買賣日期：民國108年4月30日。證券代號：00796B。'}
        self.assertEqual({e['code']:e['effective_date'] for e in listing_events(d)},
                         {'00795B':'2019-04-11','00797B':'2019-04-11','00796B':'2019-04-30'})

    def test_multiple_ipo_dates_without_one_code_per_block_rejected(self):
        d={'subject':'ETF開始櫃檯買賣','date':'中華民國108年4月3日','number':'公告123',
           'content':'開始櫃檯買賣日期：民國108年4月11日。證券代號：00795B。證券代號：00797B。開始櫃檯買賣日期：民國108年4月30日。證券代號：00796B。'}
        with self.assertRaises(ValueError):listing_events(d)

    def test_first_trade_date_is_not_fund_establishment_date(self):
        d={'subject':'債券ETF開始櫃檯買賣','content':'開始櫃檯買賣日期：民國109年1月9日。證券代號：00872B。基金成立日期：民國108年12月30日。證券代號：00873B。',
           'date':'中華民國109年1月2日','number':'公告123'}
        events=listing_events(d)
        self.assertEqual([e['code'] for e in events],['00872B','00873B'])
        self.assertTrue(all(e['effective_date']=='2020-01-09' for e in events))
        d['content']='基金成立日期：民國108年12月30日。證券代號：00872B。'
        self.assertEqual(listing_events(d),[])

    def test_multi_fund_delisting_requires_one_shared_boundary_and_each_code_in_body(self):
        body={'subject':'ETF基金(證券代號：00854B)及ETF基金(證券代號：00855B)',
              'content':'終止櫃檯買賣日期：109年12月2日(最後交易日：109年12月1日)。證券代號：00854B、00855B。',
              'date':'中華民國109年11月2日','number':'公告123'}
        self.assertEqual([e['code'] for e in termination_events(body)],['00854B','00855B'])
        with self.assertRaises(ValueError):termination_event(body)
        body['content']=body['content'].replace('、00855B','')
        with self.assertRaises(ValueError):termination_events(body)

    def test_full_rename_subject_with_basis_can_have_empty_content(self):
        d={'stat':'ok','data':{'number':'公告123','date':'中華民國111年04月26日',
            'subject':'公告富邦證券投資信託股份有限公司發行之「富邦全球高收債」ETF (證券代號：00741B)，自111年5月4日起中文簡稱變更為「富邦全球非投等債」。',
            'depend':'發行人函','content':''}}
        body=announcement_detail(d,'公告123');e=name_change_event(body)
        self.assertEqual(e['code'],'00741B');self.assertEqual(e['effective_date'],'2022-05-04')
        self.assertEqual(e['old_name'],'富邦全球高收債');self.assertEqual(e['new_name'],'富邦全球非投等債')
        self.assertIsNone(e['announcement_time'])
        d['data']['depend']=''
        with self.assertRaises(ValueError):announcement_detail(d,'公告123')

    def test_truncated_rename_subject_is_not_evidence(self):
        self.assertIsNone(name_change_event({'subject':'公告富邦ETF，自111年5月4日起中文簡稱變更為...'}))

    def test_explicit_termination_does_not_invent_ipo_or_publication_time(self):
        body={'subject':'ETF基金(證券代號：00838B)','content':'<p>終止櫃檯買賣日期：111年5月31日(最後交易日：111年5月30日)。證券代號：00838B。</p>',
              'date':'中華民國111年04月27日','number':'公告123'}
        event=termination_event(body)
        self.assertEqual(event['last_trading_day'],'2022-05-30')
        self.assertEqual(event['effective_date'],'2022-05-31')
        self.assertIsNone(event['listing_date'])
        self.assertIsNone(event['announcement_time'])
        body['content']='終止櫃檯買賣日期：111年5月31日，最後交易日不明'
        with self.assertRaises(ValueError):termination_event(body)

    def test_name_change_is_not_delisting(self):
        self.assertIsNone(termination_event({'subject':'ETF簡稱變更','content':'更名'}))

    def test_detail_must_match_index_notice_number(self):
        d={'stat':'ok','data':{'number':'公告123','subject':'ETF終止','content':'最後交易日明示'}}
        self.assertEqual(announcement_detail(d,'公告123')['subject'],'ETF終止')
        with self.assertRaises(ValueError):announcement_detail(d,'公告456')

    def test_empty_detail_is_not_primary_evidence(self):
        with self.assertRaises(ValueError):announcement_detail({'stat':'ok','data':{'number':'公告123','subject':'ETF','content':''}},'公告123')

    def payload(self):
        return {'stat':'ok','date':'20220401~20220601','tables':[{'fields':FIELDS,'totalCount':1,
            'data':[[1,'111/04/27','證櫃債字第11100036321號','00838B...','./announce/detail.html?docId=abc']]}]}

    def test_index_preview_does_not_invent_effective_date(self):
        rows=announcement_index(self.payload(),'2022-04-01','2022-06-01')
        self.assertEqual(rows[0]['announcement_date'],'2022-04-27')
        self.assertNotIn('delisted_from',rows[0])

    def test_wrong_period_and_incomplete_pagination_rejected(self):
        for edit in ('date','count'):
            d=self.payload()
            if edit=='date':d['date']='20220101~20220601'
            else:d['tables'][0]['totalCount']=2
            with self.assertRaises(ValueError):announcement_index(d,'2022-04-01','2022-06-01')

    def test_out_of_range_or_duplicate_notice_rejected(self):
        d=self.payload();d['tables'][0]['data'][0][1]='111/03/31'
        with self.assertRaises(ValueError):announcement_index(d,'2022-04-01','2022-06-01')
        d=self.payload();d['tables'][0]['data']*=2;d['tables'][0]['totalCount']=2
        with self.assertRaises(ValueError):announcement_index(d,'2022-04-01','2022-06-01')

    def test_official_empty_index_accepted(self):
        d=self.payload();d['tables'][0].update(data=[],totalCount=0)
        self.assertEqual(announcement_index(d,'2022-04-01','2022-06-01'),[])


class TwseNameCancellationTests(unittest.TestCase):
    source = 'https://www.twse.com.tw/zh/ETFortune/announcement?fund=00701'
    raw = '<main>發言日期2019.04.26發言時間12:00:01旨揭基金原於108年4月30日起變更中文簡稱事項停止適用，自108年4月30日起中文簡稱仍為「國泰臺灣低波動30」。</main>'

    def test_explicit_cancellation_preserves_retained_name(self):
        event = twse_name_cancellation_event(self.raw, self.source)
        self.assertEqual(event['effective_date'], '2019-04-30')
        self.assertEqual(event['retained_name'], '國泰臺灣低波動30')
        self.assertEqual(event['announcement_time'], '2019-04-26T12:00:01+08:00')
        self.assertIsNone(twse_name_change_event(self.raw, self.source))

    def test_disagreeing_cancellation_dates_rejected(self):
        raw = self.raw.replace('自108年4月30日', '自108年5月1日')
        with self.assertRaises(ValueError):
            twse_name_cancellation_event(raw, self.source)

    def test_generic_rename_does_not_cancel(self):
        self.assertIsNone(twse_name_cancellation_event('<main>ETF名稱變更</main>', self.source))

    def test_unofficial_cancellation_rejected(self):
        with self.assertRaises(ValueError):
            twse_name_cancellation_event(self.raw, self.source.replace('www.twse.com.tw', 'example.com'))


class TwseNameFormatTests(unittest.TestCase):
    source = 'https://www.twse.com.tw/zh/ETFortune/announcement?fund=0053'
    prefix = '<main>發言日期2026.09.18發言時間14:09:18說明'

    def test_explicit_listed_chinese_label_and_english_annotation(self):
        raw = self.prefix + '自110年3月2日起本基金上市中文證券簡稱由「元大黃金」(Gold)變更為「期元大黃金」(NewGold)。</main>'
        event = twse_name_change_event(raw, self.source)
        self.assertEqual((event['effective_date'], event['old_name'], event['new_name']), ('2021-03-02', '元大黃金', '期元大黃金'))

    def test_table_column_direction_is_explicit(self):
        raw = self.prefix + '上市有價證券簡稱變更基準日為115年10月12日\n項目\t變更後\t變更前\n上市證券簡稱\t元大科技市值\t元大電子\n</main>'
        event = twse_name_change_event(raw, self.source)
        self.assertEqual((event['old_name'], event['new_name']), ('元大電子', '元大科技市值'))
        self.assertIsNone(twse_name_change_event(raw.replace('變更後\t變更前', '變更前\t變更後'), self.source))

    def test_code_must_agree_with_named_product(self):
        raw = self.prefix + '105年12月2日起富邦上証180基金-加掛人民幣ETF受益憑證簡稱由「FB上証+R」變更為「富邦上証+R」</main>'
        self.assertIsNone(twse_name_change_event(raw, self.source))
        event = twse_name_change_event(raw, self.source.replace('0053', '00625K'))
        self.assertEqual(event['new_name'], '富邦上証+R')


class TwseSimpleListedNameTests(unittest.TestCase):
    def test_explicit_listed_short_name_without_etf_label(self):
        raw = '<main>發言日期2021.02.08發言時間18:18:10期貨信託基金於110年03月02日起上市簡稱由「富邦VIX」變更為「期富邦VIX」。</main>'
        event = twse_name_change_event(raw, 'https://www.twse.com.tw/zh/ETFortune/announcement?fund=00677U')
        self.assertEqual((event['effective_date'], event['old_name'], event['new_name']), ('2021-03-02', '富邦VIX', '期富邦VIX'))

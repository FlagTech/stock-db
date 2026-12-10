import unittest
from stock_db.etf_currency import dual_currency_observations


def payload():
    return {'stat':'ok','tables':[
        {'title':'雙幣ETF代號對照及交易資訊','hints':'115年12月04日',
         'fields':['代號','簡稱','幣別','交易單位']*2,
         'data':[['006205','富邦上証','TWD',1000,'00625K','富邦上証+R','CNY',1000]]},
        {'title':'每日公告匯率','fields':['日期','人民幣/新台幣','美元/新台幣'],
         'data':[['20191022','4.3450','30.6200']]}]}


class CurrencyTests(unittest.TestCase):
    def test_current_mapping_never_backdated_to_fx_date(self):
        mapping,rates=dual_currency_observations(payload(),'2019-10-22','https://www.twse.com.tw/')
        self.assertEqual(mapping[1][2:4],('2026-12-04','CNY'))
        self.assertEqual(rates[0][:4],('2019-10-22','CNY','TWD',4.345))

    def test_wrong_date_or_missing_rate_rejected(self):
        with self.assertRaisesRegex(ValueError,'Wrong FX'):
            dual_currency_observations(payload(),'2019-10-23','https://www.twse.com.tw/')
        d=payload();d['tables'][1]['data'][0][1]='--'
        with self.assertRaisesRegex(ValueError,'invalid FX'):
            dual_currency_observations(d,'2019-10-22','https://www.twse.com.tw/')

    def test_unknown_mapping_currency_rejected(self):
        d=payload();d['tables'][0]['data'][0][6]='?'
        with self.assertRaisesRegex(ValueError,'Unknown currency'):
            dual_currency_observations(d,'2019-10-22','https://www.twse.com.tw/')

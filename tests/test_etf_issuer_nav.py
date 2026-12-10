import json
import unittest
from stock_db.etf_issuer_nav import yuanta_rows

class IssuerNavTest(unittest.TestCase):
    def page(self, code='00635U', currency='新台幣', value='38.66', formatted='2026/12/09'):
        v=[]
        def add(x):
            v.append(x);return len(v)-1
        fund=add({k:add(x) for k,x in {'STK_CD':code,'CRNCY_NM':currency,'FUND_ID':'2004','UNI_CD':'38651191'}.items()})
        add({'FUND':add([]),'Detail':add([fund]),'ETFInfo':add({})})
        nav=add({k:add(x) for k,x in {'NAV_DATE':'20261209','NAV_DATE_FORMATED':formatted,'NAV_B':value}.items()})
        add({'NAV':add([nav]),'HISTORY':add([]),'ADJUST_MSG':add([])})
        return '<script type="application/json">'+json.dumps(v)+'</script>'
    def parse(self, **kw):
        return yuanta_rows(self.page(**kw),'https://www.yuantafunds.com/myfund/information/2004','00635U','上市','2026-12-10T10:30:00+00:00')
    def test_formal_nav_preserves_date_and_unknown_announcement(self):
        row=self.parse()[0]
        self.assertEqual(row[2:5],('2026-12-09',38.66,'TWD'));self.assertIsNone(row[7])
    def test_reject_other_class(self):
        with self.assertRaises(ValueError):self.parse(code='0050')
    def test_reject_currency_mismatch(self):
        with self.assertRaises(ValueError):self.parse(currency='美元')
    def test_reject_nonfinite_nav(self):
        with self.assertRaises(ValueError):self.parse(value='nan')
    def test_reject_inconsistent_date(self):
        with self.assertRaises(ValueError):self.parse(formatted='2026/12/08')

class JkoNavTest(unittest.TestCase):
    def parse(self, **changes):
        from stock_db.etf_issuer_nav import jko_rows
        info={'StockNo':'00763U','IsETF':True,'FundCurrencyTypeStr':'新臺幣','FundNo':'51','SetUpDt':'2018/12/12'}
        row={'CFundNo':'51','CDataDt':'2026/12/09','CNetValue':29.26,'CPrice':28.93,'FundsSplit':False}
        info.update(changes.pop('info',{}));row.update(changes)
        return jko_rows({'StatusCode':0,'Entries':{'BasicInfo':info}},{'StatusCode':0,'Entries':{'DataList':[row]}},'https://www.jkoam.com/webapi/api/Fund/GetFundNAVvsPrice','00763U','上市','2026-12-10T14:32:00+00:00')
    def test_uses_nav_not_price_and_does_not_invent_publication_time(self):
        r=self.parse(FundsSplit=True)[0]
        self.assertEqual(r[2:5],('2026-12-09',29.26,'TWD'));self.assertIsNone(r[7])
    def test_reject_mixed_fund(self):
        with self.assertRaises(ValueError):self.parse(CFundNo='39')
    def test_reject_code_mismatch(self):
        with self.assertRaises(ValueError):self.parse(info={'StockNo':'00715L'})
    def test_reject_preinception_date(self):
        with self.assertRaises(ValueError):self.parse(CDataDt='2010/01/01')
    def test_reject_nonpositive_nav(self):
        with self.assertRaises(ValueError):self.parse(CNetValue=0)

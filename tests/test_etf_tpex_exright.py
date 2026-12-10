import unittest
from stock_db.etf_exright import tpex_calculation_rows


def payload():
    return {'stat':'ok','date':'20260101~20261204','tables':[{
        'fields':['除權息日期','代號','除權息前收盤價','除權息參考價','權值+息值','權/息','現金股利','權值','息值'],
        'totalCount':1,'data':[['115/01/02','00950B','14.34','14.29','.05','除息','.05400000','0','.05400000']]}]}


def parse(data):
    return tpex_calculation_rows(data,'2026-01-01','2026-12-04',{'00950B'},'https://www.tpex.org.tw/')


class TPExCalculationTests(unittest.TestCase):
    def test_reference_is_preserved_without_inferring_cash_from_rounded_prices(self):
        self.assertEqual(parse(payload())[0][2:6],(14.34,14.29,.054,'息'))
        d=payload();d['tables'][0]['data'][0][7]='-0.01'
        self.assertEqual(parse(d)[0][4],.054)

    def test_partial_page_and_wrong_date_are_rejected(self):
        d=payload();d['tables'][0]['totalCount']=2
        with self.assertRaisesRegex(ValueError,'Incomplete'):
            parse(d)
        d=payload();d['date']='20260101~20261203'
        with self.assertRaisesRegex(ValueError,'query date'):
            parse(d)

    def test_unknown_event_kind_is_rejected(self):
        d=payload();d['tables'][0]['data'][0][5]='其他'
        with self.assertRaisesRegex(ValueError,'event kind'):
            parse(d)

    def test_conflicting_cash_columns_require_explicit_quarantine(self):
        d=payload();d['tables'][0]['data'][0][6]='.05'
        with self.assertRaisesRegex(ValueError,'Conflicting TPEx cash'):
            parse(d)
        conflicts=[]
        rows=tpex_calculation_rows(d,'2026-01-01','2026-12-04',{'00950B'},
                                   'https://www.tpex.org.tw/',conflicts=conflicts)
        self.assertEqual(rows,[])
        self.assertEqual((conflicts[0]['cash'],conflicts[0]['interest']),(.05,.054))

import unittest
from stock_db.etf_tpex import parse


class TpexTests(unittest.TestCase):
    def data(self,unit):
        return {'date':'20170405','tables':[{'fields':['證券代號','證券名稱','開盤','最高','最低','收盤',unit,'成交仟元','筆數'],'data':[['006201','ETF','10','11','9','10','1.25','12','2']]}]}

    def test_units_preserved(self):
        for unit in ['成交張數','成交仟股']:
            r=parse(self.data(unit),'2017-04-05','url')[0]
            self.assertEqual(r[7:11],(1.25,unit,12.0,'成交仟元'))

    def test_wrong_date_rejected(self):
        with self.assertRaises(ValueError):parse(self.data('成交張數'),'2026-12-02','url')

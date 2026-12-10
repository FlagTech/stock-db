import unittest
from stock_db.etf_tpex_early import parse


class EarlyTests(unittest.TestCase):
    def test_exact_units_and_unknown_not_silently_classified(self):
        fields=['代號','名稱','開盤','最高','最低','收盤','成交股數','成交金額(元)']
        data={'date':'20130102','tables':[{'fields':fields,'data':[['006202','寶富盈','20','22','19','21','5,000','106,980'],['009999','待分類','20','22','19','21','1','20']]}]}
        rows,names,unknown=parse(data,'2013-01-02',{'006202'},'url')
        self.assertEqual(rows[0][7:9],(5000,106980));self.assertEqual(len(rows),1);self.assertEqual(unknown[0][0],'009999')

import unittest
from stock_db.etf_exright import FIELDS, calculation_rows


def parse(rows):
    data = {'stat': 'OK', 'fields': list(FIELDS), 'data': rows}
    return calculation_rows(data, '2026-01-01', '2026-12-04', {'0050'}, 'https://www.twse.com.tw/')


class CalculationTests(unittest.TestCase):
    def test_reference_preserved_and_stock_not_classified_as_etf(self):
        rows = parse([['115年01月22日','0050','70.1','69.10','1','息'],
                      ['115年01月22日','2330','100','99','1','息']])
        self.assertEqual(rows, [('0050','2026-01-22',70.1,69.1,1.0,'息','https://www.twse.com.tw/')])

    def test_conflicting_duplicate_and_missing_reference_rejected(self):
        base = ['115年01月22日','0050','70.1','69.10','1','息']
        self.assertEqual(len(parse([base,base])), 1)
        with self.assertRaisesRegex(ValueError,'Conflicting'):
            parse([base,[*base[:4],'2','息']])
        with self.assertRaisesRegex(ValueError,'Missing'):
            parse([['115年01月22日','0050','--','69.1','1','息']])

    def test_wrong_date_and_changed_schema_rejected(self):
        with self.assertRaisesRegex(ValueError,'outside'):
            parse([['114年01月22日','0050','70.1','69.1','1','息']])
        with self.assertRaisesRegex(ValueError,'schema'):
            calculation_rows({'stat':'OK','fields':[],'data':[]},'2026-01-01','2026-12-04',{'0050'},'https://www.twse.com.tw/')

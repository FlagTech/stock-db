import unittest

from stock_db.etf_issuer_nav import fubon_month_observations


class FubonMonthlyNavTest(unittest.TestCase):
    source = 'https://websys.fsit.com.tw/FubonETF/Fund/Nav.aspx?stkId=006208'

    def page(self):
        return '''<h5>006208 / 富邦台50</h5>
          <select name="ctl$ddlRange"><option selected value="201206">2012/06</option></select>
          <table><tr><td>2012/06/22</td><td>30.00</td><td>淨值組成</td></tr></table>
          <script>var PermStr = '2012,06,22,30.000000';</script>'''

    def parse(self, page=None, source=None):
        return fubon_month_observations(page or self.page(), source or self.source,
                                        '006208', '201206', '2026-12-10T20:00:00+00:00')

    def test_returns_currency_free_observations(self):
        self.assertEqual(self.parse(), [('006208', '2012-06-22', 30.0)])

    def test_rejects_ignored_month_query(self):
        with self.assertRaises(ValueError):
            self.parse(self.page().replace('value="201206"', 'value="202612"'))

    def test_rejects_table_chart_disagreement(self):
        with self.assertRaises(ValueError):
            self.parse(self.page().replace('30.000000', '31.000000'))

    def test_rejects_wrong_fund_or_source(self):
        for page, source in [(self.page().replace('006208 /', '00692 /'), self.source),
                             (self.page(), self.source.replace('Nav.aspx', 'Estimate.aspx')),
                             (self.page(), self.source + '&stkId=00692')]:
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.parse(page, source)

    def test_rejects_duplicate_observation(self):
        with self.assertRaises(ValueError):
            self.parse(self.page().replace('</table>', '<tr><td>2012/06/22</td><td>30.00</td><td>淨值組成</td></tr></table>'))

    def test_rejects_out_of_month_or_nonfinite_nav(self):
        for page in [self.page().replace('2012/06/22', '2012/07/22'),
                     self.page().replace('30.00</td>', 'nan</td>')]:
            with self.subTest(page=page), self.assertRaises(ValueError):
                self.parse(page)

    def test_two_column_formal_nav_requires_explicit_headers(self):
        page = self.page().replace('<table>', '<table><tr><td>日期</td><td>淨值</td></tr>').replace('<td>淨值組成</td>', '')
        self.assertEqual(self.parse(page), [('006208', '2012-06-22', 30.0)])
        real_layout = page.replace('<table><tr><td>日期</td><td>淨值</td></tr>', '<table><thead><tr><td>日期</td><td>淨值</td></tr></thead><tbody>').replace('</table>', '</tbody></table>')
        self.assertEqual(self.parse(real_layout), [('006208', '2012-06-22', 30.0)])
        for bad in [page.replace('>淨值<', '>估計淨值<'), page.replace('<tr><td>日期</td><td>淨值</td></tr>', '')]:
            with self.subTest(page=bad), self.assertRaises(ValueError):
                self.parse(bad)

    def test_two_column_table_still_rejects_chart_conflict(self):
        page = self.page().replace('<table>', '<table><tr><td>日期</td><td>淨值</td></tr>').replace('<td>淨值組成</td>', '').replace('30.000000', '31.000000')
        with self.assertRaises(ValueError):
            self.parse(page)

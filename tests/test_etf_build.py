import unittest
from stock_db.etf_build import registry


class RegistryTests(unittest.TestCase):
    def test_only_etf_section_and_text_codes(self):
        html = '''<table><tr><td colspan="7">認購權證</td></tr>
        <tr><td>030050　權證</td><td>ISIN</td><td>2025/01/01</td><td>x</td><td>x</td><td>x</td><td>x</td></tr>
        <tr><td colspan="7">ETF</td></tr>
        <tr><td>0050　元大台灣50</td><td>ISIN</td><td>2003/06/30</td><td>x</td><td>x</td><td>x</td><td>x</td></tr>
        <tr><td colspan="7">ETN</td></tr>
        <tr><td>020000　ETN</td><td>ISIN</td><td>2020/01/01</td><td>x</td><td>x</td><td>x</td><td>x</td></tr></table>'''
        self.assertEqual(registry(html, '上市', 'source'), [('0050','上市','元大台灣50','2003-06-30','source')])

    def test_no_etf_registry_rejected(self):
        with self.assertRaises(ValueError):
            registry('<table><tr><td>no ETF section</td></tr></table>', '上市','source')

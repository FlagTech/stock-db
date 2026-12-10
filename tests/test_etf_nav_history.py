import unittest

from stock_db.etf_nav_history import DATE_FIELD, HEADERS, history_rows


class NavHistoryTests(unittest.TestCase):
    def page(self, cells, day='20261203'):
        return (f'<html><input name="{DATE_FIELD}" value="{day}"><table><tr>' +
                ''.join(f'<th>{x}</th>' for x in HEADERS) + '</tr><tr>' +
                ''.join(f'<td>{x}</td>' for x in cells) + '</tr></table></html>')

    def test_full_date_and_currency_preserved_without_publication_guess(self):
        cells = ['AH11', 'A0005', '元大', '0050', '98764389', '基金', 'TWD', '99.08', '97.62', '1.46']
        rows, excluded = history_rows(self.page(cells), '2026-12-03', {'0050': '上市'}, '2026-12-05T11:00:00+00:00')
        self.assertEqual(rows[0][2:5], ('2026-12-03', 99.08, 'TWD'))
        self.assertIsNone(rows[0][7]); self.assertEqual(excluded, [])

    def test_rejects_wrong_date_or_unrecognized_empty_response(self):
        cells = ['AH11', 'A0005', '元大', '0050', '1', '基金', 'TWD', '99', '97', '2']
        for page in (self.page(cells, '20261204'), '<html>Loading...</html>', '<html>只能查詢近五年資料</html>'):
            with self.assertRaises(ValueError):
                history_rows(page, '2026-12-03', {'0050': '上市'}, 'stamp')

    def test_terminated_fund_note_does_not_become_zero_nav(self):
        cells = ['AH11', 'A0005', '元大', '0050', '1', '基金', 'TWD', '(註2)', '', '']
        rows, excluded = history_rows(self.page(cells), '2026-12-03', {'0050': '上市'}, 'stamp')
        self.assertEqual(rows, []); self.assertEqual(excluded[0]['raw_nav'], '(註2)')

    def test_official_no_matching_data_response_is_an_empty_day(self):
        page = f'<html><input name="{DATE_FIELD}" value="20211211"><div>本日查無符合資料!!</div></html>'
        self.assertEqual(history_rows(page, '2021-12-11', {'0050': '上市'}, 'stamp'), ([], []))
        with self.assertRaises(ValueError):
            history_rows(page, '2021-12-12', {'0050': '上市'}, 'stamp')

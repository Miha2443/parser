"""Round-trip raw decimals and Excel's numeric precision boundary."""
from datetime import date
from decimal import Decimal
from io import BytesIO
import json
import unittest

from openpyxl import Workbook, load_workbook
import pandas as pd

from backend.excel_precision import precise_cell, precise_workbook
from backend.table_export import _convert
from backend.moscow_property_export import _append
from pipeline.economics_calculations import aggregate_quarter


class ExcelPrecisionTests(unittest.TestCase):
    def test_normal_workbook_retains_all_digits_and_types(self):
        book = Workbook()
        values = [1.3458325, -12.3456789012345, 0.000000000000001, 0, 2026, True, None, '00123', date(2026, 12, 9)]
        for value in values:
            book.active.append([value])
        book.active['A1'].number_format = '0.00'
        book.active['A9'].number_format = 'dd.mm.yyyy'
        precise_workbook(book)
        stream = BytesIO(); book.save(stream); book.close()
        reopened = load_workbook(BytesIO(stream.getvalue()))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.active['A1'].value, 1.3458325)
        self.assertEqual(reopened.active['A1'].number_format, '0.#######')
        self.assertEqual(reopened.active['A2'].value, -12.3456789012345)
        self.assertEqual(reopened.active['A6'].data_type, 'b')
        self.assertIsNone(reopened.active['A7'].value)
        self.assertEqual(reopened.active['A8'].value, '00123')
        self.assertEqual(reopened.active['A9'].number_format, 'dd.mm.yyyy')

    def test_values_beyond_excel_15_significant_digits_remain_exact_text(self):
        book = Workbook()
        values = [12345678901234567, 1.2345678901234567, Decimal('1234567890.123456789012345'), Decimal('1.23e-36')]
        for value in values:
            book.active.append([value])
            precise_cell(book.active.cell(book.active.max_row, 1))
        stream = BytesIO(); book.save(stream); book.close()
        reopened = load_workbook(BytesIO(stream.getvalue()))
        self.addCleanup(reopened.close)
        for index, value in enumerate(values, 1):
            cell = reopened.active.cell(index, 1)
            self.assertEqual(cell.value, format(Decimal(str(value)), 'f'))
            self.assertEqual(cell.data_type, 's')

    def test_table_and_streaming_property_exports_use_same_precision(self):
        rows = [['Value'], [1.3458325], [12345678901234567], [True], ['=1+2']]
        content = _convert(json.dumps({'rows': rows}).encode())
        normal = load_workbook(BytesIO(content))
        self.addCleanup(normal.close)
        self.assertEqual(normal.active['A2'].value, 1.3458325)
        self.assertEqual(normal.active['A2'].number_format, '0.#######')
        self.assertEqual(normal.active['A3'].value, '12345678901234567')
        self.assertEqual(normal.active['A5'].data_type, 's')
        tiny = load_workbook(BytesIO(_convert(json.dumps({'rows': [[1e-15]]}).encode())))
        self.addCleanup(tiny.close)
        self.assertGreaterEqual(tiny.active.column_dimensions['A'].width, 19)
        book = Workbook(write_only=True); sheet = book.create_sheet('Objects')
        _append(sheet, [1.3458325], numeric_columns=(1,))
        stream = BytesIO(); book.save(stream); book.close()
        reopened = load_workbook(BytesIO(stream.getvalue()))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.active['A1'].value, 1.3458325)
        self.assertEqual(reopened.active['A1'].number_format, '0.#######')

    def test_quarter_mean_is_not_rounded_to_screen_precision(self):
        frame = pd.DataFrame([{'year': 2026, 'quarter': 1, 'view': 'Всего', 'region': 'Москва', 'period_type': 'month', 'value': value} for value in (1.3458325, 2.3458325, 3.3458325)])
        self.assertAlmostEqual(aggregate_quarter(frame, False).iloc[0]['value'], 2.3458325, places=12)


if __name__ == '__main__':
    unittest.main()

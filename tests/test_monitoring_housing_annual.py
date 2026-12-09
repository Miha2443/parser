"""Annual MOP excludes the separately plotted embedded nonresidential area."""
from pathlib import Path
import unittest
from unittest.mock import patch

import pandas as pd

from pipeline.annual_calculations import annual_headline_frame
from pipeline.data_access import DataAccess, DataContext
from pipeline.monitoring_housing_annual import read_housing_areas

ROOT = Path(__file__).resolve().parents[1]
REAL_SOURCE = ROOT / 'data/raw/realty/nashdom/monitoring_2_0_20261205.xlsx'


def source_frame():
    frame = pd.DataFrame([[None] * 67 for _ in range(16)])
    for year in range(2011, 2027):
        col = 4 + (year - 2011) * 4
        frame.iloc[4, col] = year
        frame.iloc[5, col:col + 3] = ['Итого', 'Бюджет', 'Внебюджет']
        frame.iloc[11, col:col + 3] = [1500, 99999, 88888]
        frame.iloc[12, col:col + 3] = [1000, 77777, 66666]
    frame.iloc[10, 1] = 'Жилые объекты'
    frame.iloc[11, 2] = 'общая пл. (т.кв.м.)'
    frame.iloc[12, 2] = 'жилая пл. (т.кв.м.)'
    frame.iloc[13, 1] = 'Нежилые объекты'
    frame.iloc[14, 2] = 'общая пл. (т.кв.м.)'
    return frame


def fixture():
    return {
        'load_vvod_static': {
            'msk_total': pd.DataFrame([{'year': 2023, 'жильё': 1.0}]),
            'msk_nonres': pd.DataFrame([{'year': 2023, 'нежильё': .8, 'нежилые_в_жилье': .2}]),
            'rf_total': pd.DataFrame([{'year': 2023, 'жильё': 10, 'нежильё': 5}]),
        },
        'load_monitoring_2_0': {'rv': pd.DataFrame()},
        'load_monitoring_2011_2026_static': {
            'housing_areas': read_housing_areas(source_frame(), 'monitoring_2_0_20261205.xlsx', '2026-12-05')
        },
    }


class AnnualHousingMopTests(unittest.TestCase):
    def test_total_columns_units_provenance_and_source_unchanged(self):
        frame = source_frame()
        before = frame.copy(deep=True)
        row = read_housing_areas(frame, 'source.xlsx', '2026-12-05').set_index('year').loc[2023]
        self.assertEqual((row.housing_gross, row.housing_living), (1.5, 1.0))
        self.assertEqual((row.housing_source_gross_cell, row.housing_source_living_cell, row.housing_source_year_cell), ('BA12', 'BA13', 'BA5'))
        self.assertEqual(row.housing_source_unit, 'тыс. м²')
        pd.testing.assert_frame_equal(frame, before)

    def test_mop_excludes_existing_embedded_segment_and_source_refresh_changes_it(self):
        data = fixture()
        row = annual_headline_frame(data).set_index('year').loc[2023]
        self.assertEqual((row['МОП'], row['нежилые_в_жилье']), (.3, .2))
        self.assertAlmostEqual(row['жильё'] + row['МОП'] + row['нежилые_в_жилье'], 1.5)
        self.assertAlmostEqual(sum(row[c] for c in ('жильё', 'МОП', 'нежилые_в_жилье', 'нежильё')), 2.3)
        self.assertEqual(row['МОП_source_gross_cell'], 'BA12')
        data['load_monitoring_2011_2026_static']['housing_areas'].loc[lambda f: f.year.eq(2023), 'housing_source_gross_value'] = 1600
        self.assertEqual(annual_headline_frame(data).set_index('year').loc[2023, 'МОП'], .4)
        self.assertEqual(annual_headline_frame(data, 'РФ').to_dict('records'), [{'year': 2023, 'жильё': 10, 'нежильё': 5}])

    def test_missing_invalid_negative_and_explicit_zero_never_use_old_constants(self):
        for field in ('housing_source_gross_value', 'housing_source_living_value'):
            for value in (None, float('nan'), float('inf'), -1, True, '=SUM(A1:A2)'):
                data = fixture()
                source = data['load_monitoring_2011_2026_static']['housing_areas']
                source[field] = source[field].astype(object)
                source.loc[source.year.eq(2023), field] = value
                with self.subTest(field=field, value=value):
                    self.assertTrue(pd.isna(annual_headline_frame(data).set_index('year').loc[2023, 'МОП']))
        for embedded, expected in ((None, None), (-1, None), (.6, None), (.5, 0), (0, .5)):
            data = fixture()
            data['load_vvod_static']['msk_nonres']['нежилые_в_жилье'] = embedded
            actual = annual_headline_frame(data).set_index('year').loc[2023, 'МОП']
            self.assertTrue(pd.isna(actual)) if expected is None else self.assertEqual(actual, expected)
        data = fixture()
        del data['load_monitoring_2011_2026_static']
        self.assertTrue(pd.isna(annual_headline_frame(data).set_index('year').loc[2023, 'МОП']))

    def test_wrong_units_missing_rows_non_total_and_duplicate_year_fail_closed(self):
        for cell, value in (((11, 2), 'общая пл. (млн кв.м.)'), ((12, 2), None)):
            frame = source_frame()
            frame.iloc[cell] = value
            self.assertTrue(read_housing_areas(frame, 'source.xlsx', '').empty)
        frame = source_frame()
        frame.iloc[5, 52] = 'Бюджет'
        self.assertNotIn(2023, read_housing_areas(frame, 'source.xlsx', '').year.tolist())
        frame = source_frame()
        frame.iloc[4, 8] = 2011
        with self.assertRaisesRegex(ValueError, 'Duplicate year'):
            read_housing_areas(frame, 'source.xlsx', '')

    def test_loader_includes_source_and_keeps_budget_rows(self):
        access = DataAccess(DataContext(ROOT, use_marts=False))
        path = ROOT / 'monitoring_2_0_20261205.xlsx'
        # A mocked source avoids writing or touching a production workbook.
        with patch.object(access, '_raw_files', return_value=[path]), patch('pathlib.Path.stat'), patch('pipeline.data_access._excel_sheet_names', return_value=['2011-2026']), patch('pipeline.data_access.pd.read_excel', return_value=source_frame()):
            result = access.load_monitoring_2011_2026_static()
        self.assertEqual(len(result['housing_areas']), 16)
        self.assertEqual(result['housing_areas'].iloc[0].housing_source_date, '2026-12-05')
        self.assertEqual(result['residential_budget_split'].iloc[0]['Итого'], 1)

    @unittest.skipUnless(REAL_SOURCE.exists(), 'Saved Monitoring workbook unavailable')
    def test_saved_current_year_sheet_mop_subtracts_embedded_without_double_count(self):
        access = DataAccess(DataContext(ROOT, use_marts=False))
        housing = access.load_monitoring_2011_2026_static()['housing_areas']
        row = housing.set_index('year').loc[2026]
        self.assertEqual((row.housing_source_gross_value, row.housing_source_living_value), (8926.1907, 5370.5142))
        data = fixture()
        data['load_monitoring_2011_2026_static']['housing_areas'] = housing
        data['load_monitoring_2_0']['rv'] = pd.DataFrame([{
            'Год ввода по Мосстату': 2026, 'Группировка': 'Жилье', 'Жилая площадь': 5370514.2,
            'category_нежилое_отдельное': 5229825.01, 'category_нежилое_в_жилом': 1126430.01,
        }])
        actual = annual_headline_frame(data).set_index('year').loc[2026]
        self.assertEqual(actual['МОП'], 2.42924649)
        self.assertAlmostEqual(sum(actual[c] for c in ('жильё', 'МОП', 'нежилые_в_жилье')), 8.9261907)


if __name__ == '__main__':
    unittest.main()

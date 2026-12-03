"""The download includes exact source rows for the selected union of districts."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import time
import threading
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.app import create_app
from backend.auth import AuthSettings
from backend.moscow_property_export import write_export
from backend.moscow_property_export_jobs import PropertyExportJobs
from backend.moscow_property_service import MoscowPropertyService
from backend.profile_service import SourceUnavailable
from pipeline.data_access import DataContext
from pipeline.moscow_property import build, district_id, RELATIVE
from tests.test_moscow_property import fixture


class PropertyExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        raw = self.root / RELATIVE.with_name("source.xlsx")
        raw.parent.mkdir(parents=True)
        fixture(raw)
        book = load_workbook(raw)
        cell = book["Сущпол_Москва_112026"]["C2"]
        cell.value, cell.data_type = '=HYPERLINK("https://example.test","text")', 's'
        book.save(raw)
        book.close()
        self.data = build(raw)
        (self.root / RELATIVE).write_text(json.dumps(self.data), encoding="utf-8")
        self.raw = raw
        self.service = MoscowPropertyService(DataContext(self.root))
        self.a, self.b = district_id("Арбат"), district_id("Хорошево-Мневники")

    def workbook(self, report, kind="map"):
        path = self.root / (kind + '.xlsx')
        count = write_export(self.service, report, kind, path)
        book = load_workbook(path, data_only=False)
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ['Сводка', 'Объекты'])
        return count, book

    def test_map_summary_total_then_selected_districts_and_source_rows(self):
        report = self.service.report([self.a, self.b], ['ЦАО'])
        count, book = self.workbook(report)
        rows = list(book['Сводка'].values)
        self.assertEqual(rows[9][0], 'Всего')
        self.assertEqual(rows[9][1:5], (1000, 900, 675, 100))
        districts = {row[0]: row for row in rows[10:]}
        self.assertEqual(set(districts), {'Арбат', 'Хорошево-Мневники'})
        self.assertEqual(districts['Арбат'][1], 900)
        self.assertEqual(count, 4)
        self.assertAlmostEqual(sum(row[10].value for row in list(book['Объекты'])[1:]), 1000)
        self.assertEqual(book['Объекты']['A2'].value, 2)
        self.assertEqual(book['Объекты']['D2'].data_type, 's')
        self.assertTrue(book['Объекты']['D2'].value.startswith('=HYPERLINK'))
        self.assertEqual(book['Объекты']['M2'].value, 'Нежилые объекты')
        self.assertEqual(book['Объекты']['N2'].value, 'Нежилые объекты')
        self.assertEqual(book['Сводка'].freeze_panes, 'B10')
        self.assertEqual(book['Объекты'].auto_filter.ref, 'A1:N5')

    def test_city_includes_unassigned_and_duplicate_addresses_are_not_deduplicated(self):
        count, book = self.workbook(self.service.report())
        self.assertEqual(count, 5)
        self.assertEqual(book['Сводка']['A10'].value, 'Всего')
        self.assertEqual(book['Сводка']['B10'].value, 1010)
        self.assertEqual(book['Сводка']['A13'].value, 'Без района')
        self.assertEqual(len([row for row in list(book['Объекты'].values)[1:] if row[3] == 'Один адрес']), 4)

    def test_categories_include_selected_totals_district_categories_and_same_objects(self):
        count, book = self.workbook(self.service.report([self.b]), 'categories')
        rows = list(book['Сводка'].values)
        self.assertEqual(rows[9][:3], ('Общий итог', 'Всего', 'Всего'))
        self.assertEqual(rows[9][4], 100)
        self.assertEqual(count, 3)
        category = next(row for row in rows[10:] if row[0] == 'Назначение' and row[1] == 'Всего' and row[2] == 'Дачи')
        self.assertEqual(category[3:5], ('Нежилые объекты', 20))
        self.assertEqual([row[0] for row in list(book['Объекты'].values)[1:]], [2, 3, 4])
        self.assertTrue(any(row[:3] == ('Район', 'Хорошево-Мневники', 'Всего') for row in rows))

    def test_changed_original_is_refused_before_any_object_export(self):
        self.raw.write_bytes(b'changed source')
        with self.assertRaisesRegex(SourceUnavailable, 'checksum'):
            self.workbook(self.service.report())

    def test_partial_export_is_removed_when_objects_do_not_match_summary(self):
        report = self.service.report()
        report['selected']['records'] += 1
        output = self.root / 'partial.xlsx'
        with self.assertRaisesRegex(SourceUnavailable, 'reconcile'):
            write_export(self.service, report, 'map', output)
        self.assertFalse(output.exists())

    def test_route_download_pins_version_and_cleans_temporary_files(self):
        app = create_app(service=type('Profile', (), {'context': DataContext(self.root)})(), auth_settings=AuthSettings(enabled=False))
        report = self.service.report([self.a])
        directories = []
        def temporary(*args, **kwargs):
            result = TemporaryDirectory(*args, **kwargs)
            directories.append(Path(result.name))
            return result
        with TestClient(app) as client, patch('backend.moscow_property_export_jobs.tempfile.TemporaryDirectory', side_effect=temporary):
            bad = client.post('/api/v1/moscow-property/export', params={'required_version': 'old'})
            self.assertEqual(bad.status_code, 409)
            job = client.post('/api/v1/moscow-property/export', params={'required_version': report['version'], 'district': self.a})
            self.assertEqual(job.status_code, 202)
            base = '/api/v1/moscow-property/export/' + job.json()['jobId']
            deadline = time.monotonic() + 5
            while True:
                status = client.get(base).json()
                if status['status'] != 'preparing' or time.monotonic() > deadline:
                    break
                time.sleep(.01)
            self.assertEqual(status['status'], 'ready', status)
            result = client.get(base + '/file')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers['x-data-version'], report['version'])
            book = load_workbook(BytesIO(result.content), read_only=True)
            self.assertEqual(len(list(book['Объекты'].values)), 2)
            book.close()
        self.assertTrue(directories)
        self.assertTrue(all(not path.exists() for path in directories))

    def test_raw_export_is_unavailable_to_anonymous_users_and_viewers(self):
        settings = AuthSettings(enabled=True, secure_cookie=False, mfa_required=False, database=self.root / 'auth.sqlite3')
        app = create_app(service=type('Profile', (), {'context': DataContext(self.root)})(), auth_settings=settings)
        password = 'property-export-test-password'
        app.state.auth.set_user('viewer', password, 'viewer')
        with TestClient(app, base_url='http://dashboard.test') as client:
            self.assertEqual(client.post('/api/v1/moscow-property/export?required_version=x').status_code, 401)
            response = client.post('/api/v1/auth/login', headers={'Origin': 'http://dashboard.test'}, json={'username': 'viewer', 'password': password})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(client.post('/api/v1/moscow-property/export?required_version=x').status_code, 403)
            self.assertEqual(client.get('/api/v1/moscow-property/export/' + 'a'*32).status_code, 403)
            self.assertEqual(client.get('/api/v1/moscow-property/export/' + 'a'*32 + '/file').status_code, 403)

    def test_only_one_generation_runs_and_failed_job_never_downloads(self):
        jobs = PropertyExportJobs()
        started, release = threading.Event(), threading.Event()
        report = self.service.report()
        def delayed(*args):
            started.set()
            release.wait(5)
            raise HTTPException(409, 'Данные изменились во время подготовки.')
        with patch('backend.moscow_property_export_jobs.write_export', side_effect=delayed):
            result = jobs.start(self.service, report, 'map')
            identifier = result['jobId']
            self.assertTrue(started.wait(1))
            try:
                with self.assertRaises(HTTPException) as raised:
                    jobs.start(self.service, report, 'map')
                self.assertEqual(raised.exception.status_code, 429)
                with self.assertRaises(HTTPException) as raised:
                    jobs.download(identifier)
                self.assertEqual(raised.exception.status_code, 409)
            finally:
                release.set()
            deadline = time.monotonic() + 2
            while jobs.status(identifier)['status'] == 'preparing' and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(jobs.status(identifier)['status'], 'failed')
            self.assertEqual(jobs.status(identifier)['errorStatus'], 409)
            with self.assertRaises(HTTPException):
                jobs.download(identifier)
            with patch('backend.moscow_property_export_jobs.time.monotonic', return_value=time.monotonic() + 1000):
                with self.assertRaises(HTTPException) as raised:
                    jobs.status(identifier)
                self.assertEqual(raised.exception.status_code, 404)


if __name__ == '__main__':
    unittest.main()

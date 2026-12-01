"""Short authenticated requests around a bounded, local XLSX preparation job."""
import logging
from pathlib import Path
import tempfile
import threading
import time
import uuid

from fastapi import HTTPException

from backend.moscow_property_export import write_export

logger = logging.getLogger(__name__)


class PropertyExportJobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs = {}

    def _prune(self):
        finished = [(key, job) for key, job in self._jobs.items() if job['status'] in {'ready', 'failed'}]
        for key, job in sorted(finished, key=lambda pair: pair[1]['updated'])[:-3]:
            self._jobs.pop(key)['directory'].cleanup()
        for key, job in list(self._jobs.items()):
            if job['status'] in {'ready', 'failed', 'downloading'} and time.monotonic() - job['updated'] > 900:
                self._jobs.pop(key)['directory'].cleanup()

    def start(self, service, report, kind):
        with self._lock:
            self._prune()
            if len(self._jobs) >= 4 or any(job['status'] == 'preparing' for job in self._jobs.values()):
                raise HTTPException(429, 'Уже формируется выгрузка объектов. Дождитесь её завершения и повторите скачивание.', headers={'Retry-After': '5'})
            identifier = uuid.uuid4().hex
            directory = tempfile.TemporaryDirectory(prefix='moscow-stock-export-')
            job = {'status': 'preparing', 'directory': directory, 'path': Path(directory.name) / 'report.xlsx',
                   'version': report['version'], 'kind': kind, 'sourceDate': report['sourceDate'], 'updated': time.monotonic()}
            self._jobs[identifier] = job
            thread = threading.Thread(target=self._run, args=(identifier, service, report, kind), daemon=True,
                                      name='moscow-property-export')
            try:
                thread.start()
            except BaseException:
                self._jobs.pop(identifier)['directory'].cleanup()
                raise
            return {'schemaVersion': 1, 'jobId': identifier, 'status': 'preparing'}

    def _run(self, identifier, service, report, kind):
        job = self._jobs[identifier]
        try:
            rows = write_export(service, report, kind, job['path'])
            result = {'status': 'ready', 'rows': rows}
        except Exception as exc:
            logger.exception('Moscow property export failed: %s', identifier)
            reason = exc.detail if isinstance(exc, HTTPException) and isinstance(exc.detail, str) else 'Не удалось сформировать Excel. Проверьте исходные данные и повторите выгрузку.'
            result = {'status': 'failed', 'reason': reason, 'errorStatus': exc.status_code if isinstance(exc, HTTPException) else 503}
            job['directory'].cleanup()
        with self._lock:
            job.update(result, updated=time.monotonic())

    def status(self, identifier):
        with self._lock:
            self._prune()
            job = self._jobs.get(identifier)
            if not job:
                raise HTTPException(404, 'Выгрузка не найдена или устарела. Запустите скачивание заново.')
            return {key: value for key, value in {'schemaVersion': 1, 'jobId': identifier, **job}.items()
                    if key in {'schemaVersion', 'jobId', 'status', 'rows', 'reason', 'errorStatus'}}

    def download(self, identifier):
        with self._lock:
            self._prune()
            job = self._jobs.get(identifier)
            if not job:
                raise HTTPException(404, 'Выгрузка не найдена или устарела. Запустите скачивание заново.')
            if job['status'] != 'ready':
                raise HTTPException(409, 'Файл ещё не готов или его подготовка завершилась ошибкой.')
            # A transfer cannot be pruned while FileResponse opens/sends it.
            job['status'] = 'downloading'
            job['updated'] = time.monotonic()
            return dict(job)

    def finish(self, identifier):
        with self._lock:
            job = self._jobs.pop(identifier, None)
        if job:
            job['directory'].cleanup()

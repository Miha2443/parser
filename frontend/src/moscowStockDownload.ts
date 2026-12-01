import { request } from './data.ts';
import { EXCEL_MIME } from './excelTable.ts';
import { stockExportUrl } from './moscowPropertyData.ts';

function pause(signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) { reject(new DOMException('Aborted', 'AbortError')); return; }
    const timer = window.setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, 1500);
    function abort() { window.clearTimeout(timer); reject(new DOMException('Aborted', 'AbortError')); }
    signal.addEventListener('abort', abort, { once: true });
  });
}

export async function stockExportBlob(apiQuery: string, kind: 'map' | 'categories', version: string, signal: AbortSignal): Promise<Blob> {
  const response = await request(stockExportUrl(apiQuery, kind, version), signal, { method: 'POST' });
  const job = await response.json() as { jobId?: string };
  if (!job.jobId || !/^[a-f0-9]{32}$/.test(job.jobId)) throw new Error('Сервер не создал выгрузку Excel.');
  const base = `/api/v1/moscow-property/export/${job.jobId}`;
  for (;;) {
    const status = await (await request(base, signal)).json() as { status?: string; reason?: string };
    if (status.status === 'ready') break;
    if (status.status === 'failed') throw new Error(status.reason || 'Не удалось подготовить Excel. Повторите выгрузку.');
    if (status.status !== 'preparing') throw new Error('Состояние выгрузки изменилось. Запустите скачивание заново.');
    await pause(signal);
  }
  const file = await request(`${base}/file`, signal);
  if (!file.headers.get('Content-Type')?.toLowerCase().startsWith(EXCEL_MIME)) throw new Error('Сервер не вернул файл Excel.');
  if (file.headers.get('X-Data-Version') !== version) throw new Error('Версия выгрузки изменилась. Обновите страницу и повторите скачивание.');
  return file.blob();
}

import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { stockExportBlob } from './moscowStockDownload.ts';
import { EXCEL_MIME } from './excelTable.ts';
import { setRequestAccess } from './data.ts';

const originalFetch = globalThis.fetch, originalWindow = globalThis.window;
afterEach(() => { globalThis.fetch = originalFetch; if (originalWindow === undefined) delete globalThis.window; else globalThis.window = originalWindow; });
const identifier = 'a'.repeat(32);
const json = value => new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });

test('preparation uses CSRF, repeated filters and version; download waits for a ready job', async () => {
  const calls = [];
  globalThis.window = { setTimeout: fn => setTimeout(fn, 0), clearTimeout };
  const replies = [json({ jobId: identifier }), json({ status: 'preparing' }), json({ status: 'ready' }),
    new Response('xlsx-bytes', { headers: { 'Content-Type': EXCEL_MIME, 'X-Data-Version': 'v2' } })];
  globalThis.fetch = async (url, init) => { calls.push({ url, init }); return replies.shift(); };
  const reset = setRequestAccess(() => ({ enabled: true, csrfToken: 'test-csrf-token' }));
  try {
    const blob = await stockExportBlob('district=a&district=b&okrug=%D0%A6%D0%90%D0%9E', 'categories', 'v2', new AbortController().signal);
    assert.equal(await blob.text(), 'xlsx-bytes');
    assert.equal(calls.length, 4);
    assert.equal(calls[0].init.method, 'POST');
    assert.equal(calls[0].init.headers.get('X-CSRF-Token'), 'test-csrf-token');
    const params = new URL(calls[0].url, 'http://dashboard.test').searchParams;
    assert.deepEqual(params.getAll('district'), ['a', 'b']);
    assert.equal(params.get('required_version'), 'v2');
    assert.equal(calls[3].url, `/api/v1/moscow-property/export/${identifier}/file`);
  } finally { reset(); }
});

test('failed or cancelled preparations never request an incomplete file', async () => {
  const calls = [];
  let replies = [json({ jobId: identifier }), json({ status: 'failed', reason: 'Исходник изменился' })];
  globalThis.fetch = async url => { calls.push(url); return replies.shift(); };
  await assert.rejects(stockExportBlob('', 'map', 'v2', new AbortController().signal), /Исходник изменился/);
  assert.ok(calls.every(url => !url.endsWith('/file')));
  const controller = new AbortController();
  replies = [json({ jobId: identifier }), json({ status: 'preparing' })];
  globalThis.fetch = async url => { calls.push(url); const response = replies.shift(); if (!replies.length) controller.abort(); return response; };
  await assert.rejects(stockExportBlob('', 'map', 'v2', controller.signal), error => error.name === 'AbortError');
  assert.ok(calls.every(url => !url.endsWith('/file')));
});

test('job IDs cannot redirect download to another service and file version must match', async () => {
  globalThis.fetch = async () => json({ jobId: 'https://other.invalid/file' });
  await assert.rejects(stockExportBlob('', 'map', 'v2', new AbortController().signal), /не создал/);
  const replies = [json({ jobId: identifier }), json({ status: 'ready' }), new Response('xlsx', { headers: { 'Content-Type': EXCEL_MIME, 'X-Data-Version': 'older' } })];
  globalThis.fetch = async () => replies.shift();
  await assert.rejects(stockExportBlob('', 'map', 'v2', new AbortController().signal), /Версия выгрузки/);
});

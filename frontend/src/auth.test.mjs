import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { runInNewContext } from 'node:vm';
import { after, test } from 'node:test';
import ts from 'typescript';
import { createElement as h } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const root = new URL('./', import.meta.url).href;
const hooks = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL?.startsWith(root) && /^\.\.?\/[^.]+$/.test(specifier)) {
      const extension = ['.ts', '.tsx'].find(extension => existsSync(new URL(`${specifier}${extension}`, context.parentURL)));
      if (extension) return nextResolve(`${specifier}${extension}`, context);
    }
    if (/^echarts\/(core|charts|components|renderers)$/.test(specifier)) return nextResolve(`${specifier}.js`, context);
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.endsWith('.css')) return { format: 'module', shortCircuit: true, source: '' };
    if (url.endsWith('.tsx') || url === new URL('./useDashboardData.ts', import.meta.url).href) return { format: 'module', shortCircuit: true, source: ts.transpileModule(readFileSync(new URL(url), 'utf8'), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX }, fileName: url, transformers: { before: [context => source => ts.visitNode(source, function visit(node) {
      if (ts.isPropertyAccessExpression(node) && node.name.text === 'env' && ts.isMetaProperty(node.expression)) return ts.factory.createObjectLiteralExpression();
      return ts.visitEachChild(node, visit, context);
    })] } }).outputText };
    return nextLoad(url, context);
  },
});
after(() => hooks.deregister());
const { AnalystOnly, AuthAccount, AuthContext, AuthGate, AuthProvider, analystRoute, readAuthSession, useAccess } = await import('./auth.tsx');
const { AUTH_EXPIRED_EVENT, ApiError, loadCatalog, request, setRequestAccess } = await import('./data.ts');
const { AuthMfaForm, AuthRecoveryCodes, readMfaChallenge } = await import('./AuthMfaForm.tsx');
const { AuthPasswordSetup, personalPasswordError, readPasswordSetupChallenge } = await import('./AuthPasswordSetup.tsx');
const { WeeklyOverview } = await import('./WeeklyCommissioning.tsx');
const { readWeeklyReport, weeklyChartOption, weeklyMonthGuide, weeklyParams, weeklyRange, weeklyRows } = await import('./weeklyCommissioningData.ts');
const access = role => ({ enabled: true, user: { username: 'test-user', role }, canAnalyze: role === 'analyst', logout: async () => {}, csrfToken: 'fixture-csrf' });
const renderAs = (role, node) => renderToStaticMarkup(h(AuthContext.Provider, { value: access(role) }, node));

const weeklyFixture = {
  schemaVersion: 1, version: 'weekly-fixture', year: 2023, week: '2023-W36', mode: 'cumulative', metric: 'housing', metricLabel: 'Жилая площадь', region: 'Москва', cutoff: '2023-12-31',
  weeks: [{ id: '2023-W35', label: '35', week: 35, weekYear: 2023, start: '2023-08-28', end: '2023-09-03', weekM2: 1000000, cumulativeM2: 1000000, weekRecords: 1, cumulativeRecords: 1 },
    { id: '2023-W36', label: '36', week: 36, weekYear: 2023, start: '2023-09-04', end: '2023-09-10', weekM2: 100000, cumulativeM2: 1100000, weekRecords: 1, cumulativeRecords: 2 }],
  summary: { valueM2: 1100000, weekM2: 100000, previousM2: 1000000, records: 2 },
  weekComparison: { year: 2022, week: 36, currentStart: '2023-09-04', currentEnd: '2023-09-10', previousStart: null, previousEnd: null, currentM2: 100000, previousM2: null, changeM2: null, changePct: null, status: 'missing_year' },
  reconciliation: { annualM2: 1100000, registryM2: 1100000, datedM2: 1100000, undatedM2: 0, undatedRecords: 0, undatedAreaRecords: 0, differenceM2: 0, balanced: true, missingValues: 0,
    components: [{ id: 'housing', registryM2: 1100000, annualM2: 1100000, differenceM2: 0 }] }, notes: ['private-source-note'] };

test('weekly page switches cumulative and weekly values and verifies the annual accounting identities', () => {
  const report = readWeeklyReport(structuredClone(weeklyFixture));
  assert.equal(weeklyChartOption(report).series[0].type, 'line');
  assert.deepEqual(weeklyChartOption(report).series[0].data.map(row => row.value), [1, 1.1]);
  const week = readWeeklyReport({ ...report, mode: 'week', summary: { ...report.summary, valueM2: 100000 } });
  assert.equal(weeklyChartOption(week).series[0].type, 'bar');
  assert.deepEqual(weeklyChartOption(week).series[0].data.map(row => row.value), [1, .1]);
  assert.equal(weeklyRows(report)[2][3], 100000);
  assert.equal(weeklyParams(report).get('required_version'), 'weekly-fixture');
  for (const bad of [{ ...report, summary: { ...report.summary, valueM2: 7 } }, { ...report, reconciliation: { ...report.reconciliation, datedM2: NaN } }, { ...report, weeks: [report.weeks[0], report.weeks[0]] }]) assert.throws(() => readWeeklyReport(bad));
  const node = h(WeeklyOverview, { report, theme: 'light', showUndated() {} });
  const viewer = renderAs('viewer', node);
  assert.match(viewer, /Накопленный ввод/); assert.match(viewer, /Прирост за выбранную неделю/); assert.match(viewer, /Суммы сходятся/);
  assert.doesNotMatch(viewer, /private-source-note|Состав сверки|Excel|Данные и скачивание/);
  assert.match(renderAs('analyst', node), /Состав сверки/);
});

test('weekly page treats zero-area undated rows as normal and preserves nonzero cancellation warnings', () => {
  const report = readWeeklyReport({ ...structuredClone(weeklyFixture), reconciliation: { ...structuredClone(weeklyFixture.reconciliation), undatedRecords: 29 } });
  const render = data => renderAs('analyst', h(WeeklyOverview, { report: data, theme: 'light', showUndated() {} }));
  assert.doesNotMatch(render(report), /weekly-undated|записей с ненулевой площадью без подтверждённой недели|неподтверждённые измерения/);
  assert.match(render(report), /Суммы сходятся/);
  assert.match(render({ ...report, week: 'undated', summary: { valueM2: 0, records: 29, weekM2: null, previousM2: null } }), /Нулевые записи без даты недели/);
  const nonzero = { ...report, reconciliation: { ...report.reconciliation, undatedAreaRecords: 2 } };
  assert.match(render(nonzero), /weekly-undated/);
  assert.throws(() => readWeeklyReport({ ...report, reconciliation: { ...report.reconciliation, undatedAreaRecords: 30 } }));
});

test('weekly hover shows the calendar range, cumulative area, weekly flow and record count', () => {
  assert.equal(weeklyRange({ start: '2026-11-23', end: '2026-11-29' }), '23.11–29.11');
  assert.equal(weeklyRange({ start: '2024-12-30', end: '2024-12-31' }), '30.12–31.12');
  for (const mode of ['cumulative', 'week']) {
    const option = weeklyChartOption({ ...weeklyFixture, mode });
    const tip = option.tooltip.formatter([{ dataIndex: 1 }]);
    assert.match(tip, /36-я неделя · 04\.09–10\.09/);
    assert.match(tip, /Накопленный ввод: 1,1 млн м²/);
    assert.match(tip, /За неделю: 0,1 млн м²/);
    assert.match(tip, /Записей за неделю: 1/);
    assert.equal(option.tooltip.formatter([]), '');
  }
  const page = renderAs('viewer', h(WeeklyOverview, { report: weeklyFixture, theme: 'light', showUndated() {} }));
  assert.match(page, /Прирост за выбранную неделю · 04\.09–10\.09/);
});

test('calendar months form a second labelled axis below weeks, including clipped boundary weeks', () => {
  const ends = ['2026-01-04', '2026-01-11', '2026-01-18', '2026-01-25', '2026-02-01', '2026-02-08'];
  const weeks = ends.map((end, index) => ({ ...weeklyFixture.weeks[0], id: `2026-W${String(index + 1).padStart(2, '0')}`, end }));
  const before = structuredClone(weeks), guide = weeklyMonthGuide(weeks);
  assert.deepEqual(guide.labels, ['', 'янв', '', '', 'фев', '']);
  assert.deepEqual(guide.boundaries, [0, 4, 6]);
  const option = weeklyChartOption({ ...weeklyFixture, weeks });
  assert.equal(option.xAxis.length, 2);
  assert.deepEqual(option.xAxis[0].data, weeks.map(row => row.label));
  assert.ok(option.xAxis[1].offset > 0);
  assert.equal(option.xAxis[1].axisLabel.formatter('', 1), 'янв');
  assert.equal(option.xAxis[1].axisTick.interval(4), true);
  assert.equal(option.xAxis[1].axisTick.interval(3), false);
  assert.deepEqual(weeks, before);
  assert.deepEqual(weeklyMonthGuide([{ ...weeks[0], end: '2023-01-01' }, { ...weeks[0], end: '2023-01-08' }]).labels, ['янв', '']);
});

test('weekly growth shows prior-year week values and changes, handles zero base and rejects inconsistent percentages', () => {
  const report = structuredClone(weeklyFixture);
  report.weekComparison = { ...report.weekComparison, previousStart: '2022-09-05', previousEnd: '2022-09-11', previousM2: 50000, changeM2: 50000, changePct: 100, status: 'available' };
  readWeeklyReport(report);
  const render = data => renderAs('viewer', h(WeeklyOverview, { report: data, theme: 'light', showUndated() {} }));
  const page = render(report);
  assert.match(page, /К 36-й неделе 2022 года/); assert.match(page, /\+100%/);
  assert.match(page, /05\.09\.2022–11\.09\.2022/);
  const zero = { ...report, weekComparison: { ...report.weekComparison, previousM2: 0, changeM2: 100000, changePct: null } };
  readWeeklyReport(zero); assert.match(render(zero), /База сравнения — 0 м²/);
  assert.match(render(weeklyFixture), /В реестре нет данных за 2022 год/);
  assert.throws(() => readWeeklyReport({ ...report, weekComparison: { ...report.weekComparison, changePct: 50 } }));
  assert.throws(() => readWeeklyReport({ ...report, weekComparison: { ...report.weekComparison, changeM2: 0 } }));
});

test('first login requires a new personal password before the email step and accepts ten-character passwords', () => {
  const raw = { passwordChangeRequired: true, csrfToken: 'private-setup-csrf-token', expiresIn: 600 };
  assert.deepEqual(readPasswordSetupChallenge(raw), { csrfToken: raw.csrfToken, expiresIn: 600 });
  assert.equal(readPasswordSetupChallenge({ mfaRequired: true }), null);
  for (const bad of [{ ...raw, csrfToken: '' }, { ...raw, expiresIn: 601 }, { ...raw, expiresIn: 0 }]) assert.throws(() => readPasswordSetupChallenge(bad));
  assert.equal(personalPasswordError('Пароль1234', 'Пароль1234'), '');
  assert.equal(personalPasswordError('Abcdefgh12', 'Abcdefgh12'), '');
  for (const password of ['short1A', '1234567890', 'lowercase123', 'UPPERCASE123', 'NoNumbersHere', 'Bad\nPassword12']) assert.ok(personalPasswordError(password, password));
  assert.match(personalPasswordError('Abcdefgh12', 'Different123'), /не совпадают/);
  const html = renderToStaticMarkup(h(AuthPasswordSetup, { busy: false, error: '', emailLogin: true, save: async () => true, cancel() {} }));
  assert.match(html, /Создайте свой пароль/); assert.match(html, /Повторите новый пароль/); assert.match(html, /После сохранения отправим код/);
  assert.equal((html.match(/autoComplete="new-password"/g) || []).length, 2);
  assert.match(html, /minLength="10"/); assert.doesNotMatch(html, /private-setup-csrf-token|one-time-code|Google Authenticator/);
});

test('email challenge accepts only a bounded server response and renders no authenticator or recovery fallback', () => {
  const raw = { mfaRequired: true, method: 'email', csrfToken: 'csrf-for-email-challenge', emailMasked: 'p***@example.org', expiresIn: 300, resendAfter: 60 };
  const challenge = readMfaChallenge(raw);
  assert.equal(challenge.method, 'email'); assert.equal(challenge.enrollment, null);
  const html = renderToStaticMarkup(h(AuthMfaForm, { challenge, busy: false, error: '', verify: async () => {}, resend: async () => {}, cancel() {} }));
  assert.match(html, /Код из письма/); assert.match(html, /p\*\*\*@example.org/); assert.match(html, /через 60 с/);
  assert.match(html, /maxLength="6"/); assert.match(html, /one-time-code/);
  assert.doesNotMatch(html, /Google Authenticator|Резервный код|<img|Ввести ключ вручную|csrf-for-email-challenge/);
  for (const bad of [{ ...raw, emailMasked: 'bad' }, { ...raw, expiresIn: 0 }, { ...raw, resendAfter: -1 }, { ...raw, method: 'unknown' }]) assert.throws(() => readMfaChallenge(bad));
  const session = { enabled: true, user: { username: 'petrov', role: 'viewer', email: 'petrov@example.org' }, csrfToken: 'token', emailLogin: true };
  assert.deepEqual(readAuthSession(session), session);
  const htmlAccount = renderToStaticMarkup(h(AuthContext.Provider, { value: { ...access('viewer'), user: session.user } }, h(AuthAccount)));
  assert.match(htmlAccount, /petrov@example.org/);
});

test('MFA challenge parser accepts local QR enrollment and rejects missing CSRF and external QR links', () => {
  const challenge = { mfaRequired: true, csrfToken: 'csrf-token-for-mfa-challenge', enrollment: { secret: 'A'.repeat(32), qrDataUrl: 'data:image/svg+xml;base64,PHN2Zy8+' } };
  assert.deepEqual(readMfaChallenge(challenge), { csrfToken: challenge.csrfToken, enrollment: challenge.enrollment });
  assert.deepEqual(readMfaChallenge({ ...challenge, enrollment: null }), { csrfToken: challenge.csrfToken, enrollment: null });
  assert.equal(readMfaChallenge({ enabled: true, user: null }), null);
  for (const bad of [{ ...challenge, csrfToken: '' }, { ...challenge, enrollment: undefined }, { ...challenge, enrollment: { ...challenge.enrollment, qrDataUrl: 'https://external.test/qr' } }]) assert.throws(() => readMfaChallenge(bad));
});

test('Authenticator enrollment and recovery UI do not expose credentials in URLs or offer role editing', () => {
  const challenge = { csrfToken: 'not-rendered-in-markup', enrollment: { secret: 'A'.repeat(32), qrDataUrl: 'data:image/svg+xml;base64,PHN2Zy8+' } };
  const html = renderToStaticMarkup(h(AuthMfaForm, { challenge, busy: false, error: '', verify: async () => {}, cancel() {} }));
  assert.match(html, /Google Authenticator/); assert.match(html, /inputMode="numeric"/); assert.match(html, /one-time-code/);
  assert.doesNotMatch(html, /not-rendered-in-markup|password|https:\/\/|localStorage|Роль/);
  const existing = renderToStaticMarkup(h(AuthMfaForm, { challenge: { ...challenge, enrollment: null }, busy: false, error: '', verify: async () => {}, cancel() {} }));
  assert.match(existing, /Использовать резервный код/); assert.doesNotMatch(existing, /<img|Ввести ключ вручную/);
  const recovery = renderToStaticMarkup(h(AuthRecoveryCodes, { codes: ['one-use-recovery-code'], done() {} }));
  assert.match(recovery, /Я сохранил коды/); assert.match(recovery, /one-use-recovery-code/);
});

test('audit permission is separate from the two data roles and never inferred from analyst access', async t => {
  mockGlobal(t, 'localStorage', { getItem: () => '{"service":true}' });
  const { default: Sidebar } = await import('./Sidebar.tsx');
  const node = h(Sidebar, { open: true, onClose() {}, compact: false, onCompact() {}, path: '/home', onNavigate() {} });
  assert.doesNotMatch(renderAs('analyst', node), /href="\/service\/audit"/);
  const session = { enabled: true, user: { username: 'admin', role: 'viewer', canAudit: true }, csrfToken: 'csrf' };
  assert.equal(readAuthSession(session).user.canAudit, true);
  const html = renderToStaticMarkup(h(AuthContext.Provider, { value: { ...access('viewer'), user: session.user } }, node));
  assert.match(html, /href="\/service\/audit"/);
  assert.doesNotMatch(html, /Изменить роль|Создать пользователя/);
});
function mockGlobal(t, key, value) {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, key);
  Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
  t.after(() => { if (descriptor) Object.defineProperty(globalThis, key, descriptor); else delete globalThis[key]; });
}

test('unwrapped legacy components keep analyst access without an authenticated user', () => {
  let value;
  function Probe() { value = useAccess(); return h(AnalystOnly, null, 'legacy controls'); }
  assert.equal(renderToStaticMarkup(h(Probe)), 'legacy controls');
  assert.equal(value.enabled, false); assert.equal(value.user, null); assert.equal(value.canAnalyze, true);
  assert.equal(renderToStaticMarkup(h(AuthGate, null, 'legacy content')), 'legacy content');
});

test('viewer SSR actually omits analyst children, home links and analyst service pages', async () => {
  const { Home, Tdm, Updates } = await import('./ServicePages.tsx');
  function ForbiddenChild() { throw new Error('Viewer mounted analyst content'); }
  assert.equal(renderAs('viewer', h(AnalystOnly, null, h(ForbiddenChild))), '');
  assert.equal(renderAs('viewer', h(Tdm)), '');
  assert.equal(renderAs('viewer', h(Updates, { query: '', change() {} })), '');
  const viewer = renderAs('viewer', h(Home, { navigate() {} }));
  assert.match(viewer, /href="\/demo"/); assert.match(viewer, /href="\/construction\/permits"/);
  for (const path of ['/updates', '/tdm', '/service/constant-prices']) assert.ok(!viewer.includes(`href="${path}"`));
  const analyst = renderAs('analyst', h(Home, { navigate() {} }));
  for (const path of ['/updates', '/tdm', '/service/constant-prices']) assert.ok(analyst.includes(`href="${path}"`));
  assert.match(renderAs('viewer', h(AuthAccount)), /test-user/);
  assert.match(renderAs('viewer', h(AuthAccount)), /aria-label="Выйти"/);
});

test('sidebar omits restricted viewer links even with the service group expanded', async t => {
  mockGlobal(t, 'localStorage', { getItem: () => '{"service":true,"market":true}' });
  const { default: Sidebar } = await import('./Sidebar.tsx');
  const props = { open: true, onClose() {}, compact: false, onCompact() {}, path: '/home', onNavigate() {} };
  const html = renderAs('viewer', h(Sidebar, props));
  assert.match(html, /href="\/demo"/);
  for (const path of ['/updates', '/tdm', '/service/constant-prices']) assert.ok(!html.includes(`href="${path}"`));
});

test('AuthGate does not mount or fetch protected content before session discovery, including App SSR', async t => {
  let mounted = 0, calls = 0;
  t.mock.method(globalThis, 'fetch', async () => { calls++; throw new Error('Unexpected fetch in SSR'); });
  function Protected() { mounted++; return h('div', null, 'private data'); }
  const html = renderToStaticMarkup(h(AuthProvider, null, h(AuthGate, null, h(Protected))));
  assert.match(html, /Проверка сессии/); assert.doesNotMatch(html, /private data|Аналитика Москвы|brand-moscow/);
  const { default: App } = await import('./App.tsx');
  assert.match(renderToStaticMarkup(h(App)), /Проверка сессии/);
  assert.equal(mounted, 0); assert.equal(calls, 0);
});

test('session reader validates the exact role contract and fails closed for malformed payloads', () => {
  const session = { enabled: true, user: { username: 'reader', role: 'viewer' }, csrfToken: 'token' };
  assert.deepEqual(readAuthSession(session), session);
  assert.deepEqual(readAuthSession({ ...session, auditEnabled: false }), { ...session, auditEnabled: false });
  assert.throws(() => readAuthSession({ ...session, auditEnabled: '0' }));
  for (const secureCookie of [true, false]) assert.deepEqual(readAuthSession({ ...session, secureCookie }), { ...session, secureCookie });
  assert.equal(Object.hasOwn(readAuthSession(session), 'secureCookie'), false);
  assert.deepEqual(readAuthSession({ enabled: false, user: null, csrfToken: null }), { enabled: false, user: null, csrfToken: null });
  for (const value of [null, {}, { ...session, enabled: 0 }, { ...session, csrfToken: undefined }, { ...session, secureCookie: 'false' }, { ...session, user: { username: 'x', role: 'admin' } }, { ...session, user: { username: '', role: 'analyst' } }]) assert.throws(() => readAuthSession(value));
  for (const path of ['/tdm', '/tdm/', '/updates', '/service/constant-prices']) assert.equal(analystRoute(path), true);
  for (const path of ['/', '/home', '/demo', '/construction/permits']) assert.equal(analystRoute(path), false);
});

test('central request sends same-origin cookies and current CSRF on every unsafe private method only', async t => {
  let token = 'first';
  const restore = setRequestAccess(() => ({ enabled: true, csrfToken: token })), calls = [], controller = new AbortController();
  t.mock.method(globalThis, 'fetch', async (url, init) => { calls.push([url, init]); return new Response('{}'); });
  try {
    for (const method of ['POST', 'PUT', 'PATCH', 'DELETE']) await request('/api/v1/tdm/send', controller.signal, { method, body: 'fixture', headers: { 'X-TDM-Token': 'tdm' } });
    token = 'rotated'; await request('/api/v1/tdm/upload', controller.signal, { method: 'POST' });
    for (const url of ['/api/v1/profile', '/api/v1/auth/login', '/public.json', 'https://example.invalid/api/v1/private']) await request(url, controller.signal, { method: url === '/api/v1/profile' ? 'GET' : 'POST' });
    for (const [, init] of calls) { assert.equal(init.credentials, 'same-origin'); assert.equal(init.signal, controller.signal); assert.equal(init.cache, 'no-store'); }
    for (const [, init] of calls.slice(0, 4)) { assert.equal(init.headers.get('X-CSRF-Token'), 'first'); assert.equal(init.headers.get('X-TDM-Token'), 'tdm'); assert.equal(init.body, 'fixture'); }
    assert.equal(calls[4][1].headers.get('X-CSRF-Token'), 'rotated');
    assert.ok(calls.slice(5).every(([, init]) => !init.headers.has('X-CSRF-Token')));
  } finally { restore(); }
});

test('private 401/403 emits auth-expired once per failed request without auth endpoint recursion or retries', async t => {
  const target = new EventTarget(), events = [], calls = [];
  mockGlobal(t, 'window', target);
  target.addEventListener(AUTH_EXPIRED_EVENT, event => events.push(event.detail));
  let status = 401;
  t.mock.method(globalThis, 'fetch', async url => { calls.push(url); return new Response('{}', { status }); });
  const signal = new AbortController().signal;
  for (const code of [401, 403]) { status = code; await assert.rejects(request('/api/v1/tdm/send', signal, { method: 'POST' }), ApiError); }
  for (const url of ['/api/v1/auth/session', '/api/v1/auth/login', '/api/v1/auth/logout', '/profile-snapshot.json', 'https://example.invalid/api/v1/profile']) await assert.rejects(request(url, signal), ApiError);
  const aborted = new AbortController(); aborted.abort(); await assert.rejects(request('/api/v1/profile', aborted.signal), ApiError);
  assert.deepEqual(events, [{ url: '/api/v1/tdm/send', status: 401 }, { url: '/api/v1/tdm/send', status: 403 }]);
  assert.equal(calls.length, 8, 'unsafe requests must never be replayed');
});

test('authenticated catalog never requests the public snapshot even in legacy snapshot mode', async t => {
  const { default: fixtures } = await import('./demoFixtures.cjs'), calls = [];
  const restore = setRequestAccess(() => ({ enabled: true, csrfToken: 'token' }));
  t.mock.method(globalThis, 'fetch', async url => { calls.push(url); return Response.json(fixtures.response(url)); });
  try { const catalog = await loadCatalog('snapshot', new AbortController().signal); assert.ok(catalog.developers.length); assert.deepEqual(calls, ['/api/v1/catalog']); assert.equal(catalog.demo, undefined); }
  finally { restore(); }
});

test('legacy browser mock handlers answer session discovery before private API accounting', async () => {
  for (const file of ['annualConstruction.browser.cjs', 'constant-prices.browser.cjs', 'live-api.browser.cjs']) {
    const source = readFileSync(new URL(file, import.meta.url), 'utf8'), tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
    let callback;
    function visit(node) {
      if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression) && node.expression.name.text === 'route' && ts.isStringLiteral(node.arguments[0]) && ['**/api/**', '**/api/v1/**'].includes(node.arguments[0].text)) callback ??= node.arguments[1];
      ts.forEachChild(node, visit);
    }
    visit(tree); assert.ok(callback, file);
    const handler = runInNewContext(`(${callback.getText(tree)})`, { URL });
    let response;
    await handler({ request: () => ({ method: () => 'GET', url: () => 'http://fixture.test/api/v1/auth/session' }), fulfill: value => { response = value; return Promise.resolve(); } });
    assert.deepEqual(JSON.parse(JSON.stringify(response)), { json: { enabled: false, user: null, csrfToken: null } }, file);
  }
});

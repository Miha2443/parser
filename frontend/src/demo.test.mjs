import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { after, test } from 'node:test';
import ts from 'typescript';
import fixtures from './demoFixtures.cjs';
import blockFixtures from './demoBlockFixtures.cjs';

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
    if (url.endsWith('.tsx')) return { format: 'module', shortCircuit: true, source: ts.transpileModule(readFileSync(new URL(url), 'utf8'), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX }, fileName: url }).outputText };
    return nextLoad(url, context);
  },
});
after(() => hooks.deregister());
const { DEMO_MIN_SECONDS, DEMO_MAX_SECONDS, DEMO_DEFAULT_SECONDS, demoHasValues, demoIndex, demoInterval, demoIntervalLabel, demoSelection, demoSources, demoVersioned } = await import('./demoData.ts');
const { ApiError } = await import('./data.ts');
const { demoPanelContext, demoPanelTitle, demoSlides, demoSourceTitle } = await import('./demoSlides.ts');
const { commonDemoLegend, demoPalette, demoSummaryText } = await import('./demoComposition.ts');
const { demoMainCharts, demoBlockSources, demoBlocks, demoBlockSelection } = await import('./demoCatalog.ts');

test('interval is bounded to 15 seconds through 30 minutes with a 120-second default', () => {
  assert.deepEqual([DEMO_MIN_SECONDS, DEMO_MAX_SECONDS, DEMO_DEFAULT_SECONDS], [15, 1800, 120]);
  assert.equal(demoInterval(-1), 15); assert.equal(demoInterval(9999), 1800); assert.equal(demoInterval(NaN), 120); assert.equal(demoInterval(Infinity), 120);
  assert.deepEqual([15, 60, 75, 120, 1800].map(demoIntervalLabel), ['15 с', '1 мин', '1 мин 15 с', '2 мин', '30 мин']);
});
test('subset selection follows registry order and excludes empty or obsolete IDs without treating zero as empty', () => {
  const charts = [{ id: 'a', empty: false }, { id: 'b', empty: true }, { id: 'c', empty: false }];
  assert.deepEqual(demoSelection(charts, null).map(chart => chart.id), ['a', 'c']);
  assert.deepEqual(demoSelection(charts, new Set(['missing', 'c', 'a', 'b'])).map(chart => chart.id), ['a', 'c']);
  assert.deepEqual(demoSelection(charts, new Set()), []);
  assert.equal(demoHasValues([null, undefined]), false); assert.equal(demoHasValues([0]), true); assert.equal(demoHasValues([NaN, Infinity]), false);
});
test('cycle wraps in both directions, including a one-chart playlist', () => {
  assert.deepEqual([-4, -1, 0, 1, 2, 3, 4].map(index => demoIndex(index, 3)), [2, 2, 0, 1, 2, 0, 1]);
  assert.equal(demoIndex(100, 1), 0); assert.equal(demoIndex(-1, 1), 0); assert.equal(demoIndex(5, 0), 0);
});

test('main catalog follows construction, commissioning, permits, finance, economics and profile order', () => {
  assert.deepEqual(demoSources.map(source => source.id), [
    'domrf', 'sales', 'apartments', 'annual', 'operational', 'linear', 'permits',
    'mortgage', 'preferential', 'accounts', 'ipc', 'salary', 'profile',
  ]);
});

test('curation keeps important multi-indicator blocks, not one graph per source', async t => {
  t.mock.method(globalThis, 'fetch', async url => Response.json(fixtures.response(url)));
  const expected = {
    annual: ['annual/b1', 'annual/b2_1'], operational: ['operational/housing', 'operational/nonres'],
    linear: ['roads', 'bridges', 'crossings', 'metro_stations', 'metro_tunnels', 'depots'].map(id => `linear/${id}`),
    mortgage: ['mortgage/volume/annual', 'mortgage/count/annual', 'mortgage/rates'],
    sales: ['sales/monthly_percent'], apartments: ['apartments/distribution'],
    accounts: ['accounts/na_block1', 'accounts/na_block3'],
  };
  for (const source of demoSources) {
    const raw = await source.load(new AbortController().signal), before = JSON.stringify(raw);
    const charts = demoMainCharts(raw);
    if (source.id === 'profile') { assert.deepEqual(charts, []); continue; }
    assert.ok(charts.length > 0, source.id);
    assert.equal(JSON.stringify(raw), before, 'ordinary-page data must remain intact');
    charts.forEach(chart => assert.ok(raw.includes(chart), 'retain source values and options by reference'));
    assert.deepEqual(demoSelection(charts, new Set()), [], 'never auto-select a block');
    if (expected[source.id]) assert.deepEqual(charts.map(chart => chart.id), expected[source.id]);
    if (['annual', 'operational', 'linear', 'accounts'].includes(source.id)) {
      const [slide, ...other] = demoSlides(demoSelection(charts, null));
      assert.equal(other.length, 0, source.id);
      assert.ok(slide.charts.length > 1, source.id);
    }
    if (source.id === 'preferential') {
      const slides = demoSlides(demoSelection(charts, null));
      assert.deepEqual(slides.map(slide => slide.id), ['preferential/flows/annual', 'preferential/characteristics/annual', 'preferential/flows/cumulative', 'preferential/characteristics/cumulative']);
      assert.deepEqual(slides.map(slide => slide.charts.length), [2, 6, 2, 6]);
    }
  }
});

test('curation drops unrecognized details, preserves unavailable main charts, and does not add selected panels', () => {
  const charts = ['annual/b1', 'annual/b2_1', 'annual/b3_3', 'mortgage/count/monthly', 'future/detail'].map(id => groupedDemoChart(id));
  charts[0].empty = true;
  const curated = demoMainCharts(charts);
  assert.deepEqual(curated.map(chart => chart.id), ['annual/b1', 'annual/b2_1']);
  assert.deepEqual(demoSelection(curated, null).map(chart => chart.id), ['annual/b2_1']);
  assert.deepEqual(demoSlides(demoSelection(curated, new Set(['annual/b2_1'])))[0].charts, [charts[1]]);
  assert.equal(charts.length, 5);
});

test('profile charts remain on their ordinary page but are excluded from the presentation catalog', () => {
  const chart = (index, scope = 'a', empty = false) => groupedDemoChart(`profile/structure/${index}`, { scope, empty });
  const charts = [groupedDemoChart('profile/annual'), chart(10), chart(2), chart(0), chart(11, 'a', true),
    chart(0, 'b'), chart(1, 'b'), groupedDemoChart('profile/geography/0'), groupedDemoChart('profile/construction')];
  const before = JSON.stringify(charts), curated = demoMainCharts(charts);
  assert.deepEqual(curated, []);
  assert.ok(!demoBlockSources.some(source => source.id === 'profile'));
  assert.equal(JSON.stringify(charts), before);
});

test('block source order omits profile and combines the regional market panels', async t => {
  const urls = [];
  t.mock.method(globalThis, 'fetch', async url => { urls.push(String(url)); return Response.json(blockFixtures.response(url)); });
  assert.deepEqual(demoBlockSources.map(source => source.id), ['moscow-property', 'domrf', 'sales', 'annual', 'weekly', 'operational', 'linear', 'permits', 'mortgage', 'preferential', 'accounts', 'ipc', 'salary']);
  const charts = demoMainCharts(await demoBlockSources.find(source => source.id === 'sales').load(new AbortController().signal, { region: 'rf' }));
  const blocks = demoBlocks(charts);
  assert.equal(blocks.length, 1); assert.equal(blocks[0].layout, 'pair');
  assert.deepEqual(blocks[0].charts.map(chart => chart.id), ['sales/monthly_percent', 'apartments/distribution']);
  assert.ok(charts.every(chart => chart.scope === 'market/rf'));
  assert.ok(urls.some(url => url.includes('/sales?') && url.includes('region=rf')));
  assert.ok(urls.some(url => url.includes('/apartments?') && url.includes('region=rf')));
  assert.ok(!urls.some(url => url.includes('/profile')));
});

test('realization is one atomic choice with all three rings, including an explicit missing panel', async t => {
  t.mock.method(globalThis, 'fetch', async url => Response.json(blockFixtures.response(url)));
  const charts = demoMainCharts(await demoBlockSources.find(source => source.id === 'domrf').load(new AbortController().signal));
  const before = JSON.stringify(charts), blocks = demoBlocks(charts), block = blocks.find(block => block.id === 'domrf/realization-structure');
  assert.deepEqual(block.charts.map(chart => chart.id), ['domrf/realization', 'domrf/sold', 'domrf/unsold', 'domrf/sales_not_open']);
  assert.equal(block.layout, 'focus'); assert.equal(block.charts[2].empty, false); assert.equal(block.charts[3].empty, true);
  assert.deepEqual(demoBlockSelection(blocks, new Set(['domrf/sold'])), []);
  assert.deepEqual(demoBlockSelection(blocks, new Set([block.id])), [block]);
  assert.deepEqual(demoBlockSelection(blocks, new Set()), []);
  assert.equal(JSON.stringify(charts), before);
  const empty = demoBlocks(charts.map(chart => ({ ...chart, empty: true })));
  assert.equal(empty.length, 2); assert.deepEqual(demoBlockSelection(empty, new Set(empty.map(block => block.id))), []);
});

test('linear metrics share one screen while housing and nonresidential permits have separate full-size screens', async t => {
  t.mock.method(globalThis, 'fetch', async url => Response.json(blockFixtures.response(url)));
  const linear = demoMainCharts(await demoBlockSources.find(source => source.id === 'linear').load(new AbortController().signal));
  const linearBlocks = demoBlocks(linear);
  assert.equal(linearBlocks.length, 1); assert.equal(linearBlocks[0].charts.length, 6);
  const raw = await demoBlockSources.find(source => source.id === 'permits').load(new AbortController().signal);
  const charts = demoMainCharts(raw), blocks = demoBlocks(charts);
  assert.deepEqual(blocks.map(block => [block.id, block.title, block.layout, block.charts.length]), [
    ['permits/housing_components', 'Выдача РС · Жильё', 'single', 1],
    ['permits/nonresidential_components', 'Выдача РС · Нежильё', 'single', 1],
  ]);
  assert.ok(raw.some(chart => chart.id === 'permits/area_composition'));
  assert.ok(!charts.some(chart => chart.id === 'permits/area_composition' || chart.id === 'permits/main'));
  for (const block of blocks) assert.deepEqual(demoBlockSelection(blocks, new Set([block.id])), [block]);
  const missing = demoBlocks(charts.map((chart, index) => ({ ...chart, empty: index === 0 })));
  assert.equal(missing[0].empty, true); assert.equal(missing[1].empty, false);
});

test('demo mortgage rates start at the first month with both market rates and retain later gaps', async t => {
  const cell = ratePct => ({ volumeRub: null, count: null, ratePct, termMonths: null, averageAmountRub: null });
  const row = (period, all = null, primary = null, secondary = null) => ({ period, all: cell(all), primary: cell(primary), secondary: cell(secondary) });
  const monthly = [row('2020-01', 8), row('2020-02', 8, 7), row('2020-03', null, 0, 10),
    row('2020-04'), row('2020-05', 9, 6), row('2020-06', 10, 8, 11), row('2020-07')];
  const before = structuredClone(monthly);
  let noSplit = false;
  t.mock.method(globalThis, 'fetch', async input => {
    const data = structuredClone(fixtures.response(input));
    if (new URL(input, 'http://localhost').pathname === '/api/v1/mortgage') data.monthly = noSplit ? monthly.map(row => ({ ...row, secondary: cell(null) })) : [...monthly].reverse();
    return Response.json(data);
  });
  const adapter = demoSources.find(source => source.id === 'mortgage');
  const rates = (await adapter.load(new AbortController().signal)).find(chart => chart.id === 'mortgage/rates');
  assert.equal(rates.empty, false);
  assert.deepEqual(rates.rows.slice(1).map(row => row[0]), ['2020-03', '2020-04', '2020-05', '2020-06']);
  assert.deepEqual(rates.rows[1].slice(1), [null, 0, 10]);
  assert.deepEqual(rates.rows[2].slice(1), [null, null, null]);
  const option = rates.option('light', 1400, [], 700);
  assert.ok(option.series.every(series => series.connectNulls === false && series.data.length === 4));
  assert.deepEqual(monthly, before);
  noSplit = true;
  const missing = (await adapter.load(new AbortController().signal)).find(chart => chart.id === 'mortgage/rates');
  assert.equal(missing.empty, true); assert.equal(missing.rows.length, 1);
});

test('demo permit display converts area only, preserving coverage months, percentages and raw export rows', async () => {
  const { demoPermitOption } = await import('./demoPermitOption.ts');
  const { breakdownOption } = await import('./permitPresentation.ts');
  const chart = blockFixtures.response('/api/v1/construction/permits').breakdowns[1];
  chart.rows.at(-1).actualMonth = 10;
  chart.rows.at(-1).periodComplete = false;
  const before = JSON.stringify(chart), original = breakdownOption(chart, 'light', { includeGrowth: true });
  const display = demoPermitOption(chart, 'light', { includeGrowth: true });
  const bars = option => option.series.filter(series => series.type === 'bar').map(series => series.data);
  assert.deepEqual(bars(display), bars(original).map(data => data.map(value => value === null ? null : value / 1000)));
  const growth = option => option.series.find(series => series.type === 'line').data;
  growth(display).forEach((value, index) => value === null ? assert.equal(growth(original)[index], null) : assert.ok(Math.abs(value - growth(original)[index]) < 1e-10));
  assert.ok(display.yAxis.some(axis => axis.name === 'млн м²'));
  assert.ok(display.tooltip.formatter({ dataIndex: 15, seriesIndex: 0 }).includes('млн м²'));
  assert.ok(!display.tooltip.formatter({ dataIndex: 15, seriesIndex: 0 }).includes('undefined'));
  assert.equal(JSON.stringify(chart), before);
});

test('grouped screens keep section identity, selected-only panels, paired units and input data intact', () => {
  const chart = (id, scope) => ({ id, scope, title: id, context: 'Москва · 2026-11-10', empty: false, rows: [['n'], [0]], option: () => ({ series: [] }) });
  const charts = ['profile/annual', 'profile/structure/0', 'profile/structure/1', 'profile/construction',
    'domrf/construction', 'domrf/realization', 'domrf/sold', 'domrf/unsold', 'domrf/sales_not_open',
    'mortgage/volume/annual', 'mortgage/volume/monthly', 'mortgage/count/annual', 'mortgage/count/monthly',
    'preferential/volumeMln/annual', 'preferential/count/annual', 'preferential/volumeMln/cumulative', 'preferential/count/cumulative',
    'preferential/averageAmountMln/annual', 'preferential/ratePct/annual', 'operational/housing', 'permits/housing'].map(id => chart(id));
  const before = JSON.stringify(charts), slides = demoSlides(charts);
  assert.equal(JSON.stringify(charts), before);
  assert.deepEqual(slides.flatMap(slide => slide.charts.map(chart => chart.id)).sort(), charts.map(chart => chart.id).sort());
  const profile = slides.find(slide => slide.id === 'profile/commissioning');
  assert.equal(profile.layout, 'overview');
  assert.deepEqual(profile.charts.map(chart => chart.id), ['profile/structure/0', 'profile/structure/1', 'profile/annual']);
  assert.equal(slides.find(slide => slide.id === 'domrf/realization-structure').charts.length, 3);
  assert.equal(slides.find(slide => slide.id === 'domrf/realization').layout, 'single');
  for (const id of ['mortgage/annual', 'mortgage/monthly', 'preferential/flows/annual', 'preferential/flows/cumulative', 'preferential/characteristics/annual']) assert.equal(slides.find(slide => slide.id === id).charts.length, 2);
  assert.match(demoSourceTitle('permits/housing'), /РС/);
  assert.match(demoSourceTitle('annual/total'), /РВ/);
  assert.match(demoSourceTitle('operational/housing'), /РВ/);
  assert.equal(demoSlides([charts[0]])[0].layout, 'single');
  assert.equal(demoSlides([{ ...charts[0], empty: true }]).length, 0);
  const scoped = demoSlides([chart('profile/a/annual', 'profile/a'), chart('profile/a/structure/0', 'profile/a'), chart('profile/b/annual', 'profile/b')]);
  assert.deepEqual(scoped.map(slide => slide.charts.length), [2, 1], 'different companies must never share a composite screen');
});

test('renovation fund has no geography slides while other developer charts remain available', async () => {
  const { normalizeSnapshot } = await import('./snapshot.ts');
  const { demoProfileCharts } = await import('./DemoProfileCharts.tsx');
  const source = JSON.parse(readFileSync(new URL('../public/profile-snapshot.json', import.meta.url), 'utf8'));
  const base = source.profiles[0], ids = [];
  for (const key of ['фонд реновации', 'другой инвестор']) {
    const payload = { ...source, profiles: [{ ...base, developerKey: key, developer: key,
      housingComparison: [{ title: 'Geography', segments: [{ key: 'msk', valueM2: 100 }, { key: 'otherRf', valueM2: 200 }] }] }] };
    const snapshot = normalizeSnapshot(payload), developer = snapshot.developers[0], profile = developer.regions[0];
    const charts = demoProfileCharts(profile, { id: developer.id, name: developer.name, regions: [profile.id] }, snapshot);
    ids.push(charts.map(chart => chart.id));
    assert.ok(charts.some(chart => chart.id === 'profile/annual'));
    assert.equal(charts.filter(chart => chart.id.includes('/geography/')).length, key === 'фонд реновации' ? 0 : 1);
  }
  assert.deepEqual(ids[0], ids[1].filter(id => !id.includes('/geography/')));
});
const groupedDemoSections = [
  { source: 'sales', title: 'Распроданность', ids: ['forecast', 'monthly_percent'] },
  { source: 'apartments', title: 'Квартирография', ids: ['distribution', 'rooms'] },
  { source: 'linear', title: 'Годовой ввод линейных объектов', ids: ['roads', 'bridges', 'crossings', 'metro_stations', 'metro_tunnels', 'depots'] },
];
const groupedDemoChart = (id, overrides = {}) => ({ id, title: id, context: 'Москва · 2026-11-10', href: '/', empty: false, rows: [['n'], [0]], option: () => ({ series: [] }), ...overrides });

test('all six preferential characteristics share one annual screen and a separate cumulative screen', () => {
  const metrics = ['averageAmountMln', 'ratePct', 'termMonths', 'ownFundsPct', 'areaM2', 'priceThousandM2'];
  const charts = ['annual', 'cumulative'].flatMap(period => metrics.map(metric => groupedDemoChart(`preferential/${metric}/${period}`)));
  const slides = demoSlides(charts);
  assert.deepEqual(slides.map(slide => slide.id), ['preferential/characteristics/annual', 'preferential/characteristics/cumulative']);
  assert.ok(slides.every(slide => slide.layout === 'grid' && slide.charts.length === 6));
  assert.deepEqual(slides.flatMap(slide => slide.charts), charts);
  for (const period of ['annual', 'cumulative']) for (let mask = 1; mask < 64; mask++) {
    const selected = charts.filter(chart => chart.id.endsWith(`/${period}`)).filter((_, index) => mask & 1 << index);
    const [slide] = demoSlides(selected);
    assert.equal(slide.id, `preferential/characteristics/${period}`);
    assert.equal(slide.layout, selected.length === 1 ? 'single' : 'grid');
    assert.deepEqual(slide.charts, selected);
  }
});

test('preferential characteristics preserve scopes, periods, empty filtering and independent flow screens', () => {
  const charts = [groupedDemoChart('preferential/averageAmountMln/annual', { scope: 'msk' }),
    groupedDemoChart('preferential/ratePct/annual', { scope: 'rf' }),
    groupedDemoChart('preferential/ratePct/annual', { scope: 'msk' }),
    groupedDemoChart('preferential/termMonths/cumulative', { scope: 'msk' }),
    groupedDemoChart('preferential/ownFundsPct/annual', { scope: 'msk', empty: true }),
    groupedDemoChart('preferential/volumeMln/annual'), groupedDemoChart('preferential/count/annual')];
  const slides = demoSlides(charts);
  assert.deepEqual(slides.map(slide => [slide.id, slide.charts.length]), [
    ['preferential/characteristics/annual/msk', 2], ['preferential/characteristics/annual/rf', 1],
    ['preferential/characteristics/cumulative/msk', 1], ['preferential/flows/annual', 2],
  ]);
  assert.ok(slides.every(slide => slide.sourceTitle === demoSourceTitle('preferential/')));
});

test('characteristic panels do not repeat the shared annual or cumulative heading', () => {
  for (const [period, suffix] of [['annual', 'по годам'], ['cumulative', 'накопленный период']]) {
    const chart = groupedDemoChart(`preferential/ownFundsPct/${period}`, { title: `Собственные средства заёмщика · ${suffix}` });
    const [slide] = demoSlides([chart, groupedDemoChart(`preferential/ratePct/${period}`)]);
    assert.equal(demoPanelTitle(chart, slide), 'Собственные средства заёмщика');
    assert.equal(chart.title, `Собственные средства заёмщика · ${suffix}`);
  }
  const chart = groupedDemoChart('preferential/count/annual', { title: 'Количество кредитов · по годам' });
  assert.equal(demoPanelTitle(chart, demoSlides([chart])[0]), chart.title);
});

for (const { source, title, ids } of groupedDemoSections) test(`${source} groups every multi-chart selection on one grid and leaves a lone chart single`, () => {
  const charts = ids.map(id => groupedDemoChart(`${source}/${id}`));
  const before = JSON.stringify(charts);
  for (let mask = 1; mask < 2 ** charts.length; mask++) {
    const selection = new Set(charts.filter((_chart, index) => mask & (1 << index)).map(chart => chart.id));
    const selected = demoSelection(charts, selection), slides = demoSlides(selected);
    assert.equal(slides.length, 1, `${source}: selection ${mask}`);
    const [slide] = slides;
    assert.equal(slide.id, `${source}/overview`);
    assert.equal(slide.layout, selected.length > 1 ? 'grid' : 'single');
    assert.equal(slide.title, selected.length > 1 ? title : selected[0].title);
    assert.equal(slide.sourceTitle, demoSourceTitle(selected[0].id));
    assert.equal(slide.context, charts[0].context);
    assert.deepEqual(slide.charts, selected);
    slide.charts.forEach((chart, index) => assert.equal(chart, selected[index]));
  }
  assert.equal(JSON.stringify(charts), before, 'grouping must not mutate charts or source data');
});

test('new section grids preserve explicit scopes and never combine sources or developers', () => {
  const charts = groupedDemoSections.flatMap(({ source, ids }) => [
    groupedDemoChart(`${source}/${ids[0]}`, { scope: 'developer/a' }),
    groupedDemoChart(`${source}/${ids[0]}`, { scope: 'developer/b' }),
    groupedDemoChart(`${source}/${ids[1]}`, { scope: 'developer/a' }),
    groupedDemoChart(`${source}/${ids[0]}`),
    groupedDemoChart(`${source}/${ids[1]}`, { scope: 'developer/b', empty: true }),
  ]);
  const slides = demoSlides(charts);
  assert.equal(slides.length, 9);
  assert.equal(new Set(slides.map(slide => slide.id)).size, slides.length);
  for (const { source } of groupedDemoSections) {
    const section = slides.filter(slide => slide.id.startsWith(`${source}/`));
    assert.deepEqual(section.map(slide => slide.layout), ['grid', 'single', 'single']);
    assert.deepEqual(section.map(slide => slide.charts.map(chart => chart.scope)), [['developer/a', 'developer/a'], ['developer/b'], [undefined]]);
    assert.ok(section.every(slide => slide.sourceTitle === demoSourceTitle(`${source}/`)));
  }
});

test('new section grids retain first-seen order, empty filtering, panel contexts and unrelated groups', () => {
  const charts = [
    groupedDemoChart('sales/empty', { empty: true }),
    groupedDemoChart('permits/main'),
    groupedDemoChart('linear/roads', { context: 'Москва · км · 2026' }),
    groupedDemoChart('sales/monthly_percent'),
    groupedDemoChart('apartments/distribution'),
    groupedDemoChart('mortgage/count/annual'),
    groupedDemoChart('linear/bridges', { context: 'Москва · ед. · 2026' }),
    groupedDemoChart('apartments/rooms', { context: 'Застройщик А · Москва · 2026-11-10' }),
    groupedDemoChart('sales/forecast'),
    groupedDemoChart('mortgage/volume/annual'),
    groupedDemoChart('linear/empty', { empty: true }),
    groupedDemoChart('apartments/empty', { empty: true }),
    groupedDemoChart('profile/a/annual', { scope: 'profile/a' }),
    groupedDemoChart('profile/b/annual', { scope: 'profile/b' }),
    groupedDemoChart('profile/a/structure/0', { scope: 'profile/a' }),
  ];
  const slides = demoSlides(charts);
  assert.deepEqual(slides.map(slide => [slide.id, slide.layout]), [
    ['permits/main', 'single'], ['linear/overview', 'grid'], ['sales/overview', 'grid'],
    ['apartments/overview', 'grid'], ['mortgage/annual', 'pair'],
    ['profile/a/commissioning', 'overview'], ['profile/b/commissioning', 'single'],
  ]);
  assert.deepEqual(slides.flatMap(slide => slide.charts).map(chart => chart.id).sort(), charts.filter(chart => !chart.empty).map(chart => chart.id).sort());
  const linear = slides[1], apartments = slides[3];
  assert.equal(linear.context, 'Москва');
  assert.deepEqual(linear.charts.map(chart => demoPanelContext(chart, linear)), ['км · 2026', 'ед. · 2026']);
  assert.deepEqual(apartments.charts.map(chart => demoPanelContext(chart, apartments)), ['', 'Застройщик А · Москва · 2026-11-10']);
  for (const { source, ids } of groupedDemoSections) {
    const empty = groupedDemoChart(`${source}/empty`, { empty: true }), chart = groupedDemoChart(`${source}/${ids[0]}`);
    assert.deepEqual(demoSlides([empty]), []);
    const [single] = demoSlides([empty, chart]);
    assert.equal(single.layout, 'single');
    assert.equal(single.title, chart.title);
    assert.deepEqual(single.charts, [chart]);
    assert.deepEqual(demoSlides(demoSelection([empty, chart], new Set(['obsolete', empty.id]))), []);
  }
});

test('real sales, apartment and six linear adapters produce one logical screen per selected source', async t => {
  t.mock.method(globalThis, 'fetch', async url => Response.json(fixtures.response(url)));
  for (const { source, ids } of groupedDemoSections) {
    const charts = await demoSources.find(item => item.id === source).load(new AbortController().signal);
    const selected = demoSelection(charts, null), slides = demoSlides(selected);
    assert.equal(selected.length, ids.length, source);
    assert.equal(slides.length, 1, source);
    assert.equal(slides[0].layout, 'grid');
    assert.equal(slides[0].sourceTitle, demoSourceTitle(`${source}/`));
    assert.deepEqual(slides[0].charts, selected);
  }
});

test('catalog reconciliation retries once for changed versions and 404, but never hides permanent errors', async () => {
  let calls = 0;
  const changed = await demoVersioned(async () => ({ version: `v${++calls}` }), async () => ({ version: 'v2' }));
  assert.equal(changed.version, 'v2'); assert.equal(calls, 2);
  calls = 0;
  await demoVersioned(async () => ({ version: 'v1' }), async () => { if (!calls++) throw new ApiError(404); return { version: 'v1' }; }); assert.equal(calls, 2);
  calls = 0;
  await assert.rejects(demoVersioned(async () => ({ version: 'v1' }), async () => { calls++; throw new ApiError(503); }), /503/); assert.equal(calls, 1);
  calls = 0;
  await assert.rejects(demoVersioned(async () => ({ version: 'v1' }), async () => { calls++; return { version: 'other' }; }), /Источник изменился/); assert.equal(calls, 2);
});

test('focus screens require exactly one selected primary and never auto-add missing charts', () => {
  const focus = { group: 'permits/structure', cohort: 'v1/msk/2026-07/general', title: 'Общая площадь и состав', detailTitle: 'Состав', detailLayout: 'grid' };
  const charts = ['main', 'housing', 'nonres'].map((id, i) => groupedDemoChart(`permits/${id}`, { focus: { ...focus, role: i ? 'detail' : 'primary' } }));
  const before = JSON.stringify(charts);
  for (let mask = 1; mask < 8; mask++) {
    const selected = charts.filter((_, i) => mask & 1 << i), [slide] = demoSlides(selected);
    const hasPrimary = selected.some(chart => chart.focus.role === 'primary');
    assert.equal(slide.layout, selected.length === 1 ? 'single' : hasPrimary ? 'focus' : 'grid');
    assert.equal(slide.primaryId, selected.length > 1 && hasPrimary ? 'permits/main' : undefined);
    if (!hasPrimary && selected.length > 1) assert.equal(slide.title, 'Состав');
    assert.deepEqual(slide.charts, selected);
  }
  const reordered = demoSlides([charts[2], charts[0], charts[1]])[0];
  assert.deepEqual(reordered.charts.map(chart => chart.id), ['permits/main', 'permits/nonres', 'permits/housing']);
  assert.equal(JSON.stringify(charts), before);
  const ambiguous = demoSlides([charts[0], { ...charts[1], focus: { ...focus, role: 'primary' } }])[0];
  assert.equal(ambiguous.layout, 'grid'); assert.equal(ambiguous.primaryId, undefined);
});

test('focus grouping separates region/version/period/area cohorts and unrelated sources', () => {
  const focus = { group: 'same', cohort: 'v1/msk/m7/living', title: 'Same title', detailLayout: 'rings' };
  const charts = [groupedDemoChart('domrf/main', { focus: { ...focus, role: 'primary' } }),
    groupedDemoChart('domrf/a', { focus: { ...focus, role: 'detail' } }),
    ...['v2/msk/m7/living', 'v1/rf/m7/living', 'v1/msk/m8/living', 'v1/msk/m7/general'].map((cohort, i) => groupedDemoChart(`domrf/other-${i}`, { focus: { ...focus, cohort, role: 'detail' } })),
    groupedDemoChart('permits/foreign', { focus: { ...focus, role: 'detail' } })];
  const slides = demoSlides(charts);
  assert.equal(slides.length, 6); assert.equal(new Set(slides.map(slide => slide.id)).size, 6);
  assert.deepEqual(slides[0].charts.map(chart => chart.id), ['domrf/main', 'domrf/a']);
  assert.ok(slides.slice(1).every(slide => slide.layout === 'single'));
});

test('a shared legend requires identical categories, colors and line styles without mutating options', () => {
  const option = { series: [{ name: 'A', type: 'bar', data: [0, null, 2], itemStyle: { color: '#123456' } }, { name: 'B', type: 'line', data: [3, 4, 5], itemStyle: { color: '#abcdef', borderType: 'dashed' } }] };
  const chart = id => groupedDemoChart(id, { option: () => option });
  const charts = [chart('test/a'), chart('test/b')], before = JSON.stringify(option);
  assert.equal(commonDemoLegend(charts, 'light').length, 2);
  assert.deepEqual(commonDemoLegend([charts[0]], 'light'), []);
  for (const edit of [s => s.name = 'C', s => s.itemStyle.color = '#000000', s => s.itemStyle.borderType = 'solid']) {
    const changed = structuredClone(option); edit(changed.series[1]);
    assert.deepEqual(commonDemoLegend([charts[0], { ...charts[1], option: () => changed }], 'light'), []);
  }
  assert.equal(JSON.stringify(option), before);
  assert.deepEqual(commonDemoLegend(charts.map(chart => ({ ...chart, option: () => ({ series: [{ name: 'Unknown color', type: 'bar', data: [1] }] }) })), 'light'), []);
});

test('demo program palette is isolated from ordinary charts and preserves source data', () => {
  const source = { series: [{ name: 'Семейная ипотека', type: 'bar', data: [0, null, 10], itemStyle: { color: '#ffffff' } }] };
  const before = JSON.stringify(source), shown = demoPalette(source, 'preferential/count/annual');
  assert.equal(shown.series[0].itemStyle.color, '#5a9296');
  assert.equal(demoPalette(source, 'preferential/count/annual', 'dark').series[0].itemStyle.color, '#73a9ae');
  assert.deepEqual(shown.series[0].data, source.series[0].data);
  assert.equal(JSON.stringify(source), before);
  assert.equal(demoPalette(source, 'mortgage/rates'), source);
  assert.equal(demoSummaryText({ value: null, unit: '%', context: '' }), '—');
  assert.equal(demoSummaryText({ value: 0, unit: '%', context: '' }), '0');
  assert.equal(demoSummaryText({ value: 5.91566, unit: '%', context: '', digits: 2 }), '5,92');
});

test('DOM.RF stays an atomic block and identifies each period when history lags the current snapshot', async t => {
  let mismatched = false;
  t.mock.method(globalThis, 'fetch', async url => {
    const data = structuredClone(fixtures.response(url));
    if (mismatched) { data.sales.history[0].period = '2026-04'; data.sales.history[0].label = 'Апрель 2026'; }
    return Response.json(data);
  });
  const adapter = demoSources.find(source => source.id === 'domrf');
  const charts = await adapter.load(new AbortController().signal), slide = demoSlides(charts).find(slide => slide.layout === 'focus');
  assert.equal(slide.primaryId, 'domrf/realization');
  assert.deepEqual(slide.charts.map(chart => chart.id), ['domrf/realization', 'domrf/sold', 'domrf/unsold']);
  mismatched = true;
  const lagged = demoBlocks(demoMainCharts(await adapter.load(new AbortController().signal))).find(block => block.id === 'domrf/realization-structure');
  assert.equal(lagged.charts.length, 4);
  assert.ok(lagged.charts[0].context.includes('Апрель 2026'));
  assert.ok(lagged.charts[1].context.includes('Май 2026'));
  assert.equal(lagged.context, 'Москва');
});

test('permit demo sends one explicit period to the main chart and its breakdown', async t => {
  const calls = [];
  t.mock.method(globalThis, 'fetch', async input => {
    const url = new URL(input, 'http://localhost'), data = structuredClone(fixtures.response(url)); calls.push(url);
    data.selection.month = Number(url.searchParams.get('month'));
    data.selection.structure.monthTo = Number(url.searchParams.get('structure_month_to'));
    for (const kind of Object.keys(data.controls.monthsByKind)) data.controls.monthsByKind[kind] = Array.from({ length: 12 }, (_, i) => i + 1);
    return Response.json(data);
  });
  const charts = await demoSources.find(source => source.id === 'permits').load(new AbortController().signal, { month: 2, livingOnly: false });
  assert.equal(calls[0].searchParams.get('month'), '2'); assert.equal(calls[0].searchParams.get('structure_month_to'), '2');
  assert.equal(calls[0].searchParams.get('structure_month_from'), '1'); assert.equal(calls[0].searchParams.get('structure_mode'), 'period');
  assert.ok(demoSlides(demoMainCharts(charts)).every(slide => slide.layout === 'single' && slide.charts.length === 1));
});

test('preferential summaries never invent an overall mean across programs', async t => {
  let soleProgram = false, missingAmount = false;
  t.mock.method(globalThis, 'fetch', async input => {
    const data = structuredClone(fixtures.response(input));
    if ('characteristicsAnnual' in data && soleProgram) for (const rows of [data.characteristicsAnnual, data.characteristicsCumulative]) {
      for (const row of rows) for (const program of ['preferential', 'it']) for (const key of Object.keys(row.programs[program])) row.programs[program][key] = null;
      if (missingAmount) rows.at(-1).programs.family.averageAmountMln = null;
    }
    return Response.json(data);
  });
  const adapter = demoSources.find(source => source.id === 'preferential');
  const initial = await adapter.load(new AbortController().signal);
  assert.ok(initial.filter(chart => chart.id.includes('averageAmountMln')).every(chart => !chart.summary));
  assert.equal(initial.find(chart => chart.id === 'preferential/volumeMln/annual').summary.value, .03);
  soleProgram = true;
  const one = await adapter.load(new AbortController().signal);
  assert.ok(one.filter(chart => chart.id.includes('averageAmountMln')).every(chart => chart.summary.value === 5 && /Семейная/.test(chart.summary.context)));
  missingAmount = true;
  assert.ok((await adapter.load(new AbortController().signal)).filter(chart => chart.id.includes('averageAmountMln')).every(chart => !chart.summary));
});
test('every chart page has an explicit source, without whole-page mounts, iframes or static image slides', () => {
  assert.equal(demoSources.length, 13); assert.equal(new Set(demoSources.map(source => source.id)).size, 13);
  const source = readFileSync(new URL('./DemoPage.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /<iframe|html2canvas|toDataURL|<img[^>]+(?:\.png|\.jpe?g)/);
  assert.match(source, /<Chart /); assert.match(source, /IntersectionObserver/); assert.match(source, /createPortal/);
});

test('demo starts with no selection, a disabled start action, and named section checkboxes', async () => {
  const { createElement } = await import('react'), { renderToStaticMarkup } = await import('react-dom/server');
  const { default: DemoPage } = await import('./DemoPage.tsx');
  const html = renderToStaticMarkup(createElement(DemoPage, { theme: 'light' }));
  assert.match(html, /Блоков: 0 \/ 0/);
  assert.match(html, /<button[^>]*class="demo-start"[^>]*disabled=""/);
  assert.equal((html.match(/checked=""/g) ?? []).length, 1, 'only browser fullscreen is checked by default');
  for (const source of demoBlockSources) assert.ok(html.includes(`aria-label="Все блоки раздела: ${source.title}"`));
  assert.ok(!html.includes('data-demo-source="profile"'));
});

test('preview and viewer share the presentation renderer, without extra growth canvases or progress UI', () => {
  const source = readFileSync(new URL('./DemoPage.tsx', import.meta.url), 'utf8');
  assert.match(source, /canvas \?\? element/);
  assert.match(source, /width = surface\.clientWidth, height = surface\.clientHeight/);
  assert.match(source, /entry\.option\(theme, Math\.max\(240, width\), \[\.\.\.activeHidden\], height\)/);
  assert.match(source, /const presented = demoPresentationOption\(built, width, height, activeHidden, entry\.id\)/);
  assert.match(source, /useSlideClock\(step, seconds, paused, next\)/);
  assert.doesNotMatch(source, /demo-growth-chart|permitGrowthOption|demo-progress|progressbar/);
  const css = readFileSync(new URL('./demo.css', import.meta.url), 'utf8');
  assert.match(css, /\.demo-viewer-controls\[hidden\]\s*\{\s*display: none/);
  assert.match(css, /\.demo-full-chart \.chart-data, \.demo-full-chart \.chart-data-panel\s*\{\s*display: none/);
  assert.doesNotMatch(css, /font-size:[^;}]*\bvw\b/);
});
for (const source of demoSources) test(`real ${source.id} adapter shares one normalized report, preserves data, and builds responsive live options`, async t => {
  const calls = [], signal = new AbortController().signal;
  t.mock.method(globalThis, 'fetch', async (url, options) => { calls.push(url); assert.equal(options.signal, signal); return Response.json(fixtures.response(url)); });
  const charts = await source.load(signal);
  assert.ok(charts.length > 0, source.id); assert.equal(new Set(charts.map(chart => chart.id)).size, charts.length);
  const before = JSON.stringify(charts.map(chart => chart.rows));
  for (const chart of charts) {
    assert.ok(chart.context); assert.ok(chart.href.startsWith('/')); assert.ok(chart.rows.length);
    for (const width of [280, 1200]) for (const theme of ['light', 'dark']) {
      const option = chart.option(theme, width, []); assert.ok(Array.isArray(option.series));
      const names = option.series.map(series => series.name), hidden = chart.option(theme, width, names.slice(0, 1));
      assert.deepEqual(hidden.series.map(series => series.name), names, `${chart.id}: hidden legend must remain restorable`);
    }
  }
  assert.equal(JSON.stringify(charts.map(chart => chart.rows)), before);
  assert.equal(new Set(calls).size, calls.length, `${source.id} must not refetch per thumbnail`);
  if (source.id === 'preferential') assert.equal(charts.length, 16);
  if (source.id === 'annual') { assert.equal(charts.length, 7); assert.equal(charts[0].option('light', 1000, []).series.at(-1).label.show, true); }
  if (source.id === 'permits') {
    const option = charts[0].option('light', 1000, [], 700);
    assert.equal(option.grid.length, 2, 'bars and growth share one canvas');
    assert.ok(option.series.some(series => series.type === 'line' && series.yAxisIndex === 0));
    assert.ok(option.series.some(series => series.type === 'bar' && series.yAxisIndex === 1));
    assert.equal('growth' in charts[0], false);
  }
});
test('source errors and cancellations propagate instead of silently returning empty charts', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response('', { status: 503 }));
  await assert.rejects(demoSources.find(source => source.id === 'linear').load(new AbortController().signal), /503/);
  const controller = new AbortController(); controller.abort();
  globalThis.fetch = async (_url, options) => { options.signal.throwIfAborted(); };
  await assert.rejects(demoSources.find(source => source.id === 'linear').load(controller.signal), { name: 'AbortError' });
});

test('explicit developer and period options reach only their adapter and preserve truthful profile scope', async t => {
  const calls = [], signal = new AbortController().signal;
  t.mock.method(globalThis, 'fetch', async url => {
    calls.push(String(url));
    const result = structuredClone(fixtures.response(url)), query = new URL(url, 'http://localhost').searchParams;
    if (new URL(url, 'http://localhost').pathname === '/api/v1/mortgage') {
      result.selection.month = Number(query.get('month'));
      for (const row of result.annual) for (const metric of ['volume', 'count']) row[metric].actualThroughMonth = result.selection.month;
    }
    if (new URL(url, 'http://localhost').pathname === '/api/v1/preferential-mortgage') {
      result.selection.month = Number(query.get('month'));
      result.selection.characteristicMonth = Number(query.get('characteristicMonth'));
      for (const row of result.cumulative) row.throughMonth = result.selection.month;
      for (const row of result.characteristicsCumulative) {
        row.throughMonth = result.selection.characteristicMonth;
        for (const metric of Object.keys(row.throughMonths)) row.throughMonths[metric] = row.throughMonth;
        for (const metrics of Object.values(row.programThroughMonths)) for (const metric of Object.keys(metrics)) metrics[metric] = row.throughMonth;
      }
    }
    return Response.json(result);
  });
  const profile = await demoSources.find(source => source.id === 'profile').load(signal, { developer: 'самолет', region: 'rf' });
  assert.ok(profile.length);
  assert.ok(profile.every(chart => chart.context.startsWith('САМОЛЕТ · Москва')));
  assert.ok(profile.every(chart => chart.scope === `profile/${encodeURIComponent('самолет')}`));
  assert.ok(calls.some(url => new URL(url, 'http://localhost').searchParams.get('developer') === 'самолет'));
  calls.length = 0;
  await demoSources.find(source => source.id === 'mortgage').load(signal, { region: 'msk', month: 2 });
  assert.equal(new URL(calls.at(-1), 'http://localhost').searchParams.get('month'), '2');
  calls.length = 0;
  await demoSources.find(source => source.id === 'preferential').load(signal, { region: 'msk', month: 3 });
  const query = new URL(calls.at(-1), 'http://localhost').searchParams;
  assert.equal(query.get('month'), '3');
  assert.equal(query.get('characteristicMonth'), '3');
  await assert.rejects(demoSources.find(source => source.id === 'mortgage').load(signal, { region: 'rf' }), /регион/);
});
test('missing Moscow never silently falls back to RF while the default region control still says Moscow', async t => {
  const calls = [];
  t.mock.method(globalThis, 'fetch', async url => {
    calls.push(String(url));
    assert.ok(String(url).includes('/catalog'), 'no report should load for an unavailable region');
    const result = structuredClone(fixtures.response(url));
    result.regions = result.regions.some(region => region.id === 'rf') ? result.regions.filter(region => region.id === 'rf') : [{ ...result.regions[0], id: 'rf', label: 'Российская Федерация' }];
    if ('defaultRegion' in result) result.defaultRegion = 'rf';
    return Response.json(result);
  });
  for (const id of ['apartments', 'sales', 'annual', 'mortgage', 'preferential']) for (const options of [undefined, { region: 'msk' }]) {
    calls.length = 0;
    await assert.rejects(demoSources.find(source => source.id === id).load(new AbortController().signal, options), /регион/);
    assert.equal(calls.length, 1);
  }
});

test('home has no update status or update request; brand and pinned Home use real accessible links', async () => {
  const { createElement } = await import('react'), { renderToStaticMarkup } = await import('react-dom/server');
  const { Home } = await import('./ServicePages.tsx'), { default: Sidebar } = await import('./Sidebar.tsx');
  const home = renderToStaticMarkup(createElement(Home, { navigate() {} }));
  assert.doesNotMatch(home, /Последнее обновление|Свежесть источников|Обновить сводку/); assert.match(home, /href="\/demo"/);
  const sidebar = renderToStaticMarkup(createElement(Sidebar, { open: false, onClose() {}, compact: false, onCompact() {}, path: '/home', onNavigate() {} }));
  assert.match(sidebar, /<a class="brand" href="\/home" aria-label=/); assert.match(sidebar, /class="navigation-home"/); assert.match(sidebar, /aria-current="page"/);
});

const stockSeed = JSON.parse(readFileSync(new URL('../../data/imports/moscow-property-2026-11-05.json', import.meta.url), 'utf8'));
const stockGeometry = JSON.parse(readFileSync(new URL('../public/moscow-property-districts.geojson', import.meta.url), 'utf8'));
const stockFixture = () => ({ ...structuredClone(stockSeed), selected: structuredClone(stockSeed.city), okrugs: [], selection: { districts: [], okrugs: [], districtIds: [] } });

test('existing-stock demonstration is one selectable screen with a coherent city/map snapshot', async t => {
  const report = stockFixture(), before = JSON.stringify(report), calls = [], signal = new AbortController().signal;
  // A district previously selected on the ordinary page must not change this city-wide screen.
  report.selected = report.districts[0];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    calls.push(url); assert.equal(options.signal, signal); assert.equal(options.credentials, 'same-origin');
    return Response.json(url === '/api/v1/moscow-property' ? report : stockGeometry);
  });
  const source = demoBlockSources.find(source => source.id === 'moscow-property');
  const charts = demoMainCharts(await source.load(signal));
  const blocks = demoBlocks(charts), block = blocks[0], data = block.charts[0].stock;
  assert.deepEqual(calls, ['/api/v1/moscow-property', '/moscow-property-districts.geojson']);
  assert.equal(blocks.length, 1); assert.equal(block.layout, 'stock'); assert.equal(block.title, 'Существующее положение');
  assert.equal(block.sourceTitle, 'Недвижимость Москвы'); assert.match(block.context, /05\.11\.2026/);
  assert.deepEqual(demoBlockSelection(blocks, new Set()), []);
  assert.deepEqual(demoBlockSelection(blocks, new Set([block.id])), [block]);
  assert.deepEqual(demoBlockSelection(blocks, new Set(['moscow-property/housing'])), []);
  assert.equal(data.version, report.version);
  assert.deepEqual(data.totals.map(row => row.areaM2), [report.city.totalM2, report.city.housingM2, report.city.nonresidentialM2]);
  assert.ok(Math.abs(data.housingPercent + data.nonresidentialPercent - 100) < 1e-10);
  assert.equal(data.map.shapes.length, 132);
  assert.equal(new Set(data.map.shapes.map(shape => shape.id)).size, 132);
  assert.ok(data.map.bounds.every(Number.isFinite));
  assert.ok(data.map.shapes.every(shape => shape.path.startsWith('M') && /^#[a-f0-9]{6}$/i.test(shape.color)));
  assert.deepEqual(data.groups.map(group => group.id), ['social', 'mpt', 'utilities']);
  assert.ok(data.groups.reduce((sum, group) => sum + group.sharePercent, 0) < 100, 'do not distribute dachas among three functional groups');
  for (const group of data.groups) assert.equal(group.sharePercent, group.areaM2 / report.city.nonresidentialM2 * 100);
  report.selected = structuredClone(stockSeed.city);
  assert.equal(JSON.stringify(report), before, 'the display adapter does not mutate source values');
});

test('existing-stock screen renders only three totals, map, shares and functional groups', async () => {
  const { moscowStockDemo } = await import('./demoMoscowStockData.ts');
  const { DemoMoscowStock } = await import('./DemoMoscowStock.tsx');
  const { createElement } = await import('react'), { renderToStaticMarkup } = await import('react-dom/server');
  const chart = moscowStockDemo(stockFixture(), stockGeometry), before = JSON.stringify(chart.stock);
  const html = renderToStaticMarkup(createElement(DemoMoscowStock, { data: chart.stock }));
  for (const label of ['Всего недвижимости', 'Жилые объекты', 'Нежилые объекты', '644,7', '407,7', '237', '63,2%', '36,8%', 'СОЦ-БЫТ', 'МПТ', 'ЖКХ']) assert.ok(html.includes(label), label);
  assert.equal((html.match(/<path /g) ?? []).length, 132);
  assert.match(html, /Доля нежилой площади по районам/); assert.match(html, /openstreetmap.org\/copyright/);
  assert.doesNotMatch(html, /Жилая площадь|В жилой площади|В нежилой площади|Магазины|Школы|Поликлиники|категори|<button|<select|<input/);
  assert.equal(JSON.stringify(chart.stock), before);
});

test('stock source fails explicitly on missing geometry, invalid composition, server errors and cancellation', async t => {
  const { moscowStockDemo } = await import('./demoMoscowStockData.ts');
  const geometry = structuredClone(stockGeometry); geometry.features.pop();
  assert.throws(() => moscowStockDemo(stockFixture(), geometry), /Границы/);
  const report = stockFixture(); report.city.groups.pop();
  assert.throws(() => moscowStockDemo(report, stockGeometry), /функционального состава/);
  report.city.groups = stockSeed.city.groups.map(group => ({ ...group, areaM2: stockSeed.city.nonresidentialM2 }));
  assert.throws(() => moscowStockDemo(report, stockGeometry), /превышает/);
  const source = demoBlockSources.find(source => source.id === 'moscow-property');
  t.mock.method(globalThis, 'fetch', async () => new Response('', { status: 503 }));
  await assert.rejects(source.load(new AbortController().signal), /503/);
  const controller = new AbortController(); controller.abort();
  globalThis.fetch = async (_url, options) => options.signal.throwIfAborted();
  await assert.rejects(source.load(controller.signal), { name: 'AbortError' });
});


test('weekly demonstration loads total latest-week data with automatic September range and no controls', async t => {
  const calls = [];
  t.mock.method(globalThis, 'fetch', async input => { calls.push(String(input)); return Response.json(fixtures.response(input)); });
  const source = demoBlockSources.find(source => source.id === 'weekly');
  const charts = demoMainCharts(await source.load(new AbortController().signal));
  const blocks = demoBlocks(charts);
  assert.equal(blocks.length, 1); assert.equal(blocks[0].layout, 'weekly');
  assert.equal(charts[0].weekly.week, '2026-W39');
  assert.equal(charts[0].weekly.metric, 'total');
  assert.ok(calls.some(url => url.includes('metric=total&mode=week')));
  assert.deepEqual(charts[0].rows.slice(1).map(row => row[0]), ['2026-W37', '2026-W38', '2026-W39']);
});

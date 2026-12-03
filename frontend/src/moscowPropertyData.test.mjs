import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { cityNonresidentialCategories, stockColor, stockReport, stockShapes, stockShapeSelection, stockExportUrl, selectionDistricts, toggleStockDistrict, toggleStockOkrug } from './moscowPropertyData.ts';

const source = JSON.parse(readFileSync(new URL('../../data/imports/moscow-property-2026-11-05.json', import.meta.url), 'utf8'));
const report = { ...source, selected: source.city, okrugs: [], selection: { districts: [], okrugs: [], districtIds: [] } };
const geometry = JSON.parse(readFileSync(new URL('../public/moscow-property-districts.geojson', import.meta.url), 'utf8'));
const okrugGeometry = JSON.parse(readFileSync(new URL('../public/moscow-property-okrugs.geojson', import.meta.url), 'utf8'));
const okrugs = okrugGeometry.features.map(feature => ({ ...feature.properties }));

test('historical snapshots remain selectable and export requests pin the displayed date', () => {
  const snapshots = [{ sourceDate: '2026-12-01', version: 'latest' }, { sourceDate: report.sourceDate, version: report.version }];
  assert.deepEqual(stockReport({ ...report, snapshots }).snapshots, snapshots);
  for (const invalid of [[], [...snapshots, snapshots[0]], [{ sourceDate: 'bad-date', version: report.version }], [{ sourceDate: report.sourceDate, version: 'wrong' }]]) assert.throws(() => stockReport({ ...report, snapshots: invalid }));
  const url = new URL(stockExportUrl('source_date=2026-11-05&district=one&district=two', 'map', report.version), 'http://fixture.test');
  assert.equal(url.searchParams.get('source_date'), '2026-11-05');
  assert.deepEqual(url.searchParams.getAll('district'), ['one', 'two']);
  assert.equal(url.searchParams.get('required_version'), report.version);
});

test('December source uses the same district geometry and preserves the housing classification', () => {
  const next = JSON.parse(readFileSync(new URL('../../data/imports/moscow-property-2026-12-01.json', import.meta.url), 'utf8'));
  const selected = stockReport({ ...next, selected: next.city, okrugs: [], selection: { districts: [], okrugs: [], districtIds: [] } });
  assert.equal(selected.sourceDate, '2026-12-01');
  assert.equal(selected.city.records, 296455);
  assert.ok(selected.city.housingM2 > report.city.housingM2);
  assert.equal(stockShapes(geometry, selected.districts).shapes.length, 132);
  assert.ok(Math.abs(cityNonresidentialCategories(selected.city).reduce((sum, row) => sum + row.areaM2, 0) - selected.city.nonresidentialM2) < .01);
});

test('color bands have explicit lower-inclusive boundaries and missing is gray', () => {
  assert.notEqual(stockColor(29.999), stockColor(30));
  assert.notEqual(stockColor(39.999), stockColor(40));
  assert.notEqual(stockColor(69.999), stockColor(70));
  assert.equal(stockColor(70), stockColor(100));
  assert.equal(stockColor(null), stockColor(NaN));
});

test('all 132 districts project to selectable shapes with valid bounds', () => {
  const { shapes, bounds } = stockShapes(geometry, source.districts);
  assert.equal(shapes.length, 132);
  assert.ok(bounds.every(Number.isFinite));
  assert.ok(shapes.every(shape => shape.path.startsWith('M') && shape.path.endsWith('Z') && !shape.path.includes('NaN')));
  assert.ok(!shapes.some(shape => shape.id === 'unassigned'));
  const mismatch = structuredClone(geometry);
  mismatch.features.pop();
  assert.throws(() => stockShapes(mismatch, source.districts), /Границы/);
});

test('okrug mode projects 12 selectable merged zones, including multipart territories', () => {
  const { shapes, bounds } = stockShapes(okrugGeometry, okrugs);
  assert.equal(shapes.length, 12);
  assert.equal(new Set(shapes.map(row => row.id)).size, 12);
  assert.ok(bounds.every(Number.isFinite));
  assert.ok(okrugGeometry.features.some(feature => feature.geometry.coordinates.length > 1));
  const covered = okrugs.flatMap(row => row.districtIds);
  assert.equal(covered.length, 132);
  assert.equal(new Set(covered).size, 132);
  const cao = okrugs.find(row => row.id === 'ЦАО');
  assert.equal(stockShapeSelection('ЦАО', [], okrugs), false);
  assert.equal(stockShapeSelection('ЦАО', [cao.districtIds[0]], okrugs), 'mixed');
  assert.equal(stockShapeSelection('ЦАО', cao.districtIds, okrugs), true);
});

test('city and district reports preserve actual selected data; invalid IDs do not fall back', () => {
  assert.equal(stockReport(report).selected.name, 'Москва');
  const district = source.districts.find(row => row.name === 'Бекасово');
  assert.equal(stockReport({ ...report, selected: district }).selected.id, district.id);
  assert.throws(() => stockReport({ ...report, selected: { ...district, id: 'invented' } }), /район/);
  assert.throws(() => stockReport({ ...report, city: { ...source.city, totalM2: 1 } }), /баланс/);
});

test('Excel request preserves repeated territorial filters and pins the displayed data version', () => {
  const query = new URLSearchParams([['district', 'district-a'], ['district', 'district-b'], ['okrug', 'ЦАО']]);
  const url = new URL(stockExportUrl(query.toString(), 'categories', 'version-2026'), 'http://dashboard.test');
  assert.deepEqual(url.searchParams.getAll('district'), ['district-a', 'district-b']);
  assert.deepEqual(url.searchParams.getAll('okrug'), ['ЦАО']);
  assert.equal(url.searchParams.get('kind'), 'categories');
  assert.equal(url.searchParams.get('required_version'), 'version-2026');
});

test('multiple territories form a union, and a district can be removed from a selected okrug', () => {
  const rows = source.districts, cao = rows.filter(row => row.okrugs.includes('ЦАО'));
  const zao = rows.filter(row => row.okrugs.includes('ЗАО'));
  const picked = selectionDistricts(rows, [cao[0].id, zao[0].id], ['ЦАО']);
  assert.equal(picked.length, cao.length + 1);
  assert.equal(new Set(picked).size, picked.length);
  const next = toggleStockDistrict(rows, [zao[0].id], ['ЦАО'], cao[0].id);
  assert.deepEqual(next.okrugs, []);
  assert.equal(next.districts.length, cao.length);
  assert.ok(!next.districts.includes(cao[0].id));
  assert.ok(next.districts.includes(zao[0].id));
  const all = toggleStockOkrug(rows, [cao[0].id, zao[0].id], [], 'ЦАО');
  assert.deepEqual(all.okrugs, ['ЦАО']);
  assert.deepEqual(all.districts, [zao[0].id]);
  const cleared = toggleStockOkrug(rows, all.districts, all.okrugs, 'ЦАО');
  assert.deepEqual(cleared.okrugs, []);
  assert.deepEqual(cleared.districts, [zao[0].id]);
});

test('dachas do not contribute to residential objects or their living/nonliving split', () => {
  const housing = source.city.categories.find(row => row.id === '01');
  assert.equal(source.city.housingM2, housing.areaM2);
  assert.equal(source.city.categories.find(row => row.id === 'dachas').group, 'other');
  assert.ok(Math.abs(source.city.housingLivingM2 + source.city.housingNonlivingM2 - housing.areaM2) < .01);
});

test('city nonhousing overview includes every nonhousing category and reconciles to the city total', () => {
  const rows = cityNonresidentialCategories(source.city);
  assert.ok(!rows.some(row => row.id === '01'));
  for (const id of ['02', '03', '04', '05', '06', 'dachas']) assert.ok(rows.some(row => row.id === id));
  assert.ok(Math.abs(rows.reduce((sum, row) => sum + row.areaM2, 0) - source.city.nonresidentialM2) < .01);
  assert.ok(Math.abs(rows.reduce((sum, row) => sum + row.sharePercent, 0) - 100) < 1e-8);
  const selectedDistrict = source.districts.find(row => row.name === 'Арбат');
  const selectedReport = stockReport({ ...report, selected: selectedDistrict });
  assert.deepEqual(cityNonresidentialCategories(selectedReport.city), rows);
  assert.throws(() => cityNonresidentialCategories({ ...source.city, categories: undefined }), /Нет состава/);
  assert.throws(() => cityNonresidentialCategories({ ...source.city, nonresidentialM2: 1 }), /не совпадает/);
});

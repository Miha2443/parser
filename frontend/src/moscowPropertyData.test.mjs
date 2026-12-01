import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { stockColor, stockReport, stockShapes, stockExportRows } from './moscowPropertyData.ts';

const source = JSON.parse(readFileSync(new URL('../../data/imports/moscow-property-2026-11-05.json', import.meta.url), 'utf8'));
const report = { ...source, selected: source.city };
const geometry = JSON.parse(readFileSync(new URL('../public/moscow-property-districts.geojson', import.meta.url), 'utf8'));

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

test('city and district reports preserve actual selected data; invalid IDs do not fall back', () => {
  assert.equal(stockReport(report).selected.name, 'Москва');
  const district = source.districts.find(row => row.name === 'Бекасово');
  assert.equal(stockReport({ ...report, selected: district }).selected.id, district.id);
  assert.throws(() => stockReport({ ...report, selected: { ...district, id: 'invented' } }), /район/);
  assert.throws(() => stockReport({ ...report, city: { ...source.city, totalM2: 1 } }), /баланс/);
});

test('district export contains all city records, unassigned areas and raw square meters', () => {
  const rows = stockExportRows(report);
  assert.equal(rows.length, 135);
  assert.equal(rows[1][1], source.city.totalM2);
  assert.equal(rows.at(-1)[0], 'Без района');
  assert.equal(rows[1][4], source.city.nonresidentialPercent);
  assert.equal(rows[1][10], '2026-11-05');
});

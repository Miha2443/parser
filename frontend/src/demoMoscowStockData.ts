import { request } from './data.ts';
import type { DemoChart, DemoSource } from './demoData';
import { stockColor, stockReport, stockShapes } from './moscowPropertyData.ts';
import type { BoundaryCollection, StockShape } from './moscowPropertyData';

type StockMetric = { id: string; label: string; areaM2: number; color: string };
export type DemoMoscowStockData = {
  version: string;
  totals: StockMetric[];
  housingPercent: number | null;
  nonresidentialPercent: number | null;
  groups: (StockMetric & { sharePercent: number | null })[];
  map: { bounds: number[]; shapes: (StockShape & { color: string; nonresidentialPercent: number | null })[] };
};
const housingColor = '#608d7b', nonresidentialColor = '#b4976f';
const groupSpecs = [
  { id: 'social', label: 'СОЦ-БЫТ', color: '#547c9b' },
  { id: 'mpt', label: 'МПТ', color: '#78988c' },
  { id: 'utilities', label: 'ЖКХ', color: '#b09470' },
];
const percent = (part: number, total: number) => total > 0 ? part / total * 100 : null;

export function moscowStockDemo(raw: unknown, geometry: BoundaryCollection): DemoChart {
  const report = stockReport(raw), city = report.city;
  const groups = groupSpecs.map(spec => {
    const matches = city.groups.filter(group => group.id === spec.id), group = matches[0];
    if (matches.length !== 1 || !Number.isFinite(group.areaM2) || group.areaM2 < 0) throw new Error('Нет проверенного функционального состава Москвы.');
    return { ...spec, areaM2: group.areaM2, sharePercent: percent(group.areaM2, city.nonresidentialM2) };
  });
  if (groups.reduce((sum, group) => sum + group.areaM2, 0) > city.nonresidentialM2 + .01) throw new Error('Функциональный состав превышает нежилую площадь Москвы.');
  const districts = new Map(report.districts.map(row => [row.id, row]));
  const projected = stockShapes(geometry, report.districts);
  const stock: DemoMoscowStockData = {
    version: report.version,
    totals: [
      { id: 'total', label: 'Всего недвижимости', areaM2: city.totalM2, color: '#547c9b' },
      { id: 'housing', label: 'Жилые объекты', areaM2: city.housingM2, color: housingColor },
      { id: 'nonresidential', label: 'Нежилые объекты', areaM2: city.nonresidentialM2, color: nonresidentialColor },
    ],
    housingPercent: percent(city.housingM2, city.totalM2),
    nonresidentialPercent: percent(city.nonresidentialM2, city.totalM2),
    groups,
    map: { bounds: projected.bounds, shapes: projected.shapes.map(shape => {
      const row = districts.get(shape.id)!;
      const share = percent(row.nonresidentialM2, row.totalM2);
      return { ...shape, nonresidentialPercent: share, color: stockColor(share) };
    }) },
  };
  const date = report.sourceDate.split('-').reverse().join('.');
  return {
    id: 'moscow-property/stock', title: 'Существующее положение', context: `Москва · Срез данных ${date}`,
    href: '/moscow-property', empty: false, stock,
    rows: [['Показатель', 'Площадь, м²'], ...stock.totals.map(row => [row.label, row.areaM2]), ...groups.map(row => [row.label, row.areaM2])],
    option: () => ({ series: [] }),
  };
}

export const demoMoscowStockSource: DemoSource = {
  id: 'moscow-property', title: 'Существующее положение', href: '/moscow-property',
  load: async signal => {
    const [raw, geometry] = await Promise.all([
      request('/api/v1/moscow-property', signal).then(response => response.json()),
      request('/moscow-property-districts.geojson', signal).then(response => response.json()),
    ]);
    return [moscowStockDemo(raw, geometry)];
  },
};

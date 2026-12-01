export type StockItem = { id: string; label: string; areaM2: number; records: number };
export type StockGroup = StockItem & { sharePercent: number | null; perPersonM2: number | null };
export type StockDistrict = {
  id: string; name: string; okrugs: string[]; totalM2: number; housingM2: number; nonresidentialM2: number;
  dachasM2: number; housingPercent: number | null; nonresidentialPercent: number | null;
  records: number; population: number | null; nonresidentialPerPersonM2: number | null;
  groups: StockGroup[]; focus: (StockItem & { type: string })[];
  categories?: (StockItem & { group: string })[]; types?: { label: string; areaM2: number; records: number }[];
};
export type StockReport = { schemaVersion: number; version: string; sourceDate: string; populationDate: string;
  city: StockDistrict; districts: StockDistrict[]; selected: StockDistrict;
  source?: { file: string; rawSheet: string; summarySheet: string; areaColumn: string };
};
export const stockBins = [
  { limit: 30, label: 'Менее 30%', color: '#78ae86' },
  { limit: 40, label: '30–40%', color: '#b5c989' },
  { limit: 50, label: '40–50%', color: '#e6d993' },
  { limit: 60, label: '50–60%', color: '#eaba79' },
  { limit: 70, label: '60–70%', color: '#df906d' },
  { limit: Infinity, label: '70% и более', color: '#bf5d5a' },
];
export function stockColor(value: number | null): string {
  return value == null || !Number.isFinite(value) ? '#d9dfe3' : stockBins.find(bin => value < bin.limit)!.color;
}
export function stockReport(value: unknown): StockReport {
  const data = value as StockReport;
  if (data?.schemaVersion !== 1 || !data.version || !/^\d{4}-\d{2}-\d{2}$/.test(data.sourceDate)
    || !Array.isArray(data.districts) || !data.districts.length || !data.selected || !data.city
    || new Set(data.districts.map(row => row.id)).size !== data.districts.length) throw new Error('Не удалось прочитать данные недвижимости Москвы.');
  for (const row of [data.city, data.selected, ...data.districts]) {
    if (!row.id || !row.name || ![row.totalM2, row.housingM2, row.nonresidentialM2].every(n => Number.isFinite(n) && n >= 0)
      || Math.abs(row.totalM2 - row.housingM2 - row.nonresidentialM2) > 0.01 || !Array.isArray(row.groups)) throw new Error('Нарушен баланс площадей недвижимости Москвы.');
  }
  if (data.selected.id !== 'city' && !data.districts.some(row => row.id === data.selected.id)) throw new Error('Выбранный район отсутствует в данных.');
  return data;
}

export type BoundaryCollection = { type: 'FeatureCollection'; features: {
  type: 'Feature'; id: string; properties: { id: string; name: string };
  geometry: { type: 'MultiPolygon'; coordinates: number[][][][] };
}[] };
export type StockShape = { id: string; name: string; path: string; bounds: number[] };
export function stockShapes(data: BoundaryCollection, districts: StockDistrict[]): { shapes: StockShape[]; bounds: number[] } {
  const expected = new Set(districts.filter(row => row.id !== 'unassigned').map(row => row.id));
  if (data?.type !== 'FeatureCollection' || !Array.isArray(data.features)
    || data.features.length !== expected.size || new Set(data.features.map(f => f.properties.id)).size !== expected.size
    || data.features.some(feature => !expected.has(feature.properties.id))) throw new Error('Границы карты не совпадают со списком районов.');
  const all: number[][] = [];
  const shapes = data.features.map(feature => {
    const points: number[][] = [];
    if (feature.geometry.type !== 'MultiPolygon') throw new Error('Неизвестный формат границ района.');
    const path = feature.geometry.coordinates.map(polygon => polygon.map(ring => ring.map(([lon, lat], index) => {
      if (!Number.isFinite(lon) || !Number.isFinite(lat) || lat < 54 || lat > 57 || lon < 35 || lon > 40) throw new Error('Некорректные координаты карты.');
      const point = [lon * 1000, -Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)) * 180 / Math.PI * 1000];
      points.push(point); all.push(point);
      return `${index ? 'L' : 'M'}${point[0].toFixed(2)},${point[1].toFixed(2)}`;
    }).join('') + 'Z').join('')).join('');
    return { id: feature.properties.id, name: feature.properties.name, path, bounds: extent(points) };
  });
  return { shapes, bounds: extent(all) };
}
function extent(points: number[][]): number[] {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const [x, y] of points) { minX = Math.min(minX, x); minY = Math.min(minY, y); maxX = Math.max(maxX, x); maxY = Math.max(maxY, y); }
  if (![minX, minY, maxX, maxY].every(Number.isFinite) || minX >= maxX || minY >= maxY) throw new Error('Пустая геометрия района.');
  const pad = Math.max(maxX - minX, maxY - minY) * 0.035;
  return [minX - pad, minY - pad, maxX - minX + pad * 2, maxY - minY + pad * 2];
}
export function stockExportRows(report: StockReport): (string | number | null)[][] {
  return [['Район', 'Общая площадь, м²', 'Жилая площадь с дачами, м²', 'Нежилая площадь, м²', 'Доля нежилой площади, %', 'СОЦ-БЫТ, м²', 'МПТ, м²', 'ЖКХ, м²', 'Население на 01.01.2025', 'Нежилая площадь на жителя, м²', 'Дата среза'],
    ...[report.city, ...report.districts].map(row => [row.name, row.totalM2, row.housingM2, row.nonresidentialM2, row.nonresidentialPercent,
      ...['social', 'mpt', 'utilities'].map(id => row.groups.find(group => group.id === id)?.areaM2 ?? null), row.population, row.nonresidentialPerPersonM2, report.sourceDate])];
}

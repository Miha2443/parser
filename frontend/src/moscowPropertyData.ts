export type StockItem = { id: string; label: string; areaM2: number; records: number };
export type StockGroup = StockItem & { sharePercent: number | null; perPersonM2: number | null };
export type StockDistrict = {
  id: string; name: string; okrugs: string[]; totalM2: number; housingM2: number; nonresidentialM2: number;
  dachasM2: number; housingPercent: number | null; nonresidentialPercent: number | null;
  housingLivingM2: number; housingNonlivingM2: number;
  records: number; population: number | null; nonresidentialPerPersonM2: number | null;
  groups: StockGroup[]; categories?: (StockItem & { group: string })[];
};
export type StockOkrug = StockDistrict & { label: string; districtIds: string[] };
export type StockCategory = StockItem & { group: string };
export type StockReport = { schemaVersion: number; version: string; sourceDate: string; populationDate: string;
  snapshots?: { sourceDate: string; version: string }[];
  city: StockDistrict; districts: StockDistrict[]; selected: StockDistrict;
  okrugs: StockOkrug[]; selection: { districts: string[]; okrugs: string[]; districtIds: string[] };
  source?: { file: string; rawSheet: string; summarySheet: string | null; areaColumn: string };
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
    || !Array.isArray(data.districts) || !data.districts.length || !data.selected || !data.city || !Array.isArray(data.okrugs) || !data.selection
    || new Set(data.districts.map(row => row.id)).size !== data.districts.length) throw new Error('Не удалось прочитать данные недвижимости Москвы.');
  for (const row of [data.city, data.selected, ...data.districts, ...data.okrugs]) {
    if (!row.id || !row.name || ![row.totalM2, row.housingM2, row.nonresidentialM2].every(n => Number.isFinite(n) && n >= 0)
      || Math.abs(row.totalM2 - row.housingM2 - row.nonresidentialM2) > 0.01 || !Array.isArray(row.groups)
      || !Number.isFinite(row.housingLivingM2) || !Number.isFinite(row.housingNonlivingM2)
      || Math.abs(row.housingM2 - row.housingLivingM2 - row.housingNonlivingM2) > 0.01) throw new Error('Нарушен баланс площадей существующего положения.');
  }
  if (data.selected.id !== 'city' && data.selected.id !== 'selection' && !data.districts.some(row => row.id === data.selected.id)) throw new Error('Выбранный район отсутствует в данных.');
  if (data.selection.districtIds.some(id => !data.districts.some(row => row.id === id))) throw new Error('Выбранный район отсутствует в данных.');
  cityNonresidentialCategories(data.city);
  if (data.snapshots !== undefined && (!Array.isArray(data.snapshots) || !data.snapshots.length
    || data.snapshots.some(row => !/^\d{4}-\d{2}-\d{2}$/.test(row.sourceDate) || typeof row.version !== 'string' || !row.version)
    || new Set(data.snapshots.map(row => row.sourceDate)).size !== data.snapshots.length
    || !data.snapshots.some(row => row.sourceDate === data.sourceDate && row.version === data.version))) throw new Error('Не удалось прочитать даты срезов существующего положения.');
  return data;
}

export function cityNonresidentialCategories(city: StockDistrict): (StockCategory & { sharePercent: number })[] {
  if (!Array.isArray(city.categories) || !city.categories.length) throw new Error('Нет состава недвижимости по всей Москве. Обновите сервер данных.');
  const rows = city.categories.filter(row => row.group !== 'housing');
  if (rows.some(row => !Number.isFinite(row.areaM2) || row.areaM2 < 0)
    || Math.abs(rows.reduce((sum, row) => sum + row.areaM2, 0) - city.nonresidentialM2) > .01) throw new Error('Состав нежилых объектов Москвы не совпадает с общей площадью.');
  return rows.map(row => ({ ...row, sharePercent: city.nonresidentialM2 ? row.areaM2 / city.nonresidentialM2 * 100 : 0 }));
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
export function stockShapeSelection(identifier: string, selected: string[], okrugs?: StockOkrug[]): boolean | 'mixed' {
  const members = okrugs?.find(row => row.id === identifier)?.districtIds ?? [identifier];
  const count = members.filter(id => selected.includes(id)).length;
  return count === 0 ? false : count === members.length ? true : 'mixed';
}
function extent(points: number[][]): number[] {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const [x, y] of points) { minX = Math.min(minX, x); minY = Math.min(minY, y); maxX = Math.max(maxX, x); maxY = Math.max(maxY, y); }
  if (![minX, minY, maxX, maxY].every(Number.isFinite) || minX >= maxX || minY >= maxY) throw new Error('Пустая геометрия района.');
  const pad = Math.max(maxX - minX, maxY - minY) * 0.035;
  return [minX - pad, minY - pad, maxX - minX + pad * 2, maxY - minY + pad * 2];
}
export function stockExportUrl(apiQuery: string, kind: 'map' | 'categories', version: string): string {
  const params = new URLSearchParams(apiQuery);
  params.set('kind', kind); params.set('required_version', version);
  return `/api/v1/moscow-property/export?${params}`;
}

export function selectionDistricts(districts: StockDistrict[], chosen: string[], okrugs: string[]): string[] {
  return districts.filter(row => chosen.includes(row.id) || row.okrugs.some(code => okrugs.includes(code))).map(row => row.id);
}
export function toggleStockDistrict(districts: StockDistrict[], chosen: string[], okrugs: string[], id: string) {
  const district = districts.find(row => row.id === id);
  if (!district) return { districts: chosen, okrugs };
  const covering = okrugs.filter(code => district.okrugs.includes(code));
  const next = new Set(chosen);
  if (covering.length) {
    for (const row of districts) if (row.id !== id && row.okrugs.some(code => covering.includes(code))) next.add(row.id);
    next.delete(id);
  } else if (next.has(id)) next.delete(id); else next.add(id);
  return { districts: [...next].sort(), okrugs: okrugs.filter(code => !covering.includes(code)) };
}
export function toggleStockOkrug(districts: StockDistrict[], chosen: string[], okrugs: string[], code: string) {
  const ids = districts.filter(row => row.okrugs.includes(code)).map(row => row.id);
  const selected = selectionDistricts(districts, chosen, okrugs);
  const remove = okrugs.includes(code) || ids.length > 0 && ids.every(id => selected.includes(id));
  return { districts: chosen.filter(id => !ids.includes(id)), okrugs: remove ? okrugs.filter(id => id !== code) : [...okrugs, code].sort() };
}

import { date, number } from './format';

export type WeeklyPeriod = { id: string; label: string; week: number; weekYear: number; start: string; end: string; weekM2: number; cumulativeM2: number; weekRecords: number; cumulativeRecords: number; housingM2?: number; livingM2?: number; nonresidentialM2?: number };
export type WeeklyComposition = { totalM2: number; housingM2: number; livingM2: number; nonresidentialM2: number; renovationM2: number | null; renovationLivingM2: number | null };
export type WeeklyReport = { schemaVersion: number; version: string; year: number; week: string; mode: 'cumulative' | 'week'; metric: string; metricLabel: string; region: string; cutoff: string;
  composition?: { weekly: WeeklyComposition; cumulative: WeeklyComposition } | null;
  weeks: WeeklyPeriod[]; summary: { valueM2: number; weekM2: number | null; previousM2: number | null; records: number };
  weekComparison: { year: number; week: number | null; currentStart: string | null; currentEnd: string | null; previousStart: string | null; previousEnd: string | null; currentM2: number | null; previousM2: number | null; changeM2: number | null; changePct: number | null; status: 'available' | 'undated' | 'missing_year' | 'missing_week' | 'period_mismatch' | 'missing_area' };
  reconciliation: { annualM2: number | null; registryM2: number; datedM2: number; undatedM2: number; undatedRecords: number; undatedAreaRecords: number; differenceM2: number | null; missingValues: number; balanced: boolean; components: { id: string; registryM2: number; annualM2: number | null; differenceM2: number | null }[] }; notes?: string[] };
export type WeeklyCatalog = { version: string; years: number[]; metrics: { id: string; label: string }[] };
export type WeeklyObject = { id: string; date: string | null; permit: string; name: string; address: string; district: string; developer: string; industry: string; valueM2: number };
export function readWeeklyReport(value: unknown): WeeklyReport {
  const data = value as WeeklyReport;
  if (data?.schemaVersion !== 1 || typeof data.version !== 'string' || !Number.isInteger(data.year) || data.year < 2023 || !['cumulative', 'week'].includes(data.mode) || !Array.isArray(data.weeks) || !data.weeks.length || !data.summary || !data.reconciliation || new Set(data.weeks.map(row => row.id)).size !== data.weeks.length) throw new Error('Не удалось прочитать недельный ввод.');
  let running = 0;
  for (const row of data.weeks) {
    running += row.weekM2;
    if (!/^\d{4}-W\d{2}$/.test(row.id) || !/^\d{4}-\d{2}-\d{2}$/.test(row.start) || row.start > row.end || ![row.weekM2, row.cumulativeM2].every(Number.isFinite) || Math.abs(row.cumulativeM2 - running) > .02) throw new Error('Нарушена сверка недельного и накопленного ввода.');
    if (data.metric === 'total' && (![row.housingM2, row.livingM2, row.nonresidentialM2].every(Number.isFinite) || Math.abs(row.housingM2! + row.nonresidentialM2! - row.weekM2) > .02)) throw new Error('Не сходится состав недельного ввода.');
  }
  const rec = data.reconciliation, nullable = (value: number | null) => value === null || Number.isFinite(value);
  if (![data.summary.valueM2, rec.registryM2, rec.datedM2, rec.undatedM2].every(Number.isFinite)
    || ![rec.annualM2, rec.differenceM2, data.summary.weekM2, data.summary.previousM2].every(nullable)
    || !Number.isInteger(data.summary.records) || data.summary.records < 0 || !Array.isArray(rec.components)
    || !Number.isInteger(rec.undatedAreaRecords) || rec.undatedAreaRecords < 0 || rec.undatedAreaRecords > rec.undatedRecords
    || Math.abs(rec.datedM2 + rec.undatedM2 - rec.registryM2) > .02
    || Math.abs(running - rec.datedM2) > .02
    || rec.annualM2 !== null && (rec.differenceM2 === null || Math.abs(rec.annualM2 - rec.registryM2 - rec.differenceM2) > .02)) throw new Error('Нарушен баланс реестра ввода.');
  const chosen = data.weeks.find(row => row.id === data.week);
  const expected = data.week === 'undated' ? rec.undatedM2 : chosen?.[data.mode === 'week' ? 'weekM2' : 'cumulativeM2'];
  if (expected === undefined || Math.abs(expected - data.summary.valueM2) > .02) throw new Error('Выбранная неделя не соответствует показанному вводу.');
  const c = data.weekComparison, isDate = (value: string | null) => value === null || typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value);
  if (!c || c.year !== data.year - 1 || !['available', 'undated', 'missing_year', 'missing_week', 'period_mismatch', 'missing_area'].includes(c.status)
    || ![c.currentM2, c.previousM2, c.changeM2, c.changePct].every(nullable)
    || ![c.currentStart, c.currentEnd, c.previousStart, c.previousEnd].every(isDate)
    || c.week !== (chosen?.week ?? null) || c.currentStart !== (chosen?.start ?? null) || c.currentEnd !== (chosen?.end ?? null)
    || c.currentM2 !== data.summary.weekM2) throw new Error('Не удалось прочитать сравнение с прошлым годом.');
  if (c.status === 'available' ? c.previousM2 === null || c.currentM2 === null || c.changeM2 === null || c.previousStart === null || c.previousEnd === null
    || c.previousStart > c.previousEnd || Math.abs(c.currentM2 - c.previousM2 - c.changeM2) > .02
    || (c.previousM2 > 0 ? c.changePct === null || Math.abs((c.currentM2 / c.previousM2 - 1) * 100 - c.changePct) > .0001 : c.changePct !== null)
    : c.previousM2 !== null || c.changeM2 !== null || c.changePct !== null) throw new Error('Нарушена сверка прироста к прошлому году.');
  if (data.composition) for (const part of [data.composition.weekly, data.composition.cumulative]) {
    if (!part || ![part.totalM2, part.housingM2, part.livingM2, part.nonresidentialM2].every(Number.isFinite)
      || ![part.renovationM2, part.renovationLivingM2].every(nullable)
      || Math.abs(part.totalM2 - part.housingM2 - part.nonresidentialM2) > .02) throw new Error('Не сходится структура ввода.');
  }
  return data;
}
export function weeklyParams(report: WeeklyReport): URLSearchParams {
  return new URLSearchParams({ year: String(report.year), week: report.week, mode: report.mode, metric: report.metric, required_version: report.version });
}
export function weeklyRows(report: WeeklyReport): (string | number)[][] {
  return [['Неделя', 'Начало', 'Конец', 'За неделю, м²'], ...report.weeks.map(row => [row.id, row.start, row.end, row.weekM2])];
}
export function weeklyRange(period: Pick<WeeklyPeriod, 'start' | 'end'>): string {
  return `${date(period.start).slice(0, 5)}–${date(period.end).slice(0, 5)}`;
}
export function weeklyMonthGuide(weeks: WeeklyPeriod[]) {
  const names = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
  const groups: { month: string; from: number; to: number }[] = [];
  weeks.forEach((week, index) => {
    const month = week.end.slice(0, 7), previous = groups.at(-1);
    if (previous?.month === month) previous.to = index;
    else groups.push({ month, from: index, to: index });
  });
  const labels = weeks.map(() => '');
  groups.forEach(group => { labels[Math.floor((group.from + group.to) / 2)] = names[Number(group.month.slice(5, 7)) - 1]; });
  return { labels, boundaries: [...groups.map(group => group.from), weeks.length] };
}
export function weeklyTypography(width: number, count: number, labels: string[], measure = (label: string, size: number) => label.length * size * .62) {
  const slot = Math.max(1, (width - 100) / Math.max(1, count)), density = Math.min(1, Math.sqrt(14 / Math.max(1, count)));
  const desired = 18 * density, widest = Math.max(1, ...labels.map(label => measure(label, desired)));
  const size = Math.min(desired, desired * (slot - Math.min(8, slot * .12)) / widest);
  return { total: Math.max(5, size), part: Math.max(5, size * .87), date: Math.min(12, Math.max(6, slot / 3.8)), slot };
}
export function weeklyChartOption(report: WeeklyReport, width = 1100, hidden: string[] = [], measure?: (label: string, size: number) => number) {
  const months = weeklyMonthGuide(report.weeks), format = (value: number) => new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(value);
  const housingName = report.metric === 'housing' ? 'Жилая площадь' : 'Жильё с МОП';
  const housing = report.weeks.map(row => (report.metric === 'housing' ? row.weekM2 : report.metric === 'nonresidential' ? 0 : row.housingM2 ?? 0) / 1000);
  const nonres = report.weeks.map(row => (report.metric === 'nonresidential' ? row.weekM2 : report.metric === 'housing' ? 0 : row.nonresidentialM2 ?? 0) / 1000);
  const active = [{ name: housingName, color: '#e94a2f', data: housing, enabled: report.metric !== 'nonresidential' }, { name: 'Нежильё', color: '#494a55', data: nonres, enabled: report.metric !== 'housing' }].filter(series => series.enabled);
  const shown = active.filter(series => !hidden.includes(series.name));
  const totals = report.weeks.map((_, i) => shown.reduce((sum, series) => sum + series.data[i], 0));
  const type = weeklyTypography(width, report.weeks.length, [...totals, ...housing, ...nonres].map(format), measure);
  const rows = shown.length === 2 ? shown : [], dateOffset = rows.length * 22, weekOffset = dateOffset + 32, monthOffset = weekOffset + 23;
  const axis = (offset: number, formatter: (_: string, index: number) => string, color: string, fontSize: number) => ({ type: 'category', position: 'bottom', offset, data: report.weeks.map(row => row.id), axisPointer: { show: false }, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { interval: 0, hideOverlap: false, margin: 10, color, fontSize, formatter } });
  return { animation: false, grid: { left: 76, right: 24, top: 40, bottom: monthOffset + 43 },
    tooltip: { trigger: 'axis', confine: true, formatter: (items: { dataIndex: number }[] | { dataIndex: number }) => {
      const i = (Array.isArray(items) ? items[0] : items)?.dataIndex, row = report.weeks[i];
      if (!row) return '';
      return `<strong>${row.week}-я неделя · ${weeklyRange(row)}</strong><br/>${report.year} год<br/>За неделю: ${format(totals[i])} тыс. м²${shown.map(series => `<br/>${series.name}: ${format(series.data[i])} тыс. м²`).join('')}<br/>Записей за неделю: ${number(row.weekRecords)}`;
    } },
    xAxis: [{ ...axis(0, () => '', '#777780', 10), axisLabel: { show: false } },
      ...rows.map((series, i) => axis(i * 22, (_, index) => format(series.data[index]), series.color, type.part)),
      axis(dateOffset, (_, i) => type.slot < 72 ? weeklyRange(report.weeks[i]).replace('–', '–\n') : weeklyRange(report.weeks[i]), '#72727a', type.date),
      axis(weekOffset, (_, i) => report.weeks[i].label, '#a6a6af', 10),
      { ...axis(monthOffset, (_, i) => months.labels[i], '#a6a6af', 11), axisLine: { show: true, lineStyle: { color: '#dcdce1' } }, axisTick: { show: true, alignWithLabel: false, length: 6, interval: (index: number) => months.boundaries.includes(index) }, axisLabel: { interval: 0, hideOverlap: true, margin: 11, color: '#a6a6af', formatter: (_: string, i: number) => months.labels[i] } }],
    yAxis: { type: 'value', name: 'тыс. м²', min: (range: { min: number }) => Math.min(0, range.min), max: (range: { max: number }) => Math.max(1, range.max * 1.16), axisLabel: { color: '#777780', formatter: format }, splitLine: { lineStyle: { color: '#e6e6e8' } } },
    series: active.map(series => ({ name: series.name, type: 'bar', stack: 'area', barMaxWidth: 58, barCategoryGap: '38%', itemStyle: { color: series.color }, emphasis: { focus: 'series' },
      data: series.data,
      ...(series.name === shown.at(-1)?.name ? { markPoint: { silent: true, symbolSize: 0, label: { show: true, position: 'top', distance: 9, color: '#19191e', fontSize: type.total, fontWeight: 700, fontFamily: 'Arial', formatter: (point: { value: number }) => format(point.value) }, data: totals.map((value, i) => ({ coord: [i, value], value })) } } : {}) })) };
}

export function weeklyDisplayDefaults(report: WeeklyReport) {
  const monthTo = Number(report.cutoff.slice(5, 7));
  return { monthFrom: monthTo >= 9 ? 9 : 1, monthTo };
}

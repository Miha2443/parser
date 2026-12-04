import { date, number } from './format';

export type WeeklyPeriod = { id: string; label: string; week: number; weekYear: number; start: string; end: string; weekM2: number; cumulativeM2: number; weekRecords: number; cumulativeRecords: number };
export type WeeklyReport = { schemaVersion: number; version: string; year: number; week: string; mode: 'cumulative' | 'week'; metric: string; metricLabel: string; region: string; cutoff: string;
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
  return data;
}
export function weeklyParams(report: WeeklyReport): URLSearchParams {
  return new URLSearchParams({ year: String(report.year), week: report.week, mode: report.mode, metric: report.metric, required_version: report.version });
}
export function weeklyRows(report: WeeklyReport): (string | number)[][] {
  return [['Неделя', 'Начало', 'Конец', 'За неделю, м²', 'Накопленно, м²'], ...report.weeks.map(row => [row.id, row.start, row.end, row.weekM2, row.cumulativeM2])];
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
export function weeklyChartOption(report: WeeklyReport) {
  const cumulative = report.mode === 'cumulative', months = weeklyMonthGuide(report.weeks);
  return { grid: { left: 65, right: 50, top: 28, bottom: 82 },
    tooltip: { trigger: 'axis', confine: true, formatter: (items: { dataIndex: number }[] | { dataIndex: number }) => {
      const period = report.weeks[(Array.isArray(items) ? items[0] : items)?.dataIndex];
      if (!period) return '';
      return `<strong>${period.week}-я неделя · ${weeklyRange(period)}</strong><br/>${report.year} год<br/>Накопленный ввод: ${number(period.cumulativeM2 / 1e6, 3)} млн м²<br/>За неделю: ${number(period.weekM2 / 1e6, 3)} млн м²<br/>Записей за неделю: ${number(period.weekRecords)}`;
    } },
    xAxis: [{ type: 'category', name: 'Неделя', data: report.weeks.map(row => row.label), axisLabel: { interval: 'auto' }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#cdd5dc' } } },
      { type: 'category', position: 'bottom', offset: 25, data: report.weeks.map(row => row.id),
        axisPointer: { show: false }, axisLine: { lineStyle: { color: '#cdd5dc' } },
        axisTick: { show: true, alignWithLabel: false, length: 7, interval: (index: number) => months.boundaries.includes(index) },
        axisLabel: { interval: 0, hideOverlap: true, margin: 11, color: '#737b87', formatter: (_: string, index: number) => months.labels[index] } }],
    yAxis: { type: 'value', name: 'млн м²', axisLabel: { formatter: (value: number) => number(value, 2) }, splitLine: { lineStyle: { color: '#edf0f3' } } },
    series: [{ name: cumulative ? 'Накопленный ввод' : 'Ввод за неделю', type: cumulative ? 'line' : 'bar',
      symbolSize: 5, showSymbol: true, lineStyle: { width: 3, color: '#557f9b' }, itemStyle: { color: '#557f9b', borderRadius: [3, 3, 0, 0] },
      areaStyle: cumulative ? { color: '#557f9b', opacity: .08 } : undefined,
      data: report.weeks.map(row => ({ value: row[cumulative ? 'cumulativeM2' : 'weekM2'] / 1e6, itemStyle: { color: row.id === report.week ? '#a63e48' : '#557f9b' }, symbolSize: row.id === report.week ? 10 : 4 })) }] };
}

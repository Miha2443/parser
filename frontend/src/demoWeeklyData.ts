import { request } from './data';
import { readWeeklyReport, weeklyChartOption, weeklyDisplayDefaults, weeklyRows } from './weeklyCommissioningData';
import type { DemoSource } from './demoData';

export const demoWeeklySource: DemoSource = {
  id: 'weekly', title: 'Ввод по неделям', href: '/commissioning/weekly',
  load: async signal => {
    const catalog = await (await request('/api/v1/commissioning/weekly/catalog', signal)).json();
    const report = readWeeklyReport(await (await request('/api/v1/commissioning/weekly?metric=total&mode=week', signal)).json());
    if (catalog.version !== report.version) throw new Error('Данные недельного ввода изменились. Повторите загрузку.');
    const defaults = weeklyDisplayDefaults(report), display = { ...report, weeks: report.weeks.filter(row => Number(row.end.slice(5, 7)) >= defaults.monthFrom && Number(row.end.slice(5, 7)) <= defaults.monthTo) };
    return [{ id: 'weekly/overview', title: 'Ввод недвижимости по неделям', context: `Москва · Срез ${report.cutoff}`, href: '/commissioning/weekly',
      empty: !display.weeks.length, weekly: report, rows: weeklyRows(display), option: (_theme, width) => weeklyChartOption(display, width) }];
  },
};

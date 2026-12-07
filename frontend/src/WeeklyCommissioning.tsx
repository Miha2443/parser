import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, ArrowDownToLine, ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { request } from './data';
import { AnalystOnly, useAccess } from './auth';
import { Chart } from './Chart';
import { date, number } from './format';
import { readWeeklyReport, weeklyChartOption, weeklyDisplayDefaults, weeklyParams, weeklyRange, weeklyRows } from './weeklyCommissioningData';
import type { WeeklyCatalog, WeeklyReport, WeeklyObject } from './weeklyCommissioningData';
import type { Theme } from './types';
import './weekly-commissioning.css';

const million = (value: number | null) => value === null ? '—' : number(Math.abs(value) < .01 ? 0 : value / 1e6, 3);
const undatedLabel = (report: WeeklyReport) => report.reconciliation.undatedAreaRecords === 0 ? 'Нулевые записи без даты недели' : 'Без подтверждённой недели';
function WeeklyYearComparison({ report }: { report: WeeklyReport }) {
  if (report.week === 'undated') return null;
  const c = report.weekComparison;
  const unavailable = c.status === 'missing_year' ? `В реестре нет данных за ${c.year} год.` : c.status === 'missing_area' ? 'Площади сравниваемого периода заполнены не полностью.' : 'Нет сопоставимого недельного интервала.';
  return <div className="weekly-yoy"><span>К {c.week}-й неделе {c.year} года</span>{c.status === 'available' ? <>
    <strong>{c.changePct === null ? c.previousM2 === 0 ? 'База сравнения — 0 м²' : 'Процент не рассчитывается' : `${c.changePct > 0 ? '+' : ''}${number(c.changePct, 1)}%`}</strong>
    <span>{c.changeM2 !== null && c.changeM2 > 0 ? '+' : ''}{million(c.changeM2)} млн м²</span>
    <small>{date(c.previousStart)}–{date(c.previousEnd)}: {million(c.previousM2)} млн м²</small>
  </> : <small>{unavailable}</small>}</div>;
}

function WeeklyObjects({ report }: { report: WeeklyReport }) {
  const { canAnalyze } = useAccess(), [offset, setOffset] = useState(0), [rows, setRows] = useState<WeeklyObject[]>([]), [total, setTotal] = useState(0), [loading, setLoading] = useState(true), [error, setError] = useState('');
  const [exporting, setExporting] = useState(false), active = useRef<AbortController>();
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError(''); setRows([]);
    const params = weeklyParams(report); params.set('offset', String(offset)); params.set('limit', '50');
    request(`/api/v1/commissioning/weekly/objects?${params}`, controller.signal).then(response => response.json()).then(data => {
      if (!Array.isArray(data.objects) || data.version !== report.version || !Number.isInteger(data.total)) throw new Error('Не удалось прочитать перечень объектов.');
      if (!controller.signal.aborted) { setRows(data.objects); setTotal(data.total); setLoading(false); }
    }).catch(reason => { if (!controller.signal.aborted) { setError(String(reason)); setLoading(false); } });
    return () => controller.abort();
  }, [report, offset]);
  useEffect(() => () => active.current?.abort(), []);
  async function download() {
    if (!canAnalyze) return;
    active.current?.abort(); const controller = new AbortController(); active.current = controller; setExporting(true); setError('');
    try {
      const response = await request(`/api/v1/commissioning/weekly/export?${weeklyParams(report)}`, controller.signal), blob = await response.blob();
      if (controller.signal.aborted) return;
      const url = URL.createObjectURL(blob), link = document.createElement('a'); link.href = url; link.download = `weekly-${report.year}-${report.week}.xlsx`; link.click(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (reason) { if (!controller.signal.aborted) setError(String(reason)); }
    finally { if (!controller.signal.aborted) setExporting(false); }
  }
  return <section className="section weekly-object-section"><div className="section-heading"><div><h2>Перечень объектов</h2><p>{report.week === 'undated' ? undatedLabel(report) : report.mode === 'week' ? 'Записи выбранной недели' : 'Записи с начала года по выбранную неделю'} · площади без округления в выгрузке</p></div><button disabled={exporting || loading} onClick={() => { void download(); }}><ArrowDownToLine size={16} />{exporting ? 'Подготовка…' : 'Excel · все записи'}</button></div>
    {error && <p className="weekly-warning" role="alert"><AlertCircle size={16} />{error}</p>}
    {loading ? <p role="status">Загрузка объектов…</p> : <><div className="weekly-object-count">{number(total)} записей · показаны {total ? offset + 1 : 0}–{Math.min(offset + 50, total)}</div><div className="table-wrap"><table><thead><tr><th>Дата ввода</th><th>Объект / адрес</th><th>Район</th><th>Группа компаний</th><th>Площадь, м²</th></tr></thead><tbody>{rows.map(row => <tr key={row.id}><td>{row.date ? date(row.date) : 'Не указана'}<small>{row.permit}</small></td><td><strong>{row.name || row.industry || 'Объект'}</strong><small>{row.address || 'Адрес не указан'}</small></td><td>{row.district || '—'}</td><td>{row.developer || '—'}</td><td className="numeric">{number(row.valueM2, 2)}</td></tr>)}</tbody></table>{!rows.length && <p className="weekly-empty">В выбранном периоде записей нет.</p>}</div>
      <div className="weekly-pagination"><button aria-label="Предыдущие объекты" disabled={!offset} onClick={() => setOffset(value => Math.max(0, value - 50))}><ChevronLeft size={17} />Назад</button><button aria-label="Следующие объекты" disabled={offset + 50 >= total} onClick={() => setOffset(value => value + 50)}>Далее<ChevronRight size={17} /></button></div></>}
  </section>;
}

function WeeklyTrend({ report, theme, monthFrom = 1, monthTo = 12 }: { report: WeeklyReport; theme: Theme; monthFrom?: number; monthTo?: number }) {
  const root = useRef<HTMLDivElement>(null), [width, setWidth] = useState(1100), [hidden, setHidden] = useState<string[]>([]);
  useEffect(() => { if (!root.current) return; const observer = new ResizeObserver(entries => setWidth(entries[0].contentRect.width)); observer.observe(root.current); return () => observer.disconnect(); }, []);
  const weeks = report.weeks.filter(row => Number(row.end.slice(5, 7)) >= monthFrom && Number(row.end.slice(5, 7)) <= monthTo);
  const plotWidth = width < 900 ? Math.max(width, weeks.length * 64 + 110) : width;
  const display = { ...report, weeks };
  const measure = useMemo(() => {
    if (typeof document === 'undefined') return undefined;
    const context = document.createElement('canvas').getContext('2d');
    return context ? (label: string, size: number) => { context.font = `700 ${size}px Arial`; return context.measureText(label).width; } : undefined;
  }, []);
  return <section className="section weekly-chart"><div className="section-heading"><div><h2>Динамика ввода недвижимости</h2><p>{report.year} год · по данным на {date(report.cutoff)} · за неделю, тыс. м²</p></div></div><div ref={root} className="weekly-chart-scroll">{weeks.length ? <div style={{ minWidth: plotWidth }}><Chart option={weeklyChartOption(display, plotWidth, hidden, measure)} theme={theme} label="Динамика ввода по неделям" rows={weeklyRows(display)} filename={`weekly-${report.year}-${report.metric}`} height={480} hiddenSeries={hidden} onLegendChange={setHidden} /></div> : <p className="weekly-empty">В выбранных месяцах недельных данных нет.</p>}</div></section>;
}

export function WeeklyOverview({ report, theme, monthFrom, monthTo, presentation = false }: { report: WeeklyReport; theme: Theme; showUndated?: () => void; monthFrom?: number; monthTo?: number; presentation?: boolean }) {
  const selected = report.weeks.find(row => row.id === report.week), defaults = weeklyDisplayDefaults(report);
  const precise = (value: number | null | undefined) => value == null ? '—' : new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value / 1e6);
  const card = (kind: 'weekly' | 'cumulative') => {
    const part = report.composition?.[kind], weekly = kind === 'weekly';
    const total = part?.totalM2 ?? (weekly ? report.summary.weekM2 : selected?.cumulativeM2);
    return <article className="weekly-summary-card"><header><h2>{weekly ? 'Всего за неделю' : 'С начала года'}</h2><span>{selected ? weekly ? `${weeklyRange(selected)} · ${selected.week}-я неделя` : `01.01–${date(selected.end)}` : 'Без даты недели'}</span></header>
      <div className="weekly-summary-amount"><strong>{precise(total)}</strong><small>млн м²</small></div>
      <table><thead><tr><th>Структура · млн м²</th><th>Общая площадь</th><th>Жилая площадь</th></tr></thead><tbody>
        <tr className="weekly-housing-row"><th>Жильё</th><td>{precise(part?.housingM2)}</td><td>{precise(part?.livingM2)}</td></tr>
        <tr className="weekly-renovation-row"><th>из них по реновации</th><td>{precise(part?.renovationM2)}</td><td>{precise(part?.renovationLivingM2)}</td></tr>
        <tr><th>Нежильё</th><td>{precise(part?.nonresidentialM2)}</td><td>—</td></tr>
      </tbody></table>{weekly && !presentation && <WeeklyYearComparison report={report} />}</article>;
  };
  return <div className={presentation ? 'weekly-demo' : undefined}><div className="weekly-summary">{card('weekly')}{card('cumulative')}</div><WeeklyTrend report={report} theme={theme} monthFrom={monthFrom ?? defaults.monthFrom} monthTo={monthTo ?? defaults.monthTo} /></div>;
}

export default function WeeklyCommissioning({ query, change, theme }: { query: string; change: (values: Record<string, string | null>) => void; theme: Theme }) {
  const params = new URLSearchParams(query), api = new URLSearchParams();
  api.set('mode', 'week');
  for (const field of ['year', 'week', 'metric']) { const value = params.get(field); if (value) api.set(field, field === 'metric' && value === 'mop' ? 'total' : value); }
  const apiQuery = api.toString(), [report, setReport] = useState<WeeklyReport>(), [catalog, setCatalog] = useState<WeeklyCatalog>(), [error, setError] = useState(''), [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController(); setReport(undefined); setError('');
    Promise.all([request('/api/v1/commissioning/weekly/catalog', controller.signal).then(response => response.json()), request(`/api/v1/commissioning/weekly?${apiQuery}`, controller.signal).then(response => response.json()).then(readWeeklyReport)])
      .then(([options, data]) => { if (!Array.isArray(options.years) || !Array.isArray(options.metrics) || data.version !== options.version) throw new Error('Данные изменились во время загрузки. Повторите запрос.'); if (!controller.signal.aborted) { setCatalog(options); setReport(data); } })
      .catch(reason => { if (!controller.signal.aborted) setError(String(reason)); });
    return () => controller.abort();
  }, [apiQuery, attempt]);
  const monthNames = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
  const monthFrom = Math.max(1, Math.min(12, Number(params.get('monthFrom')) || (report ? weeklyDisplayDefaults(report).monthFrom : 9)));
  const monthTo = Math.max(monthFrom, Math.min(12, Number(params.get('monthTo')) || (report ? weeklyDisplayDefaults(report).monthTo : 12)));
  function changeRange(from: number, to: number) {
    const visible = report?.weeks.filter(row => Number(row.end.slice(5, 7)) >= from && Number(row.end.slice(5, 7)) <= to) ?? [];
    change({ monthFrom: String(from), monthTo: String(to), ...(!visible.some(row => row.id === report?.week) && visible.length ? { week: visible.at(-1)!.id } : {}) });
  }
  return <main className="weekly-page"><div className="page-heading"><div><div className="eyebrow">ВВОД НЕДВИЖИМОСТИ · МОСКВА</div><h1>Ввод по неделям</h1><p className="muted">Динамика с 2023 года · недельный ввод и перечень объектов</p></div><button className="icon-button" aria-label="Обновить недельный ввод" onClick={() => retry(value => value + 1)}><RefreshCw size={18} /></button></div>
    <section className="weekly-filters" aria-label="Параметры недельного ввода"><label>Год<select value={params.get('year') || String(report?.year || catalog?.years[0] || '')} disabled={!catalog} onChange={event => change({ year: event.target.value, week: null, monthFrom: null, monthTo: null })}>{catalog?.years.map(year => <option key={year} value={year}>{year}</option>)}</select></label>
      <label>Площадь<select value={api.get('metric') || report?.metric || 'total'} disabled={!catalog} onChange={event => change({ metric: event.target.value })}>{catalog?.metrics.map(metric => <option key={metric.id} value={metric.id}>{metric.label}</option>)}</select></label>
      <label className="weekly-week-picker">Неделя<select value={report?.week || ''} disabled={!report} onChange={event => { const selectedMonth = Number(report?.weeks.find(row => row.id === event.target.value)?.end.slice(5, 7)); change({ week: event.target.value, ...(selectedMonth ? { monthFrom: String(Math.min(monthFrom, selectedMonth)), monthTo: String(Math.max(monthTo, selectedMonth)) } : {}) }); }}>{report?.weeks.map(row => <option key={row.id} value={row.id}>{row.week}-я неделя{row.weekYear !== report.year ? ` ${row.weekYear}` : ''} · {weeklyRange(row)}</option>)}{report && report.reconciliation.undatedRecords > 0 && <option value="undated">{undatedLabel(report)}</option>}</select></label>
      <label>Месяц с<select value={monthFrom} onChange={event => changeRange(Number(event.target.value), Math.max(monthTo, Number(event.target.value)))}>{monthNames.map((name, i) => <option value={i + 1} key={name}>{name}</option>)}</select></label>
      <label>по<select value={monthTo} onChange={event => changeRange(Math.min(monthFrom, Number(event.target.value)), Number(event.target.value))}>{monthNames.map((name, i) => <option value={i + 1} key={name}>{name}</option>)}</select></label><button onClick={() => changeRange(1, 12)}>Весь год</button>
    </section>
    {!report ? <div className="load-state" role={error ? 'alert' : 'status'}>{error ? <AlertCircle /> : <RefreshCw className="loading-icon" />}<p>{error || 'Загрузка недельного ввода…'}</p>{error && <><button onClick={() => retry(value => value + 1)}>Повторить</button><button onClick={() => change({ year: null, week: null, mode: null, metric: null })}>Сбросить параметры</button></>}</div> : <><WeeklyOverview report={report} theme={theme} monthFrom={monthFrom} monthTo={monthTo} /><AnalystOnly><WeeklyObjects key={JSON.stringify([report.version, report.year, report.week, report.mode, report.metric])} report={report} /></AnalystOnly></>}
  </main>;
}

import { useEffect, useRef, useState } from 'react';
import { AlertCircle, ArrowDownToLine, ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { request } from './data';
import { AnalystOnly, useAccess } from './auth';
import { Chart } from './Chart';
import { date, number } from './format';
import { readWeeklyReport, weeklyChartOption, weeklyParams, weeklyRange, weeklyRows } from './weeklyCommissioningData';
import type { WeeklyCatalog, WeeklyReport, WeeklyObject } from './weeklyCommissioningData';
import type { Theme } from './types';
import './weekly-commissioning.css';

const million = (value: number | null) => value === null ? '—' : number(Math.abs(value) < .01 ? 0 : value / 1e6, 3);
const componentNames: Record<string, string> = { housing: 'Жилая площадь', mop: 'МОП', embedded: 'Нежилые помещения в жилье', standalone: 'Отдельно стоящее нежильё' };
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

export function WeeklyOverview({ report, theme, showUndated }: { report: WeeklyReport; theme: Theme; showUndated: () => void }) {
  const selected = report.weeks.find(row => row.id === report.week), rec = report.reconciliation;
  return <><div className="weekly-kpis">
    <article><span>{report.week === 'undated' ? undatedLabel(report) : report.mode === 'cumulative' ? 'Накопленный ввод' : 'Ввод за неделю'}</span><div><strong>{million(report.summary.valueM2)}</strong><small>млн м²</small></div><p>{selected ? `${date(report.mode === 'cumulative' ? `${report.year}-01-01` : selected.start)} — ${date(selected.end)}` : `Отчётный ${report.year} год`}</p></article>
    <article><span>Прирост за выбранную неделю{selected ? ` · ${weeklyRange(selected)}` : ''}</span><div><strong>{report.summary.weekM2 === null ? '—' : `${report.summary.weekM2 >= 0 ? '+' : ''}${million(report.summary.weekM2)}`}</strong><small>млн м²</small></div><p>На конец предыдущей недели: {million(report.summary.previousM2)} млн м²</p><WeeklyYearComparison report={report} /></article>
    <article><span>Записей в выбранном периоде</span><div><strong>{number(report.summary.records)}</strong></div><p>{report.metricLabel} · Москва</p></article>
  </div>
  <section className="section weekly-chart"><div className="section-heading"><div><h2>{report.mode === 'cumulative' ? 'Накопленный ввод с начала года' : 'Ввод за каждую неделю'}</h2><p>{report.year} год · по данным на {date(report.cutoff)} · {report.metricLabel.toLocaleLowerCase('ru')}</p></div></div><Chart option={weeklyChartOption(report)} theme={theme} label="Динамика ввода по неделям" rows={weeklyRows(report)} filename={`weekly-${report.year}-${report.metric}`} height={345} /></section>
  <section className="section weekly-reconciliation"><div className="section-heading"><div><h2>Сверка с годовым вводом</h2><p>{report.year} год · выбранный показатель · <a href="/commissioning/annual">Открыть годовой ввод</a></p></div><span className={rec.balanced ? 'weekly-badge balanced' : 'weekly-badge'}>{rec.annualM2 === null ? 'Нет годового контроля' : rec.balanced ? 'Суммы сходятся' : 'Есть расхождение источников'}</span></div>
    <div className="weekly-controls"><div><span>На странице годового ввода</span><strong>{million(rec.annualM2)}<small>млн м²</small></strong></div><div><span>В реестре за год</span><strong>{million(rec.registryM2)}<small>млн м²</small></strong></div><div><span>Распределено по неделям</span><strong>{million(rec.datedM2)}<small>млн м²</small></strong></div><div><span>Разница годового источника и реестра</span><strong>{million(rec.differenceM2)}<small>млн м²</small></strong></div></div>
    {rec.undatedAreaRecords > 0 && <div className="weekly-undated"><div><strong>{number(rec.undatedAreaRecords)} записей с ненулевой площадью без подтверждённой недели</strong><p>{million(rec.undatedM2)} млн м² учтены в годовом реестре отдельно от недельной динамики.</p></div><button onClick={showUndated}>Показать этот объём</button></div>}
    {!rec.balanced && <p className="weekly-explanation">Годовой показатель использует тот же расчёт, что страница «Годовой ввод». Исторические итоги могут отличаться от текущего реестра. Разница показана отдельно и не отнесена к конкретной неделе или объекту.</p>}
    <AnalystOnly><details className="weekly-method"><summary>Состав сверки и правила расчёта</summary><div className="table-wrap"><table><thead><tr><th>Площадь</th><th>Годовой ввод, м²</th><th>Реестр, м²</th><th>Разница, м²</th></tr></thead><tbody>{rec.components.map(row => <tr key={row.id}><td>{componentNames[row.id]}</td><td>{number(row.annualM2, 2)}</td><td>{number(row.registryM2, 2)}</td><td>{number(row.differenceM2, 2)}</td></tr>)}</tbody></table></div>{report.notes?.map(note => <p key={note}>{note}</p>)}{rec.missingValues > 0 && <p>В {number(rec.missingValues)} записях есть неподтверждённые измерения площади.</p>}</details></AnalystOnly>
  </section></>;
}

export default function WeeklyCommissioning({ query, change, theme }: { query: string; change: (values: Record<string, string | null>) => void; theme: Theme }) {
  const params = new URLSearchParams(query), api = new URLSearchParams();
  for (const field of ['year', 'week', 'mode', 'metric']) { const value = params.get(field); if (value) api.set(field, field === 'metric' && value === 'mop' ? 'total' : value); }
  const apiQuery = api.toString(), [report, setReport] = useState<WeeklyReport>(), [catalog, setCatalog] = useState<WeeklyCatalog>(), [error, setError] = useState(''), [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController(); setReport(undefined); setError('');
    Promise.all([request('/api/v1/commissioning/weekly/catalog', controller.signal).then(response => response.json()), request(`/api/v1/commissioning/weekly?${apiQuery}`, controller.signal).then(response => response.json()).then(readWeeklyReport)])
      .then(([options, data]) => { if (!Array.isArray(options.years) || !Array.isArray(options.metrics) || data.version !== options.version) throw new Error('Данные изменились во время загрузки. Повторите запрос.'); if (!controller.signal.aborted) { setCatalog(options); setReport(data); } })
      .catch(reason => { if (!controller.signal.aborted) setError(String(reason)); });
    return () => controller.abort();
  }, [apiQuery, attempt]);
  return <main className="weekly-page"><div className="page-heading"><div><div className="eyebrow">ВВОД НЕДВИЖИМОСТИ · МОСКВА</div><h1>Ввод по неделям</h1><p className="muted">Динамика с 2023 года · накопленный объём, недельный прирост и перечень объектов</p></div><button className="icon-button" aria-label="Обновить недельный ввод" onClick={() => retry(value => value + 1)}><RefreshCw size={18} /></button></div>
    <section className="weekly-filters" aria-label="Параметры недельного ввода"><label>Год<select value={params.get('year') || String(report?.year || catalog?.years[0] || '')} disabled={!catalog} onChange={event => change({ year: event.target.value, week: null })}>{catalog?.years.map(year => <option key={year} value={year}>{year}</option>)}</select></label>
      <label>Площадь<select value={api.get('metric') || report?.metric || 'total'} disabled={!catalog} onChange={event => change({ metric: event.target.value })}>{catalog?.metrics.map(metric => <option key={metric.id} value={metric.id}>{metric.label}</option>)}</select></label>
      <label className="weekly-week-picker">Неделя<select value={report?.week || ''} disabled={!report} onChange={event => change({ week: event.target.value })}>{report?.weeks.map(row => <option key={row.id} value={row.id}>{row.week}-я неделя{row.weekYear !== report.year ? ` ${row.weekYear}` : ''} · {weeklyRange(row)}</option>)}{report && report.reconciliation.undatedRecords > 0 && <option value="undated">{undatedLabel(report)}</option>}</select></label>
      <div className="weekly-modes" role="group" aria-label="Режим ввода">{(['cumulative', 'week'] as const).map(mode => <button key={mode} aria-pressed={(params.get('mode') || 'cumulative') === mode} onClick={() => change({ mode })}>{mode === 'cumulative' ? 'Накопленный' : 'За неделю'}</button>)}</div>
    </section>
    {!report ? <div className="load-state" role={error ? 'alert' : 'status'}>{error ? <AlertCircle /> : <RefreshCw className="loading-icon" />}<p>{error || 'Загрузка недельного ввода…'}</p>{error && <><button onClick={() => retry(value => value + 1)}>Повторить</button><button onClick={() => change({ year: null, week: null, mode: null, metric: null })}>Сбросить параметры</button></>}</div> : <><WeeklyOverview report={report} theme={theme} showUndated={() => change({ week: 'undated' })} /><AnalystOnly><WeeklyObjects key={JSON.stringify([report.version, report.year, report.week, report.mode, report.metric])} report={report} /></AnalystOnly></>}
  </main>;
}

import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { ExcelExportButton } from './ExcelExport';
import { AlertCircle, ArrowDownToLine, Building2, CalendarDays, ChevronRight, Database, Menu, RefreshCw, Star } from 'lucide-react';
import Sidebar from './Sidebar';
import AuditPage from './AuditPage';
import { request as auditRequest } from './data';
import { Chart, annualOption, donutOption } from './Chart';
import Objects from './Objects';
import { area, categories, date, exportCsv, money, number, percent, sumAreas } from './format';
import ProfileExport from './ProfileExport';
import { dataMode, useDashboardData } from './useDashboardData';
import type { Areas, Sales, Source, Theme } from './types';
import Apartments from './Apartments';
import DomRfPage from './DomRfPage';
import Operational from './Operational';
import Linear from './Linear';
import Annual from './Annual';
import PermitsPage from './PermitsPage';
import ConstructionTree from './ConstructionTree';
import { Home, Updates, Tdm } from './ServicePages';
import Economics from './Economics';
import Mortgage from './Mortgage';
import PreferentialMortgage from './PreferentialMortgage';
import DeveloperSelect from './DeveloperSelect';
import DemoPage from './DemoPage';
import ProfileStructure from './ProfileStructure';
import { AnalystOnly, AuthAccount, AuthGate, AuthProvider, analystRoute, useAccess } from './auth';

const MapPage = lazy(() => import('./MapPage'));
const ConstantPrices = lazy(() => import('./ConstantPrices'));
const MoscowProperty = lazy(() => import('./MoscowProperty'));
const WeeklyCommissioning = lazy(() => import('./WeeklyCommissioning'));

function SourceLine({ sources, ids, note }: { sources: Source[]; ids: string[]; note?: string }) {
  const selected = sources.filter(s => ids.includes(s.id));
  return <AnalystOnly><div className="source-line">{selected.map(s => <span key={s.id}>{s.label} · {date(s.date)}</span>)}{note && <span>{note}</span>}</div></AnalystOnly>;
}
function Empty({ text = 'Нет данных для выбранного застройщика и региона.' }: { text?: string }) { return <div className="empty-state"><Database size={20} /><span>{text}</span></div>; }
function SalesBlock({ label, data }: { label: string; data: Sales | null }) {
  return <div className="sales-region"><h3>{label}</h3><p className="muted">{data?.period ?? 'Период не указан'}</p>{data ? <><div className="progress-metrics">{[{ label: 'Распроданность', value: data.sold, color: '#2c9869' }, { label: 'Стройготовность', value: data.readiness, color: '#329d9c' }].map(m => <div key={m.label}><div className="progress-label"><span>{m.label}</span><strong>{percent(m.value)}</strong></div><div className="progress-track"><div style={{ width: `${Math.max(0, Math.min(100, m.value ?? 0))}%`, background: m.color }} /></div></div>)}</div><div className="ratio-row"><span>Отношение Р/С</span><strong>{percent(data.ratio)}</strong></div></> : <Empty />}</div>;
}
function Metric({ label, value, unit, foot, danger = false }: { label: string; value: string; unit?: string; foot?: string; danger?: boolean }) {
  return <div className={`metric ${danger ? 'danger' : ''}`}><span className="metric-label">{label}</span><div className="metric-number">{value}<span>{unit}</span></div>{foot && <span className="metric-foot">{foot}</span>}</div>;
}
const areaRows = (a: Areas, construction = false) => [['Категория', 'Площадь, м²'], ...categories.filter(c => a[c.key] != null).map(c => [construction && c.key === 'nonresidentialSeparate' ? 'Нежилое' : c.label, a[c.key] ?? null])] as (string | number | null)[][];

export default function App() {
  return <AuthProvider><AuthGate><Dashboard /></AuthGate></AuthProvider>;
}

function Dashboard() {
  const { canAnalyze, user, enabled: authEnabled, csrfToken, auditEnabled = true } = useAccess();
  const theme: Theme = 'light';
  const [compact, setCompact] = useState(() => localStorage.getItem('dashboard.compact') === 'true');
  const [menu, setMenu] = useState(false);
  const [query, setQuery] = useState(window.location.search);
  const [requestedPath, setPath] = useState(window.location.pathname);
  const path = !canAnalyze && analystRoute(requestedPath) || requestedPath === '/service/audit' && !user?.canAudit ? '/home' : requestedPath;
  const auditedPage = useRef('');
  useEffect(() => {
    if (!authEnabled || !auditEnabled || !user || !csrfToken || auditedPage.current === path) return;
    auditedPage.current = path;
    // No query values or credentials are sent to the navigation journal.
    void auditRequest('/api/v1/audit/navigation', new AbortController().signal, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken }, body: JSON.stringify({ path }) }).catch(() => {});
  }, [path, user, authEnabled, csrfToken, auditEnabled]);
  const routeQueries = useRef<Record<string, string>>({ [window.location.pathname]: window.location.search });
  const apartmentQuery = useRef(window.location.pathname.startsWith('/apartments') ? window.location.search : '');
  useEffect(() => { document.documentElement.dataset.theme = 'light'; try { localStorage.setItem('dashboard.theme', 'light'); } catch { /* Storage is optional. */ } }, []);
  useEffect(() => { const listener = () => { setQuery(window.location.search); setPath(window.location.pathname); }; window.addEventListener('popstate', listener); return () => window.removeEventListener('popstate', listener); }, []);
  useEffect(() => { if (path !== requestedPath) { window.history.replaceState(null, '', '/home'); setPath('/home'); setQuery(''); } }, [path, requestedPath]);
  function change(values: Record<string, string | null>, replace = false) {
    const next = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries(values)) value == null ? next.delete(key) : next.set(key, value);
    window.history[replace ? 'replaceState' : 'pushState'](null, '', `${window.location.pathname}?${next}${window.location.hash}`);
    setQuery(window.location.search);
  }
  function navigate(href: string) {
    const currentPath = window.location.pathname, currentQuery = window.location.search;
    routeQueries.current[currentPath] = currentQuery;
    if (currentPath === '/apartments' || currentPath === '/apartments/developer') apartmentQuery.current = currentQuery;
    const target = new URL(href, window.location.origin);
    if (!canAnalyze && analystRoute(target.pathname)) { target.pathname = '/home'; target.search = ''; target.hash = ''; }
    if (!target.search && !target.hash) {
      const restored = new URLSearchParams(routeQueries.current[target.pathname] ?? '');
      if (target.pathname === '/apartments' || target.pathname === '/apartments/developer') {
        const common = new URLSearchParams(apartmentQuery.current);
        for (const key of ['region', 'developer']) { const value = common.get(key); if (value !== null) restored.set(key, value); }
      }
      target.search = restored.toString();
    }
    window.history.pushState(null, '', `${target.pathname}${target.search}${target.hash}`); setPath(window.location.pathname); setQuery(window.location.search); setMenu(false); window.scrollTo(0, 0);
  }
  const detail = path === '/apartments/developer';
  const apartments = detail || path === '/apartments';
  const operational = path === '/commissioning/operational';
  const linear = path === '/commissioning/linear';
  const map = path === '/map';
  const annual = path === '/commissioning/annual';
  const weekly = path === '/commissioning/weekly';
  const permits = path === '/construction/permits';
  const domrf = path === '/construction/domrf' || path === '/construction' || path === '/sales';
  const constructionTree = path === '/construction/tree';
  const moscowProperty = path === '/moscow-property';
  const mortgage = path === '/economics/mortgage';
  const preferentialMortgage = path === '/economics/preferential-mortgage';
  const constantPrices = path === '/service/constant-prices';
  const audit = path === '/service/audit';
  const home = path === '/home', updates = path === '/updates', tdm = path === '/tdm', demo = path === '/demo';
  const economics = path === '/economics/salary' ? 'salary' : path === '/economics/ipc' ? 'ipc' : path === '/economics/accounts' ? 'accounts' : null;
  const title = audit ? 'Журнал аудита' : moscowProperty ? 'Существующее положение' : constantPrices ? 'Калькулятор сопоставимых цен' : demo ? 'Демонстрация' : preferentialMortgage ? 'Льготное ипотечное кредитование' : mortgage ? 'Ипотечное кредитование' : economics ? { salary: 'Заработная плата', ipc: 'ИПЦ', accounts: 'ВРП и ВВП' }[economics] : home ? 'Главная' : updates ? 'Журнал обновлений' : tdm ? 'Отправка в TDM' : weekly ? 'Ввод по неделям' : annual ? 'Годовой ввод' : constructionTree ? 'Дерево текущего строительства' : permits ? 'Разрешения на строительство' : domrf ? 'Данные ДОМ.РФ' : map ? 'Карта объектов' : operational ? 'Оперативный ввод' : linear ? 'Ввод линейных объектов'  : apartments ? detail ? 'Квартирография по девелоперу' : 'Квартирография' : 'Профиль застройщика';
  useEffect(() => { document.title = `${title} | Аналитика Москвы`; }, [title]);
  return <div className={`app-shell ${compact ? 'compact-shell' : ''}`}>
    <Sidebar open={menu} onClose={() => setMenu(false)} compact={compact} onCompact={() => { setCompact(!compact); localStorage.setItem('dashboard.compact', String(!compact)); }} path={domrf ? '/construction/domrf' : path} onNavigate={navigate} />
    <div className="workspace">
      <header className="topbar"><div className="breadcrumbs"><button className="icon-button menu-button" onClick={() => setMenu(true)} title="Открыть навигацию" aria-label="Открыть навигацию"><Menu size={20} /></button><span>{audit || constantPrices || demo || updates || tdm ? 'Сервис' : mortgage || preferentialMortgage ? 'Отраслевые показатели' : 'Рынок недвижимости'}</span><ChevronRight size={13} /><strong>{title}</strong></div><div className="topbar-actions"><div className="institutional-brand"><img src="/brand-gk.svg" alt="" /><span>Градостроительный<br />комплекс Москвы</span><img src="/brand-dgp.svg" alt="" /><span>Департамент градостроительной<br />политики города Москвы</span></div><AuthAccount /></div></header>
      {audit ? <AuditPage /> : moscowProperty ? <Suspense fallback={<main><div className="load-state" role="status"><RefreshCw className="loading-icon" /><p>Загрузка существующего положения…</p></div></main>}><MoscowProperty query={query} change={change} /></Suspense> : constantPrices ? <Suspense fallback={<main><div className="load-state" role="status"><RefreshCw className="loading-icon" size={26} /><p>Загрузка калькулятора…</p></div></main>}><ConstantPrices /></Suspense> : demo ? <DemoPage theme={theme} /> : preferentialMortgage ? <PreferentialMortgage theme={theme} query={query} change={change} /> : mortgage ? <Mortgage theme={theme} query={query} change={change} /> : economics ? <Economics key={economics} family={economics} theme={theme} query={query} change={change} /> : home ? <Home navigate={navigate} /> : updates ? <Updates query={query} change={change} /> : tdm ? <Tdm /> : weekly ? <Suspense fallback={<main><p role="status">Загрузка ввода по неделям…</p></main>}><WeeklyCommissioning query={query} change={change} theme={theme} /></Suspense> : annual ? <Annual theme={theme} query={query} change={change} /> : constructionTree ? <ConstructionTree /> : permits ? <PermitsPage theme={theme} query={query} change={change} /> : domrf ? <DomRfPage key={path} legacySales={path === '/sales'} theme={theme} query={query} change={change} /> : map ? <Suspense fallback={<main><div className="load-state" role="status" aria-live="polite"><RefreshCw className="loading-icon" size={26} /><p>Загрузка карты…</p></div></main>}><MapPage theme={theme} query={query} change={change} /></Suspense> : operational ? <Operational theme={theme} query={query} change={change} /> : linear ? <Linear theme={theme} query={query} change={change} /> : apartments ? <Apartments key={path} detail={detail} theme={theme} query={query} change={change} navigate={navigate} /> : <ProfilePage theme={theme} query={query} change={change} />}
    </div>
  </div>;
}

function ProfilePage({ theme, query, change }: { theme: Theme; query: string; change: (values: Record<string, string | null>, replace?: boolean) => void }) {
  const { canAnalyze } = useAccess();
  const params = useMemo(() => new URLSearchParams(query), [query]);
  const { catalog, developer, region, snapshot, profile, error, retry } = useDashboardData(params);
  const years = profile?.annual.map(r => r.year).sort((a, b) => a - b) ?? [];
  const fromParam = Number(params.get('from'));
  const toParam = Number(params.get('to'));
  const from = years.includes(fromParam) ? fromParam : years[0];
  const to = years.includes(toParam) && toParam >= from ? toParam : years.at(-1);
  const annual = profile?.annual.filter(r => r.year >= from && r.year <= (to ?? from)).sort((a, b) => a.year - b.year) ?? [];
  const periodAreas: Areas = {};
  for (const c of categories) {
    const present = annual.map(r => r[c.key]).filter((v): v is number => v != null);
    if (present.length) periodAreas[c.key] = present.reduce((sum, value) => sum + value, 0);
  }
  useEffect(() => {
    if (!developer || !region) return;
    const next = new URLSearchParams(query); next.set('developer', developer.id); next.set('region', region);
    if (profile) {
      if (from != null && to != null) { next.set('from', String(from)); next.set('to', String(to)); } else { next.delete('from'); next.delete('to'); }
    }
    if (next.toString() !== new URLSearchParams(query).toString()) change(Object.fromEntries([...new Set([...new URLSearchParams(query).keys(), ...next.keys()])].map(key => [key, next.get(key)])), true);
  }, [developer, region, profile, from, to, query]);
  const sources = snapshot?.sources ?? [];
  const metadata = snapshot ?? catalog?.metadata;
  const last = profile ? [...profile.annual].sort((a, b) => b.year - a.year)[0] : undefined;
  const score = profile?.ratings.find(r => r.score != null)?.score;
  const partialPeriod = annual.some(row => row.complete === false);
  return <main id="profile">
        <div className="page-heading"><div><div className="eyebrow">АНАЛИТИКА НЕДВИЖИМОСТИ</div><h1>Профиль застройщика</h1></div><div className="snapshot-label"><AnalystOnly><Database size={14} />{dataMode === 'snapshot' ? 'Зафиксированный срез' : 'Данные API'}</AnalystOnly><span>{metadata ? date(canAnalyze ? metadata.generatedAt : metadata.sources.find(source => source.id === 'monitoring')?.date) : 'Загрузка данных'}</span></div></div>
        {catalog && developer && region && <div className="filters"><div className="developer-filter"><span>Группа компаний</span><DeveloperSelect developers={catalog.developers} value={developer.id} onChange={value => change({ developer: value, region: null, from: null, to: null })} /></div><label><span>Регион квартирографии</span><select aria-label="Регион" value={region} onChange={e => change({ region: e.target.value })}>{developer.regions.map(r => <option key={r} value={r}>{r === 'msk' ? 'Москва' : 'Российская Федерация'}</option>)}</select></label><AnalystOnly>{profile && <a className="source-anchor" href="#sources" title="Исходные файлы и даты"><Database size={15} />Источники<ChevronRight size={14} /></a>}</AnalystOnly></div>}
        {error ? <div className="load-state" role="alert"><AlertCircle size={26} /><h2>{dataMode === 'snapshot' ? 'Нет доступного снимка' : 'Данные API недоступны'}</h2><p>{error}</p><button onClick={retry}><RefreshCw size={15} />Повторить</button></div> : !snapshot || !developer || !region || !profile ? <div className="load-state" role="status" aria-live="polite"><RefreshCw className="loading-icon" size={26} /><p>{catalog ? 'Загрузка профиля застройщика…' : 'Загрузка каталога застройщиков…'}</p></div> : <>
          <div className="developer-heading"><div className="developer-name"><Building2 size={21} /><h2>{developer.name}</h2><span className="region-label">Мониторинг Москвы</span></div><AnalystOnly><div className="profile-actions"><ProfileExport developer={developer.id} region={region} version={snapshot.version} frozen={dataMode === 'snapshot'} /></div></AnalystOnly></div>
          <div className="kpi-band"><Metric label="В строительстве" value={area(profile.construction ? sumAreas(profile.construction) : null)} unit="тыс. м²" foot={canAnalyze ? 'Мониторинг 2.0 · действующие РС' : 'Действующие РС'} /><Metric label={`Введено · ${from ?? '—'}–${to ?? '—'}`} value={`${partialPeriod ? '≥ ' : ''}${area(sumAreas(periodAreas))}`} unit="тыс. м²" foot={partialPeriod ? 'Известная сумма · состав площади неполный' : 'Все типы площади · выбранные годы'} /><Metric label={`Ввод · ${last?.year ?? '—'}`} value={`${last?.complete === false ? '≥ ' : ''}${area(last ? sumAreas(last) : null)}`} unit="тыс. м²" foot={last?.complete === false ? 'Известная сумма · состав площади неполный' : 'Последний год в реестре'} /><Metric label="Оценка ЕРЗ" value={number(score, 1)} foot="По доступной таблице рейтинга" /></div>
          <nav className="section-nav" aria-label="Разделы профиля"><a href="#dynamics">Ввод недвижимости</a><a href="#structure">Структура площади</a><a href="#construction">Строительство</a><a href="#apartments">Квартирография</a><a href="#delays">Сроки ввода</a><a href="#escrow">Эскроу</a></nav>
          <section id="dynamics" className="section annual-section"><div className="annual-main"><div className="section-heading"><div><h2>Динамика ввода</h2><p>Москва · все типы площади</p></div>{years.length > 0 && <div className="year-range"><CalendarDays size={15} /><select aria-label="Начальный год" value={from} onChange={e => change({ from: e.target.value, to: Number(e.target.value) > (to ?? 0) ? e.target.value : String(to) })}>{years.map(y => <option key={y}>{y}</option>)}</select><span>—</span><select aria-label="Конечный год" value={to} onChange={e => change({ to: e.target.value })}>{years.filter(y => y >= from).map(y => <option key={y}>{y}</option>)}</select></div>}</div>{annual.length ? <Chart option={annualOption(annual, theme)} theme={theme} label="Годовой ввод по типам площади" rows={[["Год", ...categories.map(c => `${c.label}, м²`)], ...annual.map(r => [r.year, ...categories.map(c => r[c.key] ?? null)])]} filename={`${developer.id}-msk-annual-${from}-${to}`} height={320} /> : <Empty />}<SourceLine sources={sources} ids={['monitoring']} /></div><aside className="rating-section"><div className="section-heading"><h2>Рейтинги ЕРЗ</h2><Star size={16} /></div><p className="muted">Место в рейтинге</p>{profile.ratings.some(row => row.place !== null) ? <div className="rating-list">{profile.ratings.map((r, i) => <div className="rating-row" key={i}><div><span>{r.label}</span><small>{r.region}</small>{r.note && <small className="warning-text">{r.note}</small>}</div><strong>{number(r.place)}</strong></div>)}</div> : <Empty text="Данные ЕРЗ для выбранного застройщика отсутствуют." />}<SourceLine sources={sources} ids={['erz_top']} /></aside></section>
          <section id="structure" className="section"><div className="section-heading"><div><h2>Структура площади</h2><p>Москва · мониторинг ввода</p></div></div><div className="donut-grid">{profile.structures.length ? profile.structures.map((s, i) => <div className="donut-item" key={i}><h3>{s.title}</h3><ProfileStructure structure={s} theme={theme} filename={`${developer.id}-structure-${i}`} /><SourceLine sources={sources} ids={[s.sourceId]} note={s.note} /></div>) : <Empty />}</div></section>
          {!!profile.geography?.length && <section className="section"><div className="section-heading"><div><h2>География ввода жилой площади</h2><p>Москва и другие регионы РФ · сопоставимые годы</p></div></div><div className="donut-grid">{profile.geography.map((g, i) => <div className="donut-item" key={i}><h3>{g.title}</h3>{g.moscow != null && g.others != null && g.moscow + g.others > 0 ? <Chart option={donutOption({ housing: g.moscow, nonresidentialEmbedded: g.others }, theme, { housing: 'Москва', nonresidentialEmbedded: 'Другие регионы РФ' })} theme={theme} label={g.title} rows={[["Регион", "Жилая площадь, м²"], ['Москва', g.moscow], ['Другие регионы РФ', g.others]]} filename={`${developer.id}-geography-${i}`} height={200} /> : <Empty text="Нет сопоставимых данных за одинаковые годы." />}<SourceLine sources={sources} ids={['monitoring', 'erz_cards']} note={g.note} /></div>)}</div></section>}
          <section id="construction" className="section two-columns"><div><div className="section-heading"><div><h2>В строительстве</h2><p>Москва · структура площади</p></div></div>{profile.construction && (sumAreas(profile.construction) ?? 0) > 0 ? <div className="construction-structure"><Chart option={donutOption(profile.construction, theme, { nonresidentialSeparate: 'Нежилое' })} theme={theme} label="Структура текущего строительства" rows={areaRows(profile.construction, true)} filename={`${developer.id}-construction`} height={210} /><div className="area-list">{categories.filter(c => profile.construction?.[c.key] != null).map(c => <div key={c.key}><i style={{ background: c.color }} /><span>{c.key === 'nonresidentialSeparate' ? 'Нежилое' : c.label}</span><strong>{area(profile.construction?.[c.key])}</strong></div>)}<small>тыс. м²</small></div></div> : <Empty />}<SourceLine sources={sources} ids={['monitoring']} /></div><div className="sales-section"><div className="section-heading"><h2>Распроданность и готовность</h2></div><div className="sales-regions">{profile.salesByRegion.map(s => <SalesBlock key={s.label} label={s.label} data={s.data} />)}</div><SourceLine sources={sources} ids={['sales']} /></div></section>
          <section id="apartments" className="section">
            <div className="section-heading"><div><h2>Квартирография</h2><p>{profile.label} · квартиры в строительстве</p></div><AnalystOnly>{profile.apartments.length > 0 && <div className="chart-actions" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}><button className="icon-button" title="Скачать квартирографию CSV" aria-label="Скачать квартирографию CSV" onClick={() => exportCsv([['Тип квартиры', 'Количество', 'Площадь, м²', 'Доля, %'], ...profile.apartments.map(a => [a.label, a.count, a.area, a.share])], `${developer.id}-${profile.id}-apartments.csv`)}><ArrowDownToLine size={17} /></button><ExcelExportButton rows={[['Тип квартиры', 'Количество', 'Площадь, м²', 'Доля, %'], ...profile.apartments.map(a => [a.label, a.count, a.area, a.share])]} filename={`${developer.id}-${profile.id}-apartments.csv`} label="Скачать квартирографию Excel" /></div>}</AnalystOnly></div>
            <div className="apartment-summary">
              <Metric label="Всего квартир" value={number(profile.apartmentSummary.count)} unit="шт." />
              <Metric label="Общая площадь" value={area(profile.apartmentSummary.area)} unit="тыс. м²" />
              <Metric label="Средняя площадь" value={number(profile.apartmentSummary.average, 1)} unit="м²" />
              <Metric label="Доля в площади рынка" value={percent(profile.apartmentSummary.marketShare)} foot={profile.label} />
            </div>
            {profile.apartments.length ? <div className="table-wrap"><table className="apartment-table"><thead><tr><th>Тип квартиры</th><th>Количество, шт.</th><th>Площадь, м²</th><th>Доля квартир</th></tr></thead><tbody>{profile.apartments.map((a, i) => <tr key={i}><td>{a.label}</td><td>{number(a.count)}</td><td>{number(a.area, 1)}</td><td><div className="share-cell"><div className="share-track"><i style={{ width: `${Math.max(0, Math.min(100, a.share ?? 0))}%` }} /></div><span>{percent(a.share)}</span></div></td></tr>)}</tbody></table></div> : <Empty />}
            <SourceLine sources={sources} ids={['apartments']} note={profile.apartmentNote} />
          </section>
          <section id="delays" className="section"><div className="section-heading"><div><h2>Переносы сроков ввода</h2><p>Москва и другие регионы РФ (РФ минус Москва)</p></div><AnalystOnly><div className="chart-actions" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}><button className="icon-button" title="Скачать переносы сроков CSV" aria-label="Скачать переносы сроков CSV" onClick={() => exportCsv([['Показатель', 'Перенос, м²', 'База, м²', 'Примечание'], ...profile.delayMetrics.map(m => [m.label, m.value, m.base ?? null, m.note ?? ''])], `${developer.id}-delays.csv`)}><ArrowDownToLine size={17} /></button><ExcelExportButton rows={[['Показатель', 'Перенос, м²', 'База, м²', 'Примечание'], ...profile.delayMetrics.map(m => [m.label, m.value, m.base ?? null, m.note ?? ''])]} filename={`${developer.id}-delays.csv`} label="Скачать переносы сроков Excel" /></div></AnalystOnly></div>{profile.delayMetrics.some(row => row.value !== null) ? <div className="delay-band">{profile.delayMetrics.map((m, i) => <Metric key={i} label={m.label} value={m.displayValue || '—'} danger foot={`${m.displayPercent || '—'} · ${m.displayBase || ''}${m.note ? `. ${m.note}` : ''}`} />)}</div> : <Empty />}<SourceLine sources={sources} ids={['erz_top', 'erz_cards', 'monitoring']} note="Разные базы площади: Москва — Мониторинг 2.0; другие регионы — разность ЕРЗ РФ и Москвы." /></section>
          <section id="escrow" className="section"><div className="section-heading"><div><h2>Кредитные лимиты и эскроу</h2><p>Москва · финансовые показатели</p></div></div>{profile.escrow ? <div className="escrow-band"><Metric label="Объём займов" value={money(profile.escrow.credit)} unit="млрд ₽" /><Metric label="Остаток задолженности" value={money(profile.escrow.debt)} unit="млрд ₽" /><Metric label="Доля остатка" value={percent(profile.escrow.debtShare)} /><Metric label="Выручка от продаж" value={money(profile.escrow.revenue)} unit="млрд ₽" /><Metric label="Покрытие выручкой" value={percent(profile.escrow.coverage)} /></div> : <Empty text="В московском реестре эскроу нет данных выбранной группы компаний." />}<SourceLine sources={sources} ids={['escrow']} note={profile.escrow?.note} /></section>
          <AnalystOnly><Objects tables={profile.objects} developerId={developer.id} />
          <section id="sources" className="section sources-section"><details><summary><Database size={17} /><span>Исходные файлы и даты</span><span className="source-count">{sources.length} источников</span></summary><p className="muted">Дата формирования: {date(snapshot.generatedAt)}.{snapshot.version && ` Версия: ${snapshot.version}.`} Даты ниже относятся к исходным документам, а не к сегодняшнему дню.</p><div className="source-list">{sources.map(s => <div key={s.id}><strong>{s.label}</strong><span>{date(s.date)}</span><div>{s.files.map((f, i) => <code key={i}>{f}</code>)}{s.note && <p>{s.note}</p>}</div></div>)}{!!profile.sourceContributions.length && <div><strong>Выбор источников профиля</strong><span>quality.source</span><div>{profile.sourceContributions.map(path => <code key={path}>{path}</code>)}<p>Пути, указанные в метаданных качества профиля. Не исчерпывающий журнал чтений.</p></div></div>}</div>{[...snapshot.notes, ...profile.notes].map((n, i) => <p className="method-note" key={i}><AlertCircle size={14} />{n}</p>)}</details></section></AnalystOnly>
          <footer className="page-footer"><span>Аналитика Москвы</span><span>Профиль застройщика · {dataMode === 'snapshot' ? 'зафиксированный срез' : 'API'}</span></footer>
        </>}
      </main>;
}

import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, Building2, House, MapPin, Maximize, Minus, Plus, RefreshCw, RotateCcw } from 'lucide-react';
import { request } from './data';
import { date, number } from './format';
import MoscowStockExport from './MoscowStockExport';
import MoscowCityComposition from './MoscowCityComposition';
import { AnalystOnly } from './auth';
import { selectionDistricts, stockBins, stockColor, stockReport, stockShapeSelection, stockShapes, toggleStockDistrict, toggleStockOkrug } from './moscowPropertyData';
import type { BoundaryCollection, StockDistrict, StockOkrug, StockReport } from './moscowPropertyData';
import './moscow-property.css';

type Change = (values: Record<string, string | null>, replace?: boolean) => void;
type MapMode = 'districts' | 'okrugs';
const million = (value: number) => number(value / 1e6, 2);
const housingMillion = (value: number) => number(value / 1e6, 1);
const thousand = (value: number) => number(value / 1000, 2);
const pct = (value: number | null) => value == null ? '—' : `${number(value, 1)}%`;
const groupColors: Record<string, string> = { social: '#547c9b', mpt: '#78988c', utilities: '#b09470' };
function combinedBounds(bounds: number[][]): number[] {
  const x = Math.min(...bounds.map(b => b[0])), y = Math.min(...bounds.map(b => b[1]));
  return [x, y, Math.max(...bounds.map(b => b[0] + b[2])) - x, Math.max(...bounds.map(b => b[1] + b[3])) - y];
}
function TerritoryPicker({ title, options, chosen, toggle }: { title: string; options: { id: string; label: string }[]; chosen: string[]; toggle: (id: string) => void }) {
  const [search, setSearch] = useState('');
  return <details className="stock-territory-picker"><summary>{title}<span>{chosen.length ? `Выбрано: ${chosen.length}` : 'Все территории'}</span></summary>
    <div className="stock-territory-options"><input className="stock-search" type="search" aria-label={`Поиск: ${title}`} placeholder="Поиск" value={search} onChange={event => setSearch(event.target.value)} />
      {options.filter(row => row.label.toLocaleLowerCase('ru').includes(search.toLocaleLowerCase('ru'))).map(row => <label key={row.id}><input type="checkbox" checked={chosen.includes(row.id)} onChange={() => toggle(row.id)} /><span>{row.label}</span></label>)}
      {!options.some(row => row.label.toLocaleLowerCase('ru').includes(search.toLocaleLowerCase('ru'))) && <p className="muted">Ничего не найдено</p>}
    </div></details>;
}
const categoryGroup = (group: string, selected: StockDistrict) => group === 'housing' ? 'Жилые объекты' : group === 'other' ? 'Нежилые объекты' : selected.groups.find(item => item.id === group)?.label ?? '';

function Ratio({ row }: { row: StockDistrict }) {
  return <div className="stock-ratio"><div className="stock-ratio-values"><span>Жилые объекты <strong>{pct(row.housingPercent)}</strong></span><span>Нежилые объекты <strong>{pct(row.nonresidentialPercent)}</strong></span></div>
    <div className="stock-ratio-bar" role="img" aria-label={`Жилые объекты ${pct(row.housingPercent)}, нежилые объекты ${pct(row.nonresidentialPercent)}`}><i style={{ width: `${row.housingPercent ?? 0}%` }} /><i style={{ width: `${row.nonresidentialPercent ?? 0}%` }} /></div></div>;
}

function DistrictMap({ districts, selected, select, okrugs, mode }: { districts: StockDistrict[]; selected: string[]; select: (id: string) => void; okrugs: StockOkrug[]; mode: MapMode }) {
  const [geometry, setGeometry] = useState<{ mode: MapMode; data: BoundaryCollection }>(), [error, setError] = useState(''), [attempt, retry] = useState(0);
  const [view, setView] = useState<number[]>(), [hover, setHover] = useState<string>();
  const svg = useRef<SVGSVGElement>(null), drag = useRef<{ x: number; y: number; view: number[]; moved: boolean }>(), dragged = useRef(false);
  useEffect(() => { const controller = new AbortController(); setError('');
    fetch(`/moscow-property-${mode}.geojson`, { signal: controller.signal }).then(response => { if (!response.ok) throw new Error('Не удалось загрузить границы районов.'); return response.json(); })
      .then(data => { if (!controller.signal.aborted) setGeometry({ mode, data }); }).catch(reason => { if (!controller.signal.aborted) setError(String(reason)); });
    return () => controller.abort(); }, [attempt, mode]);
  const units: StockDistrict[] = mode === 'okrugs' ? okrugs : districts;
  const parsed = useMemo(() => { if (!geometry || geometry.mode !== mode) return null; try { return { ...stockShapes(geometry.data, mode === 'okrugs' ? okrugs : districts), error: '' }; } catch (reason) { return { shapes: [], bounds: [], error: String(reason) }; } }, [geometry, districts, okrugs, mode]);
  const shapes = parsed?.shapes.filter(row => stockShapeSelection(row.id, selected, mode === 'okrugs' ? okrugs : undefined)) ?? [];
  const selectedBox = shapes.length ? combinedBounds(shapes.map(row => row.bounds)) : undefined;
  const box = view ?? parsed?.bounds;
  const highlighted = units.find(row => row.id === hover);
  function zoom(factor: number) { if (box) setView([box[0] + box[2] * (1-factor) / 2, box[1] + box[3] * (1-factor) / 2, box[2] * factor, box[3] * factor]); }
  return <div className="stock-map-wrap"><div className="stock-map-caption" aria-live="polite">{highlighted ? <><strong>{highlighted.name}</strong><span>Нежильё {pct(highlighted.nonresidentialPercent)} · {thousand(highlighted.nonresidentialM2)} тыс. м²</span></> : <><strong>Доля нежилой площади</strong><span>Нажимайте на территории, чтобы добавить или убрать их из выбора</span></>}</div>
    {error || parsed?.error ? <div className="load-state" role="alert"><AlertCircle /><p>{error || parsed?.error}</p><button onClick={() => retry(n => n + 1)}>Повторить загрузку карты</button><p>Выбор территорий доступен в списках округов и районов.</p></div> : !parsed || !box ? <div className="load-state"><RefreshCw className="loading-icon" /><p>Загрузка карты районов…</p></div> : <>
      <div className="stock-map-controls"><button className="icon-button" aria-label="Приблизить карту" title="Приблизить" disabled={box[2] < parsed.bounds[2] / 30} onClick={() => zoom(0.65)}><Plus size={17} /></button><button className="icon-button" aria-label="Отдалить карту" title="Отдалить" disabled={box[2] > parsed.bounds[2] * 2} onClick={() => zoom(1.5)}><Minus size={17} /></button><button className="icon-button" aria-label="Показать всю Москву" title="Вся Москва" onClick={() => setView(undefined)}><Maximize size={17} /></button><button className="icon-button" aria-label="Приблизить выбранные территории" title="Выбранные территории" disabled={!selectedBox} onClick={() => selectedBox && setView(selectedBox)}><MapPin size={17} /></button></div>
      <svg ref={svg} className="stock-district-map" viewBox={box.join(' ')} aria-label={`Карта ${mode === 'okrugs' ? 'округов' : 'районов'} Москвы по доле нежилой площади`} onPointerDown={event => {
        if (event.button !== 0 || !svg.current) return;
        dragged.current = false; drag.current = { x: event.clientX, y: event.clientY, view: [...box], moved: false };
      }} onPointerMove={event => {
        const start = drag.current, matrix = svg.current?.getScreenCTM();
        if (!start || !matrix) return;
        const dx = event.clientX - start.x, dy = event.clientY - start.y;
        if (Math.hypot(dx, dy) > 5 || start.moved) { start.moved = true; dragged.current = true; svg.current?.setPointerCapture(event.pointerId); setView([start.view[0] - dx / matrix.a, start.view[1] - dy / matrix.d, start.view[2], start.view[3]]); }
      }} onPointerUp={event => { drag.current = undefined; if (svg.current?.hasPointerCapture(event.pointerId)) svg.current.releasePointerCapture(event.pointerId); }} onPointerCancel={() => { drag.current = undefined; }}>
        <g className="stock-map-shapes">{parsed.shapes.map(feature => { const row = units.find(unit => unit.id === feature.id)!; const selection = stockShapeSelection(feature.id, selected, mode === 'okrugs' ? okrugs : undefined); return <path key={feature.id} d={feature.path} fill={stockColor(row.nonresidentialPercent)} fillRule="evenodd" vectorEffect="non-scaling-stroke" className={`stock-map-territory ${selection === 'mixed' ? 'partly-selected' : selection ? 'selected' : 'unselected'}`} tabIndex={0} role="button" aria-pressed={selection} aria-label={`${row.name}, доля нежилой площади ${pct(row.nonresidentialPercent)}`} onMouseEnter={() => setHover(feature.id)} onMouseLeave={() => setHover(undefined)} onFocus={() => setHover(feature.id)} onBlur={() => setHover(undefined)} onClick={() => { if (!dragged.current) select(feature.id); }} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(feature.id); } }}><title>{`${row.name}: жильё ${pct(row.housingPercent)}, нежильё ${pct(row.nonresidentialPercent)}`}</title></path>; })}</g>
        <g className="stock-map-selection-outlines" aria-hidden="true">{shapes.map(feature => {
          const mixed = stockShapeSelection(feature.id, selected, mode === 'okrugs' ? okrugs : undefined) === 'mixed';
          return <g key={feature.id} className={mixed ? 'partly-selected' : 'selected'}><path className="stock-selection-line" d={feature.path} vectorEffect="non-scaling-stroke" /></g>;
        })}</g>
      </svg>
      <div className="stock-map-attribution">Границы: <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">© OpenStreetMap contributors</a> · <a href="https://opendatacommons.org/licenses/odbl/1-0/" target="_blank" rel="noopener noreferrer">ODbL</a></div>
    </>}
    <div className="stock-map-legend">{stockBins.map(bin => <span key={bin.label}><i style={{ background: bin.color }} />{bin.label}</span>)}{shapes.length > 0 && <span className="stock-map-selection-key"><i />Выбрано</span>}{shapes.some(shape => stockShapeSelection(shape.id, selected, mode === 'okrugs' ? okrugs : undefined) === 'mixed') && <span className="stock-map-selection-key is-partial"><i />Часть округа</span>}</div></div>;
}

export default function MoscowProperty({ query, change }: { query: string; change: Change }) {
  const params = new URLSearchParams(query), chosen = (params.get('district') ?? '').split(',').filter(id => id && id !== 'city');
  const chosenOkrugs = (params.get('okrug') ?? '').split(',').filter(Boolean);
  const mode: MapMode = params.get('map') === 'okrugs' ? 'okrugs' : 'districts';
  const apiParams = new URLSearchParams();
  for (const id of chosen) apiParams.append('district', id);
  for (const id of chosenOkrugs) apiParams.append('okrug', id);
  const sourceDate = params.get('source_date');
  if (sourceDate) apiParams.set('source_date', sourceDate);
  const apiQuery = apiParams.toString();
  const [report, setReport] = useState<StockReport>(), [error, setError] = useState(''), [loading, setLoading] = useState(true), [attempt, retry] = useState(0);
  useEffect(() => { const controller = new AbortController(); setError(''); setLoading(true);
    request(`/api/v1/moscow-property?${apiQuery}`, controller.signal).then(response => response.json()).then(stockReport)
      .then(data => { if (!controller.signal.aborted) { setReport(data); setLoading(false); } }).catch(reason => { if (!controller.signal.aborted) { setError(String(reason)); setLoading(false); } });
    return () => controller.abort(); }, [apiQuery, attempt]);
  function updateSelection(next: { districts: string[]; okrugs: string[] }) { change({ district: next.districts.join(',') || null, okrug: next.okrugs.join(',') || null }); }
  function toggleDistrict(id: string) { if (report) updateSelection(toggleStockDistrict(report.districts, chosen, chosenOkrugs, id)); }
  function toggleOkrug(id: string) { if (report) updateSelection(toggleStockOkrug(report.districts, chosen, chosenOkrugs, id)); }
  function clear() { change({ district: null, okrug: null }); }
  const selectedIds = report ? selectionDistricts(report.districts, chosen, chosenOkrugs) : [];
  const selected = report?.selected, city = report?.city;
  const selectedOkrugs = report?.okrugs.filter(row => row.districtIds.every(id => selectedIds.includes(id))).map(row => row.id) ?? [];
  const scopeName = selected?.id === 'selection' ? 'Выбранная территория' : selected?.name;
  return <main className="moscow-stock-page"><div className="page-heading"><div><div className="eyebrow">НЕДВИЖИМОСТЬ МОСКВЫ</div><h1>Существующее положение</h1><p className="muted">Жилые и нежилые объекты города · площади и функциональный состав</p></div>{report && <div className="stock-source-date"><label htmlFor="stock-source-date">Срез данных</label><select id="stock-source-date" value={report.sourceDate} disabled={loading} onChange={event => change({ source_date: event.target.value })}>{(report.snapshots ?? [{ sourceDate: report.sourceDate, version: report.version }]).map((row, index) => <option key={row.sourceDate} value={row.sourceDate}>{date(row.sourceDate)}{index === 0 ? ' · актуальный' : ''}</option>)}</select>{loading && <span role="status">Обновление данных…</span>}</div>}</div>
    {!report || !city ? <div className="load-state" role={error ? 'alert' : 'status'}>{error ? <AlertCircle /> : <RefreshCw className="loading-icon" />}<p>{error || 'Загрузка существующего положения…'}</p>{error && <><button onClick={() => retry(n => n + 1)}>Повторить</button><button onClick={clear}>Вся Москва</button></>}</div> : <>
      <div className="stock-city-overview"><div className="stock-city-kpis">
        <article className="stock-kpi"><span><Building2 size={18} />Всего недвижимости</span><div><strong>{million(city.totalM2)}</strong><small>млн м²</small></div></article>
        <article className="stock-kpi"><span><House size={18} />Жилые объекты</span><div><span className="stock-metric-caption">Общая площадь</span><strong>{housingMillion(city.housingM2)}</strong><small>млн м²</small></div><p className="stock-housing-living">Жилая площадь: <strong>{housingMillion(city.housingLivingM2)}</strong> млн м²</p></article>
        <article className="stock-kpi"><span><Building2 size={18} />Нежилые объекты</span><div><strong>{million(city.nonresidentialM2)}</strong><small>млн м²</small></div></article>
      </div>
      <MoscowCityComposition city={city} /></div>
      <section className="section stock-geography"><div className="section-heading"><div><h2>Площади по территориям Москвы</h2><p>Выберите несколько округов или районов. Итоги ниже рассчитаны по выбранной территории.</p></div><MoscowStockExport apiQuery={apiQuery} kind="map" version={report.version} sourceDate={report.sourceDate} disabled={loading || !!error} text /></div>
        <div className="stock-map-filters">
          <TerritoryPicker title="Округа" options={report.okrugs.map(row => ({ id: row.id, label: `${row.id} · ${row.label}` }))} chosen={selectedOkrugs} toggle={toggleOkrug} />
          <TerritoryPicker title="Районы" options={report.districts.map(row => ({ id: row.id, label: row.name }))} chosen={selectedIds} toggle={toggleDistrict} />
          <button onClick={clear} disabled={!chosen.length && !chosenOkrugs.length}><RotateCcw size={14} />Вся Москва</button>
          <span className="muted">{selectedIds.length ? `Выбрано районов: ${selectedIds.length}` : 'Вся Москва'}</span>
        </div>
        <div className="stock-map-mode" role="group" aria-label="Выбор на карте"><span>На карте:</span><button aria-pressed={mode === 'districts'} onClick={() => change({ map: null })}>Районы</button><button aria-pressed={mode === 'okrugs'} onClick={() => change({ map: 'okrugs' })}>Округа</button></div>
        <div className="stock-territory-panel" aria-busy={loading}><div className="stock-geography-grid"><DistrictMap districts={report.districts} okrugs={report.okrugs} selected={selectedIds} mode={mode} select={mode === 'districts' ? toggleDistrict : toggleOkrug} />
          <aside className="stock-map-summary" aria-busy={loading}><span className="eyebrow">{selected?.id === 'city' ? 'ГОРОД В ЦЕЛОМ' : 'ВЫБРАННАЯ ТЕРРИТОРИЯ'}</span><h3>{scopeName}</h3>{selected && <>
            <p className="muted">{selected.id === 'city' ? 'Москва' : `${report.selection.districtIds.length} районов · ${selected.okrugs.join(', ')}`}</p><Ratio row={selected} />
            <dl><div><dt>Всего площади</dt><dd>{thousand(selected.totalM2)}<small>тыс. м²</small></dd></div><div className="stock-summary-housing"><dt>Жилые объекты</dt><dd className="stock-summary-housing-breakdown"><dl><div><dt>Общая площадь</dt><dd>{housingMillion(selected.housingM2)}<small>млн м²</small></dd></div><div><dt>Жилая площадь</dt><dd>{housingMillion(selected.housingLivingM2)}<small>млн м²</small></dd></div></dl></dd></div><div><dt>Нежилые объекты</dt><dd>{thousand(selected.nonresidentialM2)}<small>тыс. м²</small></dd></div><div><dt>Нежилая площадь на жителя</dt><dd>{number(selected.nonresidentialPerPersonM2, 1)}<small>м² / чел.</small></dd></div></dl>
            <p className="stock-population-note">Население: {number(selected.population)} чел. на {date(report.populationDate)}</p>
          </>}{loading && <p role="status">Обновление выбранной территории…</p>}</aside>
        </div>
        {selected && !error && <div className={`stock-territory-groups ${loading ? 'stock-detail-loading' : ''}`}><h3>Функциональный состав · {scopeName}</h3>
        <div className="stock-group-cards">{selected.groups.map(group => <article key={group.id} style={{ borderTopColor: groupColors[group.id] }}><h3>{group.label}</h3><div className="stock-group-value">{thousand(group.areaM2)}<small>тыс. м²</small></div><div className="stock-group-share"><i style={{ width: `${group.sharePercent ?? 0}%`, background: groupColors[group.id] }} /></div><p>{pct(group.sharePercent)} нежилой площади</p><p className="muted">{number(group.perPersonM2, 2)} м² на жителя</p></article>)}</div>
        </div>}
        </div>
      </section>
      {error ? <div className="stock-load-error" role="alert"><AlertCircle size={18} /><p>{error}</p><button onClick={() => retry(n => n + 1)}>Повторить</button><button onClick={clear}>Вернуться к Москве</button></div> : selected && <div className={`stock-detail ${loading ? 'stock-detail-loading' : ''}`} aria-busy={loading}>
        <section className="section"><div className="section-heading"><div><h2>Площадь по назначению</h2><p>Классификация ФНО и функциональные группы</p></div><MoscowStockExport apiQuery={apiQuery} kind="categories" version={report.version} sourceDate={report.sourceDate} disabled={loading || !!error} /></div>
          <div className="table-wrap"><table><thead><tr><th>Назначение</th><th>Группа</th><th>Площадь, тыс. м²</th><th>Доля общей площади</th><th>Записей</th></tr></thead><tbody>{selected.categories?.map(row => <tr key={row.id}><th scope="row">{row.label}</th><td><span className="stock-group-label">{categoryGroup(row.group, selected)}</span></td><td>{thousand(row.areaM2)}</td><td>{pct(selected.totalM2 ? row.areaM2 / selected.totalM2 * 100 : null)}</td><td>{number(row.records)}</td></tr>)}</tbody><tfoot><tr><th>Итого</th><td /><td>{thousand(selected.totalM2)}</td><td>100%</td><td>{number(selected.records)}</td></tr></tfoot></table></div>
        </section>
      </div>}
      <details className="section stock-methodology"><summary>О данных и расчётах</summary><p>Существующее положение на {date(report.sourceDate)}. Жилые объекты — категория «01 Жилые». Их общая площадь разделена на жилую площадь квартир и оставшуюся нежилую площадь. Нежилые объекты — остальные категории реестра. Доли рассчитаны из сумм площадей выбранных территорий.</p><p>СОЦ-БЫТ: социальные, образовательные, лечебные, спортивные, культурные, религиозные, торгово-бытовые объекты, гостиницы и общежития. МПТ: промышленно-производственные и административно-деловые объекты. ЖКХ: коммунально-складские, жилищно-коммунальные, специальные и транспортные объекты. Доли групп рассчитаны от площади нежилых объектов.</p><p>Числа записей относятся к строкам реестра и не являются подтверждённым количеством уникальных зданий. Население приведено на {date(report.populationDate)}; при отсутствии численности по части выбранной территории обеспеченность не рассчитывается.</p><p>В итогах города учтена строка «Без района» — {thousand(report.districts.find(row => row.id === 'unassigned')?.totalM2 ?? 0)} тыс. м². Она доступна в списке районов, но не нанесена на карту. При одновременном выборе округа и входящего в него района площадь учитывается один раз. Границы — OpenStreetMap; площади — из предоставленного Excel.</p><AnalystOnly>{report.source && <p>Источник: {report.source.file}, лист «{report.source.rawSheet}», столбец {report.source.areaColumn} «Общая площадь» и столбец K «Общая площадь жилая». Районные суммы сверены с листом «{report.source.summarySheet}» до применения классификации дашборда.</p>}</AnalystOnly></details>
    </>}<footer className="page-footer">Аналитика Москвы · существующее положение</footer></main>;
}

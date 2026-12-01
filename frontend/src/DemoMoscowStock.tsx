import type { DemoMoscowStockData } from './demoMoscowStockData';
import { stockBins } from './moscowPropertyData';
import './demoMoscowStock.css';

const value = (areaM2: number) => new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(areaM2 / 1e6);
const pct = (share: number | null) => share === null ? '—' : `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format(share)}%`;

export function DemoMoscowStock({ data }: { data: DemoMoscowStockData }) {
  const [x, y, width, height] = data.map.bounds, zoom = 1.22;
  // Keep the north edge visible; the southern tip may extend below the frame.
  const mapView = [x + width * (1 - 1 / zoom) / 2, y, width / zoom, height / zoom];
  return <div className="demo-stock-content">
    <div className="demo-stock-totals">{data.totals.map(row => <section key={row.id} aria-label={row.label} style={{ borderTopColor: row.color }}>
      <h2>{row.label}</h2><p><strong>{value(row.areaM2)}</strong><span>млн м²</span></p>
    </section>)}</div>
    <div className="demo-stock-body">
      <section className="demo-stock-map" aria-label="Доля нежилой площади по районам Москвы">
        <h2>Доля нежилой площади по районам</h2>
        <svg viewBox={mapView.join(' ')} preserveAspectRatio="xMidYMin meet" role="img" aria-label="Карта районов Москвы: цвет показывает долю нежилой площади">
          {data.map.shapes.map(shape => <path key={shape.id} d={shape.path} fill={shape.color} fillRule="evenodd" stroke="var(--panel)" strokeWidth="1" vectorEffect="non-scaling-stroke">
            <title>{`${shape.name} · Нежильё ${pct(shape.nonresidentialPercent)}`}</title>
          </path>)}
        </svg>
        <div className="demo-stock-map-legend">{stockBins.map(bin => <span key={bin.label}><i style={{ background: bin.color }} />{bin.label}</span>)}</div>
        <p className="demo-stock-attribution">Границы: <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a> · <a href="https://opendatacommons.org/licenses/odbl/1-0/" target="_blank" rel="noreferrer">ODbL</a></p>
      </section>
      <div className="demo-stock-composition">
        <section className="demo-stock-ratio" aria-label="Соотношение жилых и нежилых объектов по площади">
          <h2>Соотношение площадей</h2>
          <div className="demo-stock-ratio-values">
            <p><span>Жилые объекты</span><strong style={{ color: data.totals[1].color }}>{pct(data.housingPercent)}</strong></p>
            <p><span>Нежилые объекты</span><strong style={{ color: data.totals[2].color }}>{pct(data.nonresidentialPercent)}</strong></p>
          </div>
          <div className="demo-stock-ratio-bar" aria-hidden="true"><i style={{ width: `${data.housingPercent ?? 0}%`, background: data.totals[1].color }} /><i style={{ width: `${data.nonresidentialPercent ?? 0}%`, background: data.totals[2].color }} /></div>
        </section>
        <section className="demo-stock-functions" aria-label="Функциональный состав нежилой площади">
          <h2>Функциональный состав</h2><p className="demo-stock-caption">Доля нежилой площади Москвы</p>
          {data.groups.map(group => <div className="demo-stock-function" key={group.id}>
            <div className="demo-stock-function-heading"><h3><i style={{ background: group.color }} />{group.label}</h3><p><strong>{value(group.areaM2)}</strong><span>млн м²</span></p><span>{pct(group.sharePercent)}</span></div>
            <div className="demo-stock-function-bar" aria-hidden="true"><i style={{ width: `${group.sharePercent ?? 0}%`, background: group.color }} /></div>
          </div>)}
        </section>
      </div>
    </div>
  </div>;
}

import { number } from './format';
import { cityNonresidentialCategories } from './moscowPropertyData';
import type { StockDistrict } from './moscowPropertyData';

const colors: Record<string, string> = { social: '#547c9b', mpt: '#78988c', utilities: '#b09470', other: '#a0a9b5' };
const groups = [{ id: 'social', label: 'СОЦ-БЫТ' }, { id: 'mpt', label: 'МПТ' }, { id: 'utilities', label: 'ЖКХ' }, { id: 'other', label: 'Прочие' }];

export default function MoscowCityComposition({ city }: { city: StockDistrict }) {
  const rows = cityNonresidentialCategories(city), max = Math.max(0, ...rows.map(row => row.areaM2));
  const label = (name: string) => name.replace(/^\d{2}\s+/, '');
  const area = (value: number) => number(value / 1000, 1);
  return <section className="stock-city-composition" aria-labelledby="stock-city-composition-title">
    <div className="stock-city-composition-heading"><div><span className="eyebrow">МОСКВА ЦЕЛИКОМ</span><h2 id="stock-city-composition-title">Нежилые объекты по назначению</h2></div><div className="stock-city-composition-total"><span>Общая площадь</span><strong>{area(city.nonresidentialM2)} <small>тыс. м²</small></strong></div></div>
    <div className="stock-city-composition-band" role="img" aria-label="Распределение нежилой площади Москвы по назначениям; значения приведены в списке ниже">
      {rows.map(row => <span key={row.id} style={{ width: `${row.sharePercent}%`, background: colors[row.group] ?? colors.other }} title={`${label(row.label)}: ${area(row.areaM2)} тыс. м² · ${number(row.sharePercent, 1)}% нежилой площади`} />)}
    </div>
    <div className="stock-city-composition-legend">{groups.filter(group => rows.some(row => row.group === group.id)).map(group => <span key={group.id}><i style={{ background: colors[group.id] }} />{group.label}</span>)}</div>
    <ul className="stock-city-category-list">{rows.map(row => <li key={row.id}>
      <div className="stock-city-category-caption"><span>{label(row.label)}</span><strong>{area(row.areaM2)} <small>тыс. м²</small></strong></div>
      <div className="stock-city-category-bar" aria-hidden="true"><i style={{ width: `${max ? row.areaM2 / max * 100 : 0}%`, background: colors[row.group] ?? colors.other }} /></div>
    </li>)}</ul>
  </section>;
}

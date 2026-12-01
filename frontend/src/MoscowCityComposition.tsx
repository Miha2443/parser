import { number } from './format';
import { cityNonresidentialCategories } from './moscowPropertyData';
import type { StockDistrict } from './moscowPropertyData';

export default function MoscowCityComposition({ city }: { city: StockDistrict }) {
  const rows = cityNonresidentialCategories(city);
  const label = (name: string) => name.replace(/^\d{2}\s+/, '');
  const area = (value: number) => number(value / 1000, 1);
  return <section className="stock-city-composition" aria-labelledby="stock-city-composition-title">
    <div className="stock-city-composition-heading"><h2 id="stock-city-composition-title">Нежилые объекты по назначению</h2></div>
    <ul className="stock-city-category-list">{rows.map(row => <li key={row.id}>
      <div className="stock-city-category-caption"><span>{label(row.label)}</span><strong>{area(row.areaM2)} <small>тыс. м²</small></strong></div>
    </li>)}</ul>
  </section>;
}

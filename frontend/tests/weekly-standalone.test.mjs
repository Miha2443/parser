import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const html = readFileSync(new URL('../../pipeline/templates/weekly_standalone.html', import.meta.url), 'utf8');
const script = /<script>\s*([\s\S]*?)<\/script>/.exec(html)[1];
function payload() {
  const series = {};
  for (const year of [2026, 2025]) {
    series[year] = {};
    for (const metric of ['total', 'housing', 'nonresidential']) {
      const factor = (year === 2026 ? 1 : .5) * (metric === 'nonresidential' ? .2 : metric === 'housing' ? .8 : 1);
      series[year][metric] = { year, metric, cutoff: `${year}-09-06`, weeks: [
        { id: `${year}-W35`, week: 35, weekYear: year, start: `${year}-08-24`, end: `${year}-08-30`, weekM2: 1000000 * factor, cumulativeM2: 1000000 * factor, weekRecords: 2 },
        { id: `${year}-W36`, week: 36, weekYear: year, start: `${year}-08-31`, end: `${year}-09-06`, weekM2: 100000 * factor, cumulativeM2: 1100000 * factor, weekRecords: 1 },
      ] };
      if (metric === 'housing') for (const week of series[year][metric].weeks) Object.assign(week, {
        livingWeekM2: week.weekM2 * .7, livingCumulativeM2: week.cumulativeM2 * .7,
        renovationWeekM2: week.weekM2 * .25, renovationCumulativeM2: week.cumulativeM2 * .25,
        renovationLivingWeekM2: week.weekM2 * .175, renovationLivingCumulativeM2: week.cumulativeM2 * .175,
      });
    }
  }
  return { schemaVersion: 3, housingIncludesMop: true, renovationFlagAvailable: true, years: [2026, 2025], metrics: [{ id: 'total', label: 'Всего' }, { id: 'housing', label: 'Жильё' }, { id: 'nonresidential', label: 'Нежильё' }], sourceDate: '2026-11-25', region: 'Москва', series };
}
function screen(data = payload(), width = 1440, height = 440) {
  class Element {
    constructor(tag = 'div') { this.tag = tag; this.children = []; this.attributes = {}; this.handlers = {}; this.style = {}; this.value = ''; this._text = ''; this.clientWidth = width; this.clientHeight = height; this.offsetWidth = 260; this.offsetHeight = 140; }
    set textContent(value) { this._text = String(value); this.children = []; }
    get textContent() { return this._text + this.children.map(node => node.textContent).join(''); }
    appendChild(node) { this.children.push(node); if (this.tag === 'select' && !this.value) this.value = node.value; return node; }
    replaceChildren(...children) { this._text = ''; this.children = children; }
    setAttribute(key, value) { this.attributes[key] = String(value); }
    getAttribute(key) { return this.attributes[key] ?? null; }
    addEventListener(name, callback) { this.handlers[name] = callback; }
    get selectedOptions() { return this.children.filter(option => option.value === this.value); }
    getBoundingClientRect() { return { left: 0, top: 0, width: this.clientWidth, height: this.clientHeight }; }
    getBBox() { const font = Number(this.attributes['font-size'] || 16), width = this.textContent.length * font * .61; return { x: Number(this.attributes.x || 0) - width / 2, y: Number(this.attributes.y || 0) - font * .88, width, height: font * 1.15 }; }
    closest() { return this.attributes['data-week'] === undefined ? null : this; }
    async requestFullscreen() { throw new Error('Unavailable in test'); }
  }
  const elements = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Element(['year', 'month-from', 'month-to', 'week'].includes(match[1]) ? 'select' : 'div')]));
  elements['weekly-data'].textContent = JSON.stringify(data);
  const document = { getElementById: id => elements[id], createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), fullscreenElement: null };
  runInNewContext(script, { document, window: { addEventListener() {} }, Intl,
    ResizeObserver: class { constructor(callback) { this.callback = callback; } observe() { this.callback(); } },
    requestAnimationFrame(callback) { callback(); return 1; }, cancelAnimationFrame() {},
  });
  return elements;
}
test('one offline chart stacks housing and nonresidential, defaults to September and supports whole-year/month selection', async () => {
  const view = screen();
  assert.equal(view['weekly-value'].textContent, '0,10');
  assert.equal(view['cumulative-value'].textContent, '1,10');
  assert.equal(view['month-from'].value, '9'); assert.equal(view['month-to'].value, '9');
  assert.equal(view['week'].children.length, 1);
  const bars = view['chart'].children.filter(node => node.tag === 'rect' && node.attributes['data-series']);
  assert.deepEqual(bars.map(node => node.attributes['data-series']), ['housing', 'nonresidential']);
  assert.equal(Number(bars[0].attributes.y), Number(bars[1].attributes.y) + Number(bars[1].attributes.height));
  const totalLabel = view.chart.children.find(node => node.attributes['data-value-label'] === 'total');
  assert.equal(totalLabel.attributes['font-weight'], '800');
  assert.ok(Number(totalLabel.attributes.y) < Number(bars[1].attributes.y));
  assert.equal(view.chart.children.filter(node => node.tag === 'path').length, 0);
  assert.equal(view['weekly-housing-total'].textContent, '0,08');
  assert.equal(view['weekly-housing-living'].textContent, '0,06');
  assert.equal(view['weekly-renovation-total'].textContent, '0,02');
  assert.equal(view['cumulative-renovation-total'].textContent, '0,22');
  const dateLabel = view.chart.children.find(node => node.attributes['data-week-date'] === '2026-W36');
  const weekLabel = view.chart.children.find(node => node.attributes['data-week-number'] === '2026-W36');
  assert.equal(dateLabel.textContent, '31.08–06.09'); assert.equal(weekLabel.textContent, '36 нед.');
  assert.ok(Number(dateLabel.attributes.y) < Number(weekLabel.attributes.y));
  view['whole-year'].handlers.click();
  assert.equal(view['month-from'].value, '1'); assert.equal(view['week'].children.length, 2);
  view['week'].value = '0'; view['week'].handlers.change();
  assert.equal(view['weekly-value'].textContent, '1,00');
  assert.equal(view['cumulative-value'].textContent, '1,00');
  view['plot'].handlers.keydown({ key: 'ArrowRight', preventDefault() {} });
  assert.equal(view['week'].value, '1');
  view['year'].value = '2025'; view['year'].handlers.change();
  assert.equal(view['cumulative-value'].textContent, '0,55');
  assert.equal(view['month-from'].value, '9');
  view['month-to'].value = '8'; view['month-to'].handlers.change();
  assert.equal(view['month-from'].value, '8'); assert.equal(view['week'].value, '0');
  const target = view['chart'].children.find(node => node.attributes['data-week'] === '0');
  view['plot'].handlers.click({ target });
  assert.equal(view['cumulative-value'].textContent, '0,50');
  view['plot'].handlers.pointermove({ target, clientX: 120, clientY: 100 });
  assert.match(view['tooltip'].textContent, /35-я неделя/);
  assert.match(view['tooltip'].textContent, /Всего: 0,5 млн м²/);
  assert.match(view['tooltip'].textContent, /Жильё: 0,4 млн м²/);
  view['month-to'].value = '9'; view['month-to'].handlers.change();
  view['plot'].handlers.keydown({ key: 'End', preventDefault() {} }); assert.equal(view['week'].value, '1');
  await view['fullscreen'].handlers.click(); assert.match(view['status'].textContent, /F11/);
  assert.match(view['source-date'].textContent, /25\.11\.2026/);
  assert.ok(!/NaN|Infinity/.test(JSON.stringify(view['chart'].children.map(node => node.attributes))));
  for (const label of view['chart'].children.filter(node => node.tag === 'text')) assert.doesNotMatch(label.textContent, /\d,[0-9]{2}/);
  assert.doesNotMatch(script, /\bfetch\s*\(|XMLHttpRequest|localStorage|sessionStorage/);
});
test('invalid accumulation never appears as a successful display', () => {
  const invalid = payload(); invalid.series[2026].total.weeks[1].cumulativeM2 = 1;
  const view = screen(invalid);
  assert.equal(view['screen'].children[0].attributes.role, 'alert');
  assert.match(view['screen'].textContent, /Нарушена сверка/);
});
test('a year ending before September uses the available months and inconsistent housing totals are rejected', () => {
  const data = payload();
  for (const year of data.years) for (const metric of data.metrics) {
    data.series[year][metric.id].weeks[0].end = `${year}-05-31`;
    data.series[year][metric.id].weeks[1].end = `${year}-06-07`;
  }
  const view = screen(data);
  assert.equal(view['month-from'].value, '1'); assert.equal(view['month-to'].value, '6');
  const invalid = payload(); invalid.series[2026].housing.weeks[1].weekM2 = 900000;
  invalid.series[2026].housing.weeks[1].cumulativeM2 = 1700000;
  const failed = screen(invalid);
  assert.equal(failed['screen'].children[0].attributes.role, 'alert');
  assert.match(failed['screen'].textContent, /Не сходятся/);
});
test('large-screen columns contain both component values, have bold totals and do not overlap labels', () => {
  const data = payload(); data.years = [2026];
  for (const metric of data.metrics) {
    let cumulativeM2 = 0;
    data.series[2026][metric.id].weeks = Array.from({ length: 14 }, (_, index) => {
      const start = new Date(Date.UTC(2026, 7, 31 + index * 7)), end = new Date(Math.min(Date.UTC(2026, 11, 5), start.getTime() + 6 * 86400000));
      const total = 120000 + index % 3 * 10000, housing = 75000 + index % 3 * 5000;
      const weekM2 = metric.id === 'total' ? total : metric.id === 'housing' ? housing : total - housing;
      cumulativeM2 += weekM2;
      return { id: `2026-W${36 + index}`, week: 36 + index, weekYear: 2026, start: start.toISOString().slice(0, 10), end: end.toISOString().slice(0, 10), weekM2, cumulativeM2, weekRecords: 1,
        ...(metric.id === 'housing' ? { livingWeekM2: weekM2 * .7, livingCumulativeM2: cumulativeM2 * .7,
          renovationWeekM2: weekM2 * .25, renovationCumulativeM2: cumulativeM2 * .25,
          renovationLivingWeekM2: weekM2 * .175, renovationLivingCumulativeM2: cumulativeM2 * .175 } : {}) };
    });
  }
  for (const width of [1366, 1920]) {
    const view = screen(data, width, 560), nodes = view.chart.children;
    const labels = nodes.filter(node => node.attributes['data-value-label']);
    assert.equal(labels.length, 42);
    for (const label of labels) {
      if(label.attributes['data-value-label'] === 'total') {
        assert.equal(label.attributes['font-weight'], '800');
        assert.equal(label.attributes['data-label-placement'], 'above');
      } else {
        const segment=nodes.find(node=>node.tag==='rect'&&node.attributes['data-series']===label.attributes['data-value-label']&&node.attributes['data-column']===label.attributes['data-column']);
        assert.equal(label.attributes['data-label-placement'], 'inside');
        const box=label.getBBox();
        assert.ok(box.x>=Number(segment.attributes.x)&&box.x+box.width<=Number(segment.attributes.x)+Number(segment.attributes.width));
        assert.ok(box.y>=Number(segment.attributes.y)&&box.y+box.height<=Number(segment.attributes.y)+Number(segment.attributes.height));
      }
      assert.ok(Number(label.attributes['font-size']) >= 16);
    }
    const boxes = labels.map(label => label.getBBox());
    boxes.forEach((box, index) => boxes.slice(index + 1).forEach(other => {
      assert.ok(!(box.x < other.x + other.width && box.x + box.width > other.x && box.y < other.y + other.height && box.y + box.height > other.y), 'value labels intersect');
    }));
  }
});

test('zero and tiny components keep their real height and have separate readable labels below the columns', () => {
  const data=payload();
  data.series[2026].housing.weeks[1].weekM2=0;
  data.series[2026].housing.weeks[1].cumulativeM2=800000;
  for(const [key,factor] of [['living',.7],['renovation',.25],['renovationLiving',.175]]) {
    data.series[2026].housing.weeks[1][key+'WeekM2']=0;
    data.series[2026].housing.weeks[1][key+'CumulativeM2']=800000*factor;
  }
  data.series[2026].nonresidential.weeks[1].weekM2=100000;
  data.series[2026].nonresidential.weeks[1].cumulativeM2=300000;
  const view=screen(data);view['whole-year'].handlers.click();
  const nodes=view.chart.children;
  const zero=nodes.find(node=>node.tag==='rect'&&node.attributes['data-series']==='housing'&&node.attributes['data-column']==='2026-W36');
  assert.equal(zero.attributes.height,'0');
  const label=nodes.find(node=>node.attributes['data-value-label']==='housing'&&node.attributes['data-column']==='2026-W36');
  assert.equal(label.textContent,'0');assert.equal(label.attributes['data-label-placement'],'below');
  const date=nodes.find(node=>node.attributes['data-week-date']==='2026-W36');
  assert.ok(label.getBBox().y>Number(zero.attributes.y));
  assert.ok(label.getBBox().y+label.getBBox().height<Number(date.attributes.y));
});
test('missing renovation flag renders unknown values and inconsistent structure fails closed', () => {
  const data = payload(); data.renovationFlagAvailable = false;
  for (const year of data.years) for (const week of data.series[year].housing.weeks) {
    for (const key of ['renovationWeekM2', 'renovationCumulativeM2', 'renovationLivingWeekM2', 'renovationLivingCumulativeM2']) week[key] = null;
  }
  const view = screen(data);
  assert.equal(view['weekly-renovation-total'].textContent, '—');
  assert.equal(view['cumulative-renovation-living'].textContent, '—');
  const invalid = payload(); invalid.series[2026].housing.weeks[1].livingCumulativeM2 = 1;
  assert.match(screen(invalid).screen.textContent, /Нарушена сверка структуры/);
});

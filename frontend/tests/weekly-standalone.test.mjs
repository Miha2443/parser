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
      const factor = (year === 2026 ? 1 : .5) * (metric === 'nonresidential' ? .2 : 1);
      series[year][metric] = { year, metric, cutoff: `${year}-09-06`, weeks: [
        { id: `${year}-W35`, week: 35, weekYear: year, start: `${year}-08-24`, end: `${year}-08-30`, weekM2: 1000000 * factor, cumulativeM2: 1000000 * factor, weekRecords: 2 },
        { id: `${year}-W36`, week: 36, weekYear: year, start: `${year}-08-31`, end: `${year}-09-06`, weekM2: 100000 * factor, cumulativeM2: 1100000 * factor, weekRecords: 1 },
      ] };
    }
  }
  return { schemaVersion: 1, years: [2026, 2025], metrics: [{ id: 'total', label: 'Всего' }, { id: 'housing', label: 'Жильё' }, { id: 'nonresidential', label: 'Нежильё' }], sourceDate: '2026-11-25', region: 'Москва', series };
}
function screen(data = payload()) {
  class Element {
    constructor(tag = 'div') { this.tag = tag; this.children = []; this.attributes = {}; this.handlers = {}; this.style = {}; this.value = ''; this._text = ''; this.clientWidth = 1440; this.clientHeight = 440; this.offsetWidth = 260; this.offsetHeight = 140; }
    set textContent(value) { this._text = String(value); this.children = []; }
    get textContent() { return this._text + this.children.map(node => node.textContent).join(''); }
    appendChild(node) { this.children.push(node); if (this.tag === 'select' && !this.value) this.value = node.value; return node; }
    replaceChildren(...children) { this._text = ''; this.children = children; }
    setAttribute(key, value) { this.attributes[key] = String(value); }
    getAttribute(key) { return this.attributes[key] ?? null; }
    addEventListener(name, callback) { this.handlers[name] = callback; }
    get selectedOptions() { return this.children.filter(option => option.value === this.value); }
    getBoundingClientRect() { return { left: 0, top: 0, width: this.clientWidth, height: this.clientHeight }; }
    closest() { return this.attributes['data-week'] === undefined ? null : this; }
    async requestFullscreen() { throw new Error('Unavailable in test'); }
  }
  const elements = Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Element(['year', 'metric', 'week'].includes(match[1]) ? 'select' : 'div')]));
  elements['weekly-data'].textContent = JSON.stringify(data);
  const document = { getElementById: id => elements[id], createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), fullscreenElement: null };
  runInNewContext(script, { document, window: { addEventListener() {} }, Intl,
    ResizeObserver: class { constructor(callback) { this.callback = callback; } observe() { this.callback(); } },
    requestAnimationFrame(callback) { callback(); return 1; }, cancelAnimationFrame() {},
  });
  return elements;
}
test('one offline chart selects years, categories and weeks without changing canonical values', async () => {
  const view = screen();
  assert.equal(view['weekly-value'].textContent, '0,1');
  assert.equal(view['cumulative-value'].textContent, '1,1');
  assert.equal(view['metric'].children.length, 3);
  assert.equal(view['chart'].children.filter(node => node.tag === 'path').length, 1);
  view['week'].value = '0'; view['week'].handlers.change();
  assert.equal(view['weekly-value'].textContent, '1');
  assert.equal(view['cumulative-value'].textContent, '1');
  view['plot'].handlers.keydown({ key: 'ArrowRight', preventDefault() {} });
  assert.equal(view['week'].value, '1');
  view['year'].value = '2025'; view['year'].handlers.change();
  assert.equal(view['cumulative-value'].textContent, '0,55');
  view['metric'].value = 'nonresidential'; view['metric'].handlers.change();
  assert.equal(view['cumulative-value'].textContent, '0,11');
  const target = view['chart'].children.find(node => node.attributes['data-week'] === '0');
  view['plot'].handlers.click({ target });
  assert.equal(view['cumulative-value'].textContent, '0,1');
  view['plot'].handlers.pointermove({ target, clientX: 120, clientY: 100 });
  assert.match(view['tooltip'].textContent, /35-я неделя/);
  view['latest'].handlers.click(); assert.equal(view['week'].value, '1');
  await view['fullscreen'].handlers.click(); assert.match(view['status'].textContent, /F11/);
  assert.match(view['source-date'].textContent, /25\.11\.2026/);
  assert.ok(!/NaN|Infinity/.test(JSON.stringify(view['chart'].children.map(node => node.attributes))));
  assert.doesNotMatch(script, /\bfetch\s*\(|XMLHttpRequest|localStorage|sessionStorage/);
});
test('invalid accumulation never appears as a successful display', () => {
  const invalid = payload(); invalid.series[2026].total.weeks[1].cumulativeM2 = 1;
  const view = screen(invalid);
  assert.equal(view['screen'].children[0].attributes.role, 'alert');
  assert.match(view['screen'].textContent, /Нарушена сверка/);
});

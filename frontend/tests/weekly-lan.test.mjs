import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import test from 'node:test';

const html=readFileSync(new URL('../../pipeline/templates/weekly_lan.html',import.meta.url),'utf8');
const script=html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
function payload(count=2,year=2026){
  const series={total:{year,weeks:[]},housing:{year,weeks:[]},nonresidential:{year,weeks:[]}};
  for(let i=0;i<count;i++){
    const total=(i+1)*100000,cumulative=(i+1)*(i+2)/2*100000;
    const start=['08-24','08-31','09-07'][i],end=['08-30','09-06','09-13'][i];
    for(const [id,factor] of [['total',1],['housing',.8],['nonresidential',.2]]){
      const week={id:`${year}-W${35+i}`,week:35+i,weekYear:year,start:`${year}-${start}`,end:`${year}-${end}`,weekM2:total*factor,cumulativeM2:cumulative*factor};
      if(id==='housing')for(const [field,multiplier] of [['living',.7],['renovation',.25],['renovationLiving',.175]]){
        week[field+'WeekM2']=week.weekM2*multiplier;week[field+'CumulativeM2']=week.cumulativeM2*multiplier;
      }
      series[id].weeks.push(week);
    }
  }
  return{schemaVersion:3,housingIncludesMop:true,renovationFlagAvailable:true,years:[year],metrics:[{id:'total'},{id:'housing'},{id:'nonresidential'}],sourceDate:`${year}-09-06`,region:'Москва',series:{[year]:series}};
}
function screen(data=payload()){
  let pendingDraw=null,printCalls=0;
  class Element{
    constructor(tag='div'){this.tag=tag;this.children=[];this.handlers={};this.attributes={};this.value='';this._text='';this.style={setProperty(key,value){this[key]=value;}};this.hidden=false;this.clientWidth=1280;this.clientHeight=500;this.scrollLeft=70;}
    set textContent(value){this._text=String(value);this.children=[];}
    get textContent(){return this._text+this.children.map(n=>n.textContent).join('');}
    replaceChildren(...children){this.children=children;this._text='';}
    appendChild(node){this.children.push(node);return node;}
    setAttribute(key,value){this.attributes[key]=String(value);}
    addEventListener(name,fn){this.handlers[name]=fn;}
  }
  const nodes=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes['weekly-data'].textContent=JSON.stringify(data);
  const toggles=['housing','nonresidential'].map(id=>Object.assign(new Element(),{dataset:{toggleCategory:id}}));
  const handlers={},key=new Element();
  const document={getElementById:id=>nodes[id],createElement:tag=>tag==='canvas'?{getContext:()=>({font:'',measureText(text){const size=Number(/([\d.]+)px/.exec(this.font)?.[1]||14);return{width:String(text).length*size*.57};}})}:new Element(tag),createElementNS:(_,tag)=>new Element(tag),body:{classList:{contains:()=>true}},
    querySelectorAll:selector=>selector==='[data-toggle-category]'?toggles:[],querySelector:()=>key};
  runInNewContext(script,{document,window:{innerWidth:1920,print(){printCalls++;},addEventListener:(name,fn)=>{handlers[name]=fn;}},Intl,Date,
    requestAnimationFrame:fn=>{pendingDraw=fn;return 1;},cancelAnimationFrame(){pendingDraw=null;},ResizeObserver:class{observe(){}},console:{warn(){}},
  });
  return{nodes,toggles,handlers,get printCalls(){return printCalls;},draw(){const fn=pendingDraw;pendingDraw=null;fn?.();},update(next){const detail={payload:next,accepted:false};handlers['weekly-screen-data']({detail});return detail.accepted;}};
}

test('daily data updates totals and follows the latest week without losing the month range or hidden category',()=>{
  const view=screen(),n=view.nodes;
  assert.equal(n['month-from'].value,'9');assert.equal(n['month-to'].value,'9');
  assert.equal(n['weekly-value'].textContent,'0,20');
  view.toggles[0].handlers.click();
  assert.equal(view.toggles[0].attributes['aria-pressed'],'false');
  const next=payload(3);next.collectedAt='2026-12-07T10:02:00+03:00';
  assert.equal(view.update(next),true);
  assert.equal(n['weekly-value'].textContent,'0,30');assert.equal(n['cumulative-value'].textContent,'0,60');
  assert.equal(n['week'].value,'2');assert.equal(n['month-from'].value,'9');
  assert.equal(view.toggles[0].attributes['aria-pressed'],'false');
  assert.equal(n['source-updated'].textContent,'Скачано 07.12.2026 10:02');
});

test('a manually selected historical week stays selected and invalid daily data is rejected',()=>{
  const view=screen(),n=view.nodes;
  n['whole-year'].handlers.click();n['week'].value='0';n['week'].handlers.change();
  assert.equal(view.update(payload(3)),true);
  assert.equal(n['weekly-value'].textContent,'0,10');assert.equal(n['week'].value,'0');assert.equal(n['month-from'].value,'1');
  const invalid=payload(3);invalid.series[2026].total.weeks[2].cumulativeM2=1;
  assert.equal(view.update(invalid),false);assert.equal(n['weekly-value'].textContent,'0,10');
});

test('January data and the next year do not force a nonexistent September–December selection',()=>{
  const view=screen(),next=payload(2,2027);
  for(const series of Object.values(next.series[2027]))for(const [i,w] of series.weeks.entries()){
    w.start=`2027-01-0${1+i*3}`;w.end=`2027-01-0${3+i*3}`;
  }
  assert.equal(view.update(next),true);
  assert.equal(view.nodes.year.value,'2027');
  assert.equal(view.nodes['month-from'].value,'1');assert.equal(view.nodes['month-to'].value,'1');
  assert.equal(view.nodes['week'].children.length,2);
});

const walk=node=>[node,...node.children.flatMap(walk)];
function longPayload(count){
  const data=payload(1);data.sourceDate='2026-12-31';
  for(const [id,factor] of [['total',1],['housing',.8],['nonresidential',.2]]){
    let cumulative=0;
    data.series[2026][id].weeks=Array.from({length:count},(_,i)=>{
      const start=new Date(i===0?Date.UTC(2026,0,1):Date.UTC(2026,0,5+(i-1)*7));
      const end=new Date(i===0?Date.UTC(2026,0,4):Math.min(Date.UTC(2026,11,31),start.getTime()+6*86400000));
      const value=(i===count-1?2000000:100000)*factor;cumulative+=value;
      const week={id:`2026-W${i+1}`,week:i+1,weekYear:2026,start:start.toISOString().slice(0,10),end:end.toISOString().slice(0,10),weekM2:value,cumulativeM2:cumulative};
      if(id==='housing')for(const [field,multiplier] of [['living',.7],['renovation',.25],['renovationLiving',.175]]){week[field+'WeekM2']=value*multiplier;week[field+'CumulativeM2']=cumulative*multiplier;}
      return week;
    });
  }
  return data;
}

test('print button and Ctrl+P produce a frozen, complete report without changing the screen selection or scroll',()=>{
  const view=screen(),n=view.nodes;view.draw();
  const chart=JSON.stringify(n.chart.children),selection=n.week.value,scroll=n['chart-scroll'].scrollLeft;
  n.print.handlers.click();assert.equal(view.printCalls,1);
  const sheets=n['print-report'].children;assert.equal(sheets.length,1);
  const printed=walk(sheets[0]);
  assert.equal(printed.filter(node=>node.attributes['data-week-date']).length,1);
  assert.ok(sheets[0].textContent.includes('0,20'));assert.ok(sheets[0].textContent.includes('31.08–06.09'));
  const frozen=sheets[0].textContent;
  view.handlers.beforeprint();assert.equal(n['print-report'].children.length,1);
  assert.equal(view.update(payload(3)),true);view.draw();
  assert.equal(sheets[0].textContent,frozen,'hourly refresh changed a report already being printed');
  assert.equal(JSON.stringify(n.chart.children),chart);
  assert.equal(n['chart-scroll'].scrollLeft,scroll);
  view.handlers.afterprint();assert.equal(n['print-report'].children.length,0);view.draw();
  assert.notEqual(n.week.value,selection,'new latest week should still be installed after printing');
  view.handlers.beforeprint();assert.equal(n['print-report'].children.length,1);
});

test('long periods print every week once on balanced pages of at most fourteen weeks, with one shared scale',()=>{
  for(const count of [14,15,53]){
    const data=longPayload(count),view=screen(data),n=view.nodes;
    n['whole-year'].handlers.click();view.draw();n['chart-scroll'].scrollLeft=123;view.handlers.beforeprint();
    const sheets=n['print-report'].children;
    assert.equal(sheets.length,Math.ceil(count/14));
    const printedDates=[];let priorTicks=null;
    for(const sheet of sheets){
      const all=walk(sheet),svg=all.find(node=>node.tag==='svg');
      assert.equal(svg.attributes.viewBox,'0 0 1020 400');assert.equal(svg.style.width,'100%');
      const dates=all.filter(node=>node.attributes['data-week-date']);
      assert.ok(dates.length<=14&&dates.length>=Math.floor(count/sheets.length));
      printedDates.push(...dates.map(node=>node.attributes['data-week-date']));
      assert.equal(all.filter(node=>node.attributes['data-value-label']==='total').length,dates.length);
      assert.equal(all.filter(node=>node.attributes['data-value-label']==='housing').length,dates.length);
      assert.equal(all.filter(node=>node.attributes['data-value-label']==='nonresidential').length,dates.length);
      assert.equal(all.filter(node=>node.attributes['data-week']).length,0);
      const ticks=svg.children.filter(node=>node.tag==='text'&&node.attributes['text-anchor']==='end'&&!node.attributes['data-breakdown-label']).map(node=>node.textContent);
      if(priorTicks)assert.deepEqual(ticks,priorTicks);priorTicks=ticks;
      for(const node of all.filter(node=>node.tag==='text')){
        const x=Number(node.attributes.x),y=Number(node.attributes.y),font=Number(node.attributes['font-size']);
        assert.ok(x>=0&&x<=1020&&y>=0&&y<=400,'print text falls outside the page chart');
        assert.ok(font>=10.5,'print label is too small');
      }
      assert.ok(sheet.textContent.includes('Дата среза'));
    }
    assert.deepEqual(printedDates,data.series[2026].total.weeks.map(week=>week.id));
    view.handlers.afterprint();view.draw();assert.equal(n['chart-scroll'].scrollLeft,123);
  }
});

test('paper report respects hidden categories and uses explicit landscape page breaks',()=>{
  const view=screen();view.toggles[0].handlers.click();view.handlers.beforeprint();
  const nodes=walk(view.nodes['print-report']);
  assert.equal(nodes.filter(node=>node.attributes['data-series']==='housing').length,0);
  assert.equal(nodes.filter(node=>node.attributes['data-value-label']==='nonresidential').length,1);
  assert.match(html,/@page\{size:A4 landscape;margin:10mm\}/);
  assert.match(html,/#screen>:not\(#print-report\)\{display:none!important\}/);
  assert.match(html,/break-after:page/);
});

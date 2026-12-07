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
  class Element{
    constructor(){this.children=[];this.handlers={};this.attributes={};this.value='';this._text='';this.style={};this.hidden=false;}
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
  const document={getElementById:id=>nodes[id],createElement:()=>new Element(),createElementNS:()=>new Element(),
    querySelectorAll:selector=>selector==='[data-toggle-category]'?toggles:[],querySelector:()=>key};
  runInNewContext(script,{document,window:{addEventListener:(name,fn)=>{handlers[name]=fn;}},Intl,Date,
    requestAnimationFrame:()=>1,cancelAnimationFrame(){},ResizeObserver:class{observe(){}},console:{warn(){}},
  });
  return{nodes,toggles,update(next){const detail={payload:next,accepted:false};handlers['weekly-screen-data']({detail});return detail.accepted;}};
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

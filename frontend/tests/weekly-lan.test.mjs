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
function screen(data=payload(),width=1920,height=650){
  let pendingDraw=null;
  const timers=new Map();let timerId=0;
  class Element{
    constructor(tag='div'){this.tag=tag;this.children=[];this.handlers={};this.attributes={};this.value='';this._text='';this.style={setProperty(key,value){this[key]=value;}};this.hidden=false;this.clientWidth=width;this.clientHeight=height;this.scrollLeft=0;}
    set textContent(value){this._text=String(value);this.children=[];}
    get textContent(){return this._text+this.children.map(n=>n.textContent).join('');}
    replaceChildren(...children){this.children=children;this._text='';}
    appendChild(node){this.children.push(node);return node;}
    setAttribute(key,value){this.attributes[key]=String(value);}
    getAttribute(key){return this.attributes[key]??null;}
    addEventListener(name,fn){this.handlers[name]=fn;}
    showModal(){this.open=true;}
    close(){this.open=false;this.handlers.close?.();}
    getBoundingClientRect(){return{left:0,top:0,width:this.clientWidth,height:this.clientHeight};}
  }
  const nodes=Object.fromEntries([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  nodes['weekly-data'].textContent=JSON.stringify(data);
  const toggles=['housing','nonresidential'].map(id=>Object.assign(new Element(),{dataset:{toggleCategory:id}}));
  const handlers={},key=new Element();
  const document={getElementById:id=>nodes[id],createElement:tag=>tag==='canvas'?{getContext:()=>({font:'',measureText(text){const font=Number(/([\d.]+)px/.exec(this.font)?.[1]||14);return{width:String(text).length*font*.57};}})}:new Element(tag),createElementNS:(_,tag)=>new Element(tag),body:{classList:{contains:()=>true}},
    querySelectorAll:selector=>selector==='[data-toggle-category]'?toggles:[],querySelector:()=>key};
  runInNewContext(script,{document,window:{innerWidth:width,addEventListener:(name,fn)=>{handlers[name]=fn;}},Intl,Date,
    setTimeout:(fn,delay)=>{timers.set(++timerId,{fn,delay});return timerId;},clearTimeout:id=>timers.delete(id),
    requestAnimationFrame:fn=>{pendingDraw=fn;return 1;},cancelAnimationFrame(){pendingDraw=null;},ResizeObserver:class{observe(){}},console:{warn(){}},
  });
  function fire(delay){const [id,timer]=[...timers.entries()].find(([,timer])=>timer.delay===delay);timers.delete(id);timer.fn();}
  return{nodes,toggles,timers,rotate(){fire(60000);},draw(){const fn=pendingDraw;pendingDraw=null;fn?.();},update(next){const detail={payload:next,accepted:false};handlers['weekly-screen-data']({detail});return detail.accepted;}};
}

function withStructure(data){
  const amounts={total:300000,housing_total:240000,housing_objects:260000,mkd_total:220000,mkd_residential:160000,mop:60000,nonres_in_housing:20000,izhs:20000,other_housing:0,residential_area:180000,nonres_objects:40000,nonres_total:60000,offices:25000,social:15000,warehouses:0,industrial:0,hotels:0,parking:0,trade:0,transport:0,other:0};
  const weeks=data.series[2026].total.weeks;data.sourceDate=weeks.at(-1).end;
  for(const week of weeks){
    const monday=new Date(week.end+'T00:00:00Z');monday.setUTCDate(monday.getUTCDate()-(monday.getUTCDay()+6)%7);
    if(new Date(week.end+'T00:00:00Z').getUTCDay()===0&&week.end<data.sourceDate)monday.setUTCDate(monday.getUTCDate()+7);
    const previous=new Date(monday);previous.setUTCDate(previous.getUTCDate()-7);
    const closedEnd=new Date(monday);closedEnd.setUTCDate(closedEnd.getUTCDate()-1);
    const closed=weeks.find(other=>other.end===closedEnd.toISOString().slice(0,10));
    const growth=closed?.weekM2||0;
    const fraction=week.cumulativeM2/300000;
    week.structure={schemaVersion:2,available:true,year:2026,sourceDate:data.sourceDate,asOf:week.end,periodStart:previous.toISOString().slice(0,10),periodEnd:monday.toISOString().slice(0,10),renovationAvailable:true,notes:[],
      yearComparison:{status:'available',currentM2:week.cumulativeM2,previousM2:week.cumulativeM2/1.2,previousEnd:'2025'+week.end.slice(4),changePct:20},
      rows:Object.entries(amounts).map(([id,base])=>{const cumulativeM2=base*fraction,changeM2=base/300000*growth;return{id,label:id,cumulativeM2,changeM2,renovationM2:cumulativeM2/2,renovationChangeM2:changeM2/2};})};
  }
  data.structure=weeks.at(-1).structure;return data;
}

function withObjects(data,count=1){
  const records=[];
  for(const year of data.years)for(const [index,week] of data.series[year].total.weeks.entries())for(const group of ['housing','nonresidential'])for(let i=0;i<count;i++)records.push({
    id:year+'|'+week.id+'|'+group+'|'+i,year,week:week.id,date:week.start,group,type:group==='housing'?'Жилой дом':'Школа',subtype:group==='housing'?'МКД':'Социалка',
    name:'ЖК Пример '+i,description:'Описание <img src=x onerror=alert(1)>',address:'Улица, '+(i+1),okrug:'ЮАО',district:'Район',
    areaM2:data.series[year][group].weeks[index].weekM2/count,areaKnown:true,renovation:group==='housing',
    flats:group==='housing'?25:null,kindergarten:null,school:null,visits:null,beds:null,parking:null,rooms:null,apartments:null});
  data.objects={schemaVersion:1,records};return data;
}

test('third slide follows selected weeks, reconciles cards, opens safe details and changes the shared year',()=>{
  const data=payload();const old=payload(2,2025);data.years.push(2025);data.series[2025]=old.series[2025];withObjects(data);
  const view=screen(data),n=view.nodes;view.rotate();view.rotate();view.draw();
  assert.equal(n['slide-position'].textContent,'3 / 3');assert.equal(n['objects-total'].textContent,n['weekly-value'].textContent);
  assert.equal(n['objects-housing-total'].textContent,'160,00');assert.equal(n['objects-nonresidential-total'].textContent,'40,00');
  assert.equal(n['objects-housing-count'].textContent,'Объектов: 1');
  const card=n['objects-housing-list'].children[0];assert.equal(card.tag,'button');card.handlers.click();
  assert.equal(n['objects-detail'].open,true);assert.equal(view.timers.size,0);
  assert.ok(n['objects-detail-body'].textContent.includes('Описание <img src=x onerror=alert(1)>'));
  assert.ok(n['objects-detail-body'].textContent.includes('Улица, 1'));assert.ok(!n['objects-detail-body'].children.some(node=>node.tag==='img'));
  n['objects-detail-close'].handlers.click();assert.equal(n['objects-detail'].open,false);assert.equal([...view.timers.values()][0].delay,60000);
  n['objects-week-previous'].handlers.click();assert.equal(n.week.value,'0');assert.equal(n['objects-total'].textContent,'100,00');
  assert.equal(n['objects-week'].value,'0');assert.equal(n['month-from'].value,'1');
  n['objects-year'].value='2025';n['objects-year'].handlers.change();assert.equal(n.year.value,'2025');assert.equal(n['objects-year'].value,'2025');
  n['objects-latest'].handlers.click();assert.equal(n.year.value,'2026');assert.equal(n.week.value,'1');
});

test('all object cards fit at once without pagers or list timers and update atomically',()=>{
  const view=screen(withObjects(payload(),15)),n=view.nodes;view.rotate();view.rotate();view.draw();
  assert.equal(n['objects-housing-list'].getAttribute('data-columns'),'2');assert.equal(n['objects-housing-list'].children.length,15);assert.equal(n['objects-housing-page'],undefined);
  const rotation=[...view.timers.entries()].find(([,timer])=>timer.delay===60000)[0];
  assert.equal(view.timers.size,1);assert.ok(view.timers.has(rotation));
  n['slide-autoplay'].handlers.click();assert.equal(view.timers.size,0);
  const next=withObjects(payload(3),31);assert.equal(view.update(next),true);assert.equal(n['objects-total'].textContent,'300,00');assert.equal(n['weekly-value'].textContent,'300,00');
  assert.equal(n['objects-housing-list'].children.length,31);assert.equal(n['objects-nonresidential-list'].children.length,31);
  assert.equal(n['objects-slide'].hidden,false);assert.equal(view.timers.size,0);
  const invalid=structuredClone(next);invalid.objects.records.at(-1).areaM2++;
  assert.equal(view.update(invalid),false);assert.equal(n['objects-total'].textContent,'300,00');
});

test('dense lists reduce type size and keep every row within its own panel at several screen sizes',()=>{
  for(const width of [1024,1920,3840])for(const height of [350,650]){
    const sizes=[];
    for(const count of [6,15,44,120]){
      const view=screen(withObjects(payload(),count),width,height),scale=Math.max(1,Math.min(2,width/1920));
      for(const group of ['housing','nonresidential'])view.nodes['objects-'+group+'-list'].clientWidth=(width-126*scale)/2;
      view.rotate();view.rotate();view.draw();
      for(const group of ['housing','nonresidential']){
        const list=view.nodes['objects-'+group+'-list'],columns=Number(list.getAttribute('data-columns'));
        const match=/repeat\((\d+),([\d.]+)px\)/.exec(list.style.gridTemplateRows),rows=Number(match[1]),rowHeight=Number(match[2]);
        assert.equal(list.children.length,count);assert.equal(rows,Math.ceil(count/columns));assert.ok(rows*rowHeight<=height+.001);
        if(list.getAttribute('data-fit')==='compact')assert.ok(parseFloat(list.style['--registry-font'])*2.3+2*parseFloat(list.style['--registry-pad'])<=rowHeight+.001);
      }
      sizes.push(parseFloat(view.nodes['objects-housing-list'].style['--registry-font']));
      assert.equal(view.timers.size,1);
    }
    assert.ok(sizes.at(-1)<sizes[0]);
  }
});

test('three slides rotate once a minute, preserve weekly selections and support pause/manual navigation',()=>{
  const data=withStructure(payload());const view=screen(data),n=view.nodes;
  assert.equal(view.timers.size,1);assert.equal([...view.timers.values()][0].delay,60000);
  assert.equal(n['structure-total-value'].textContent,n['cumulative-value'].textContent);
  view.rotate();assert.equal(n['weekly-slide'].hidden,true);assert.equal(n['structure-slide'].hidden,false);
  assert.equal(n['slide-position'].textContent,'2 / 3');assert.equal(n['screen-title'].textContent,'Ввод недвижимости в Москве');
  assert.equal(n['structure-total-value'].textContent,'300,00');assert.equal(n['structure-total-unit'].textContent,'тыс. м²');
  assert.equal(n['structure-growth-value'].textContent,'+100,00');assert.equal(n['structure-growth-unit'].textContent,'тыс. м²');
  assert.equal(n['structure-yoy'].textContent,'+50,00');assert.equal(n['structure-yoy-unit'].textContent,'тыс. м²');assert.equal(n['structure-yoy'].getAttribute('data-direction'),'positive');
  assert.equal(n['structure-window'].textContent,'24.08–30.08.2026 · пн–вс');
  assert.equal(n['structure-growth-period'].textContent,'24.08–30.08.2026');
  assert.equal(n['structure-housing-rows'].children.length,8);assert.equal(n['structure-nonres-rows'].children.length,11);
  assert.equal(n['structure-housing-value'].textContent,'0,24');assert.equal(n['structure-nonres-value'].textContent,'0,06');
  assert.equal(n['structure-week'].value,'1');assert.equal(n['structure-year'].value,'2026');
  n['structure-week'].value='0';n['structure-week'].handlers.change();
  assert.equal(n.week.value,'0');assert.equal(n['objects-week'].value,'0');assert.equal(n['structure-total-value'].textContent,'100,00');
  assert.equal(n['structure-total-value'].textContent,n['cumulative-value'].textContent);assert.equal(n['slide-position'].textContent,'2 / 3');
  view.rotate();assert.equal(n['slide-position'].textContent,'3 / 3');assert.equal(n['objects-slide'].hidden,false);assert.equal(n['weekly-slide'].hidden,true);
  view.rotate();assert.equal(n['weekly-slide'].hidden,false);assert.equal(n['structure-slide'].hidden,true);assert.equal(n['objects-slide'].hidden,true);
  n['whole-year'].handlers.click();n.week.value='0';n.week.handlers.change();
  assert.equal(n['structure-total-value'].textContent,'100,00');assert.equal(n['structure-total-value'].textContent,n['cumulative-value'].textContent);
  assert.equal(n.week.value,'0');assert.equal(n['month-from'].value,'1');
  n['slide-autoplay'].handlers.click();assert.equal(view.timers.size,0);assert.equal(n['slide-autoplay'].getAttribute('aria-pressed'),'false');
  n['slide-next'].handlers.click();assert.equal(n['slide-position'].textContent,'2 / 3');assert.equal(view.timers.size,0);
  n['slide-autoplay'].handlers.click();assert.equal(view.timers.size,1);assert.equal([...view.timers.values()][0].delay,60000);
});

test('hourly refresh updates both slides atomically without resetting rotation, with missing renovation shown as unknown',()=>{
  const data=withStructure(payload());const view=screen(data),n=view.nodes;view.rotate();
  const timer=[...view.timers.keys()][0];
  const next=withStructure(payload(3));
  for(const week of next.series[2026].total.weeks){week.structure.renovationAvailable=false;for(const row of week.structure.rows){row.renovationM2=null;row.renovationChangeM2=null;}}
  assert.equal(view.update(next),true);assert.equal(n['structure-total-value'].textContent,'600,00');
  assert.equal(n['weekly-value'].textContent,'300,00');assert.equal(n['structure-yoy'].textContent,'+100,00');
  assert.equal(n['structure-slide'].hidden,false);assert.equal([...view.timers.keys()][0],timer);
  const renovation=n['structure-housing-rows'].children.find(row=>row.getAttribute('data-structure-row')==='housing_total-renovation');
  assert.equal(renovation.children[1].textContent,'—');assert.equal(renovation.children[2].textContent,'—');
  const invalid=structuredClone(next);invalid.structure.rows.find(row=>row.id==='total').cumulativeM2++;
  assert.equal(view.update(invalid),false);assert.equal(n['structure-total-value'].textContent,'600,00');assert.equal(n['weekly-value'].textContent,'300,00');
  const mismatch=structuredClone(next);
  for(const row of mismatch.structure.rows)row.cumulativeM2*=2;
  mismatch.structure.yearComparison.currentM2*=2;mismatch.structure.yearComparison.previousM2*=2;
  assert.equal(view.update(mismatch),false,'internally consistent structure must still match slide one');
  assert.equal(n['structure-total-value'].textContent,n['cumulative-value'].textContent);
});

test('daily data updates totals and follows the latest week without losing the month range or hidden category',()=>{
  const view=screen(),n=view.nodes;
  assert.equal(n['month-from'].value,'9');assert.equal(n['month-to'].value,'9');
  assert.equal(n['weekly-value'].textContent,'200,00');assert.equal(n['weekly-unit'].textContent,'тыс. м²');
  view.toggles[0].handlers.click();
  assert.equal(view.toggles[0].attributes['aria-pressed'],'false');
  const next=payload(3);next.collectedAt='2026-12-07T10:02:00+03:00';
  assert.equal(view.update(next),true);
  assert.equal(n['weekly-value'].textContent,'300,00');assert.equal(n['cumulative-value'].textContent,'600,00');
  assert.equal(n['week'].value,'2');assert.equal(n['month-from'].value,'9');
  assert.equal(view.toggles[0].attributes['aria-pressed'],'false');
  assert.equal(n['source-updated'],undefined);assert.equal(n['source-date'],undefined);
});

test('a manually selected historical week stays selected and invalid daily data is rejected',()=>{
  const view=screen(),n=view.nodes;
  n['whole-year'].handlers.click();n['week'].value='0';n['week'].handlers.change();
  assert.equal(view.update(payload(3)),true);
  assert.equal(n['weekly-value'].textContent,'100,00');assert.equal(n['week'].value,'0');assert.equal(n['month-from'].value,'1');
  const invalid=payload(3);invalid.series[2026].total.weeks[2].cumulativeM2=1;
  assert.equal(view.update(invalid),false);assert.equal(n['weekly-value'].textContent,'100,00');
});

test('only total-area cards remain, cumulative comes first, and units switch at one million',()=>{
  assert.ok(html.indexOf('<article class="metric cumulative"')<html.indexOf('<article class="metric weekly"'));
  assert.doesNotMatch(html,/<table|id="(?:weekly-housing-total|weekly-renovation-total|source-date)"/);
  for(const [factor,value,unit] of [[4.9,'980,00','тыс. м²'],[5,'1,00','млн м²'],[6.25,'1,25','млн м²'],[0,'0,00','тыс. м²']]){
    const data=payload();
    for(const series of Object.values(data.series[2026]))for(const week of series.weeks)for(const key of Object.keys(week))if(key.endsWith('M2'))week[key]*=factor;
    const view=screen(data);assert.equal(view.nodes['weekly-value'].textContent,value);assert.equal(view.nodes['weekly-unit'].textContent,unit);
  }
});

test('cumulative card shows an absolute YTD difference and percentage without the prior-year value',()=>{
  assert.doesNotMatch(html,/id="chart-period"/);
  for(const [previous,text,direction,pct] of [[100000,'+200,00 тыс. м²','positive','+200,0% к АППГ'],[500000,'-200,00 тыс. м²','negative','-40,0% к АППГ'],[300000,'0,00 тыс. м²','neutral','0,0% к АППГ'],[300000.001,'0,00 тыс. м²','neutral','0,0% к АППГ'],[2000000,'-1,70 млн м²','negative','-85,0% к АППГ'],[0,'+300,00 тыс. м²','positive','к АППГ · процент не рассчитывается при нулевой базе']]){
    const data=payload();data.series[2026].total.weeks[1].yearComparison={status:previous===0?'zero_base':'available',year:2025,previousEnd:'2025-09-06',previousM2:previous,changePct:previous?(300000/previous-1)*100:null};
    const view=screen(data);
    assert.equal(view.nodes['cumulative-yoy'].textContent,text);
    assert.equal(view.nodes['cumulative-yoy'].getAttribute('data-direction'),direction);
    assert.equal(view.nodes['cumulative-yoy-period'].textContent,pct);
    assert.equal(view.nodes['cumulative-yoy-period'].getAttribute('data-direction'),direction);
    assert.doesNotMatch(view.nodes['cumulative-yoy-period'].textContent,/тыс\. м²|млн м²/);
    assert.equal(view.nodes['cumulative-yoy-period'].getAttribute('title'),'Аналогичный период прошлого года: 01.01–06.09.2025');
    view.nodes['whole-year'].handlers.click();view.nodes.week.value='0';view.nodes.week.handlers.change();
    assert.equal(view.nodes['cumulative-yoy'].textContent,'—','stale difference survived week selection');
    assert.equal(view.nodes['cumulative-yoy'].getAttribute('data-direction'),'neutral');
    assert.equal(view.nodes['cumulative-yoy-period'].getAttribute('title'),'');
  }
  const data=payload();data.series[2026].total.weeks[1].yearComparison={status:'zero_base',year:2025,changePct:null};
  const view=screen(data);assert.equal(view.nodes['cumulative-yoy'].textContent,'—');
  assert.equal(view.nodes['cumulative-yoy-period'].textContent,'к АППГ · процент не рассчитывается при нулевой базе');
  const next=payload(3);next.series[2026].total.weeks[2].yearComparison={status:'available',year:2025,previousEnd:'2025-09-13',previousM2:123456,changePct:12.34};
  assert.equal(view.update(next),true);assert.equal(view.nodes['cumulative-yoy'].textContent,'+476,54 тыс. м²');
  assert.equal(view.nodes['cumulative-yoy'].getAttribute('data-direction'),'positive');
  assert.equal(view.nodes['cumulative-yoy-period'].textContent,'+12,3% к АППГ');
});

test('both summary screens show absolute and percentage changes and handle a known zero prior base',()=>{
  for(const [base,status,expected,direction,pct] of [[500000,'available','-200,00','negative','-40,0% к АППГ · 01.01–06.09.2025'],[300000,'available','0,00','neutral','0,0% к АППГ · 01.01–06.09.2025'],[0,'zero_base','+300,00','positive','Процент не рассчитывается при нулевой базе АППГ']]){
    const data=withStructure(payload()),comparison=data.structure.yearComparison;
    Object.assign(comparison,{previousM2:base,status,changePct:base?(300000/base-1)*100:null});
    data.series[2026].total.weeks[1].yearComparison=comparison;
    const view=screen(data),n=view.nodes;
    assert.equal(n['structure-yoy'].textContent,expected);assert.equal(n['structure-yoy-unit'].textContent,'тыс. м²');
    assert.equal(n['structure-yoy'].getAttribute('data-direction'),direction);
    assert.equal(n['cumulative-yoy'].textContent,expected+' тыс. м²');assert.equal(n['cumulative-yoy'].getAttribute('data-direction'),direction);
    assert.equal(n['structure-yoy-period'].textContent,pct);
  }
});

function fullYear(){
  const data=payload();data.sourceDate='2026-12-31';
  for(const [id,factor] of [['total',1],['housing',.8],['nonresidential',.2]]){
    let cumulative=0;
    data.series[2026][id].weeks=Array.from({length:53},(_,i)=>{
      const start=new Date(i===0?Date.UTC(2026,0,1):Date.UTC(2026,0,5+(i-1)*7));
      const end=new Date(i===0?Date.UTC(2026,0,4):Math.min(Date.UTC(2026,11,31),start.getTime()+6*86400000));
      const value=([0,2500,10000,500000,1200000][i%5])*factor;cumulative+=value;
      const week={id:`2026-W${i+1}`,week:i+1,weekYear:2026,start:start.toISOString().slice(0,10),end:end.toISOString().slice(0,10),weekM2:value,cumulativeM2:cumulative};
      if(id==='housing')for(const [field,multiplier] of [['living',.7],['renovation',.25],['renovationLiving',.175]]){week[field+'WeekM2']=value*multiplier;week[field+'CumulativeM2']=cumulative*multiplier;}
      return week;
    });
  }
  return data;
}

test('all selected weeks fit the viewport; segment badges and totals never overlap or inflate bars',()=>{
  for(const width of [320,1024,1366,1920,3840]){
    const view=screen(fullYear(),width,1000),n=view.nodes;n['whole-year'].handlers.click();view.draw();
    const chart=n.chart.children;
    assert.equal(n.chart.attributes.viewBox,`0 0 ${width} 1000`);
    assert.equal(n.chart.style.width,width+'px');assert.equal(n['chart-scroll'].scrollLeft,0);
    assert.equal(chart.filter(node=>node.attributes['data-week-date']).length,53);
    assert.equal(chart.filter(node=>node.attributes['data-week-number']).length,0);
    assert.equal(chart.filter(node=>node.attributes['data-value-label']).length,126);
    assert.equal(chart.filter(node=>node.attributes['data-category-label']).length,2);
    assert.equal(chart.filter(node=>node.attributes['data-category-arrow']).length,2);
    const labels=chart.filter(node=>node.attributes['data-value-label']);
    assert.ok([...labels,...chart.filter(node=>node.attributes['data-axis-value']!==undefined)].every(node=>!node.textContent.includes(',')),'chart values must be whole thousands');
    const boxes=labels.map(node=>{const font=Number(node.attributes['font-size']),w=node.textContent.length*font*.57;return{x:Number(node.attributes.x)-w/2,y:Number(node.attributes.y)-font*.8,width:w,height:font};});
    for(let i=0;i<boxes.length;i++){
      const a=boxes[i];assert.ok(a.x>=0&&a.x+a.width<=width&&a.y>=0&&a.y+a.height<=1000,'label outside viewport');
      for(const b of boxes.slice(i+1))assert.ok(!(a.x<b.x+b.width&&a.x+a.width>b.x&&a.y<b.y+b.height&&a.y+a.height>b.y),'number labels overlap');
    }
    const zero=chart.filter(node=>node.tag==='rect'&&node.attributes['data-column']==='2026-W1'&&node.attributes['data-series']);
    assert.ok(zero.every(node=>Number(node.attributes.height)===0),'zero area was enlarged to make space for a label');
    assert.ok(chart.some(node=>node.attributes['data-value-badge']));
  }
});

test('narrower month ranges enlarge labels and category toggles still hide matching plot values',()=>{
  const view=screen(fullYear()),n=view.nodes;n['whole-year'].handlers.click();view.draw();
  const small=Number(n.chart.children.find(node=>node.attributes['data-bar-label']).attributes['font-size']);
  n['month-from'].value='12';n['month-from'].handlers.change();view.draw();
  const large=Number(n.chart.children.find(node=>node.attributes['data-bar-label']).attributes['font-size']);assert.ok(large>small);
  view.toggles[0].handlers.click();view.draw();
  assert.equal(n.chart.children.filter(node=>node.attributes['data-series']==='housing'||node.attributes['data-value-label']==='housing').length,0);
  assert.equal(n.chart.children.filter(node=>node.attributes['data-category-label']).length,1);
});

test('zero values have no labels or badges and every nonzero badge exactly matches its segment colour',()=>{
  const view=screen(fullYear());view.nodes['whole-year'].handlers.click();view.draw();
  const nodes=view.nodes.chart.children;
  const badges=nodes.filter(node=>node.attributes['data-value-badge']);
  assert.ok(badges.length>0);
  for(const badge of badges){
    const id=badge.attributes['data-value-badge'],column=badge.attributes['data-column'];
    const segment=nodes.find(node=>node.tag==='rect'&&node.attributes['data-series']===id&&node.attributes['data-column']===column);
    assert.ok(Number(segment.attributes.height)>0,'zero-height segment has a badge');
    assert.equal(badge.attributes.fill,segment.attributes.fill);
  }
  for(const id of ['total','housing','nonresidential']){
    const zero=nodes.find(node=>node.attributes['data-value-label']===id&&node.attributes['data-column']==='2026-W1');
    assert.equal(zero,undefined);
    assert.equal(badges.filter(node=>node.attributes['data-value-badge']===id&&node.attributes['data-column']==='2026-W1').length,0);
  }
});

test('a zero housing component is omitted while its nonzero neighbour and total remain labelled',()=>{
  const data=payload();data.series[2026].housing.weeks[0].weekM2=0;data.series[2026].nonresidential.weeks[0].weekM2=100000;
  for(const [id,series] of Object.entries(data.series[2026])){
    let sum=0;for(const week of series.weeks){sum+=week.weekM2;week.cumulativeM2=sum;
      if(id==='housing')for(const [field,factor] of [['living',.7],['renovation',.25],['renovationLiving',.175]]){week[field+'WeekM2']=week.weekM2*factor;week[field+'CumulativeM2']=sum*factor;}
    }
  }
  const view=screen(data);view.nodes['whole-year'].handlers.click();view.draw();const nodes=view.nodes.chart.children;
  const values=nodes.filter(node=>node.attributes['data-column']==='2026-W35'&&node.attributes['data-value-label']);
  assert.deepEqual(values.map(node=>node.attributes['data-value-label']).sort(),['nonresidential','total']);
  const arrow=nodes.find(node=>node.attributes['data-category-arrow']==='housing');assert.equal(arrow.attributes['data-column'],'2026-W36');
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

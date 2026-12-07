import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import test from 'node:test';

const script=readFileSync(new URL('../../docker/weekly-screen-refresh.js',import.meta.url),'utf8');
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function client(now,initialSlot='2026-12-07T06:00:00+03:00'){
  const state={now,slot:'2026-12-07T07:00:00+03:00',accepted:true,requests:[],data:[],timers:new Map(),handlers:{},clockError:false,htmlError:false};
  let id=0;
  const initial={textContent:JSON.stringify({slot:initialSlot})};
  const document={hidden:false,getElementById:()=>initial,addEventListener:(name,fn)=>{state.handlers[name]=fn;}};
  const window={addEventListener:(name,fn)=>{state.handlers[name]=fn;},dispatchEvent:event=>{state.data.push(event.detail.payload);event.detail.accepted=state.accepted;}};
  runInNewContext(script,{document,window,location:{protocol:'http:'},AbortController,Date,JSON,performance:{now:()=>0},
    console:{warn(){}},CustomEvent:class{constructor(type,options){this.type=type;this.detail=options.detail;}},
    DOMParser:class{parseFromString(){return{getElementById:name=>({textContent:JSON.stringify(name==='screen-publication'?{slot:state.slot}:{sourceDate:state.slot.slice(0,10)})})};}},
    setTimeout(fn,delay){const timer=++id;state.timers.set(timer,{fn,delay});return timer;},
    clearTimeout(timer){state.timers.delete(timer);},
    async fetch(url){state.requests.push(url);if(state.clockError&&url==='/clock.json')throw new Error('offline');if(state.htmlError&&url==='/index.html')throw new Error('unavailable');return{ok:true,json:async()=>({now:state.now}),text:async()=>'<html></html>'};},
  });
  state.fire=async()=>{const timers=[...state.timers.values()];assert.equal(timers.length,1);state.timers.clear();timers[0].fn();await flush();};
  state.next=()=>{assert.equal(state.timers.size,1);return [...state.timers.values()][0].delay;};
  state.initial=initial;
  return state;
}

test('uses server hour boundaries and updates once every hour',async()=>{
  const state=client('2026-12-07T06:30:00+03:00');await flush();
  assert.deepEqual(state.requests,['/clock.json']);assert.equal(state.next(),30*60000);
  state.now='2026-12-07T07:00:00+03:00';await state.fire();
  assert.deepEqual(state.requests,['/clock.json','/clock.json','/index.html']);
  assert.equal(state.data.length,1);assert.equal(JSON.parse(state.initial.textContent).slot,'2026-12-07T07:00:00+03:00');
  assert.equal(state.next(),60*60000);
  state.now='2026-12-07T08:00:00+03:00';state.slot='2026-12-07T08:00:00+03:00';await state.fire();
  assert.equal(state.data.length,2);assert.equal(state.next(),60*60000);
});

test('waits for the hourly download/build in a bounded window, keeping old data meanwhile',async()=>{
  const state=client('2026-12-07T07:00:00+03:00');state.slot='2026-12-07T06:00:00+03:00';await flush();
  assert.equal(state.data.length,0);assert.equal(state.next(),30000);
  state.now='2026-12-07T07:01:00+03:00';state.slot='2026-12-07T07:00:00+03:00';await state.fire();
  assert.equal(state.data.length,1);assert.equal(state.next(),59*60000);
});

test('after a failed hourly job stops retries and never substitutes an unaccepted payload',async()=>{
  const state=client('2026-12-07T07:20:01+03:00');state.accepted=false;await flush();
  assert.equal(JSON.parse(state.initial.textContent).slot,'2026-12-07T06:00:00+03:00');
  assert.equal(state.next(),(60*60-20*60-1)*1000);
});

test('midnight and catch-up on wake use server timezone rather than PC timezone',async()=>{
  const state=client('2026-12-07T23:59:00-05:00','2026-12-07T23:00:00-05:00');await flush();
  assert.deepEqual(state.requests,['/clock.json']);assert.equal(state.next(),60000);
  state.now='2026-12-08T00:00:00-05:00';state.slot='2026-12-08T00:00:00-05:00';await state.fire();
  assert.equal(state.data.length,1);assert.equal(state.next(),60*60000);
  state.now='2026-12-08T03:40:00-05:00';state.slot='2026-12-08T03:00:00-05:00';state.handlers.visibilitychange();await flush();
  assert.equal(state.data.length,2);assert.equal(state.next(),20*60000);
});

test('an offline clock has only three short retries; no endless network loop',async()=>{
  const state=client('2026-12-07T07:00:00+03:00');state.clockError=true;await flush();
  // First request may already have succeeded; all following clocks fail.
  for(let i=0;i<5;i++)await state.fire();
  assert.equal(state.next(),60*60000);
});

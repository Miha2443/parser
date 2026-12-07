/* Hourly LAN screen refresh. The clock comes from the server, not the PC. */
(() => {
  'use strict';
  const HOUR=3600000, RETRY=30000, WINDOW=20*60000;
  const initial=document.getElementById('screen-publication');
  if(!initial||!/^https?:$/.test(location.protocol))return;
  let publication=JSON.parse(initial.textContent),timer=0,running=false,clockFailures=0;

  function schedule(delay){clearTimeout(timer);timer=setTimeout(sync,Math.max(1000,delay));}
  async function get(url,kind){
    const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),15000);
    try{
      const response=await fetch(url,{cache:'no-store',credentials:'omit',signal:controller.signal});
      if(!response.ok)throw new Error('HTTP '+response.status);
      return kind==='json'?await response.json():await response.text();
    }finally{clearTimeout(timeout);}
  }
  function serverHour(clock){
    const offset=/([+-]\d{2}:\d{2})$/.exec(clock.now);
    if(!offset||!Number.isFinite(Date.parse(clock.now)))throw new Error('Invalid server clock');
    const hour=Date.parse(clock.now.slice(0,13)+':00:00'+offset[1]);
    return{now:Date.parse(clock.now),hour};
  }
  async function sync(){
    if(running)return;
    running=true;clearTimeout(timer);
    try{
      const clock=serverHour(await get('/clock.json','json'));
      const readAt=performance.now();
      clockFailures=0;
      const next=clock.hour+HOUR;
      if(!(Date.parse(publication.slot)>=clock.hour)){
        try{
          const html=await get('/index.html','text');
          const page=new DOMParser().parseFromString(html,'text/html');
          const metadata=JSON.parse(page.getElementById('screen-publication').textContent);
          const payload=JSON.parse(page.getElementById('weekly-data').textContent);
          const slot=Date.parse(metadata.slot);
          if(!Number.isFinite(slot)||slot<clock.hour||slot>clock.hour+HOUR)throw new Error('Hourly publication is not ready');
          const detail={payload,accepted:false};
          window.dispatchEvent(new CustomEvent('weekly-screen-data',{detail}));
          if(!detail.accepted)throw new Error('Screen rejected new data');
          publication=metadata;initial.textContent=JSON.stringify(metadata);
        }catch(error){
          console.warn('Weekly screen kept previous data:',error.message);
          // Wait briefly for the current hourly download/build, then retain
          // the last complete screen until the next scheduled hour.
          if(clock.now<clock.hour+WINDOW){schedule(RETRY);return;}
        }
      }
      schedule(next-clock.now-(performance.now()-readAt));
    }catch(error){
      console.warn('Weekly screen clock unavailable:',error.message);
      schedule(++clockFailures<=3?RETRY:HOUR);
    }finally{running=false;}
  }
  // Catch up after a sleeping screen wakes; preserve the chosen filters.
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)sync();});
  window.addEventListener('pageshow',event=>{if(event.persisted)sync();});
  sync();
})();

/* Daily LAN screen refresh. The clock comes from the server, not the PC. */
(() => {
  'use strict';
  const DAY=86400000, RETRY=30000, WINDOW=15*60000;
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
  function serverDay(clock){
    const offset=/([+-]\d{2}:\d{2})$/.exec(clock.now);
    if(!offset||!Number.isFinite(Date.parse(clock.now)))throw new Error('Invalid server clock');
    const day=clock.now.slice(0,10),morning=Date.parse(day+'T07:00:00'+offset[1]);
    return{day,now:Date.parse(clock.now),morning};
  }
  async function sync(){
    if(running)return;
    running=true;clearTimeout(timer);
    try{
      const clock=serverDay(await get('/clock.json','json'));
      const readAt=performance.now();
      clockFailures=0;
      const next=clock.now<clock.morning?clock.morning:clock.morning+DAY;
      if(clock.now>=clock.morning&&publication.day<clock.day){
        try{
          const html=await get('/index.html','text');
          const page=new DOMParser().parseFromString(html,'text/html');
          const metadata=JSON.parse(page.getElementById('screen-publication').textContent);
          const payload=JSON.parse(page.getElementById('weekly-data').textContent);
          if(metadata.day!==clock.day)throw new Error('Daily publication is not ready');
          const detail={payload,accepted:false};
          window.dispatchEvent(new CustomEvent('weekly-screen-data',{detail}));
          if(!detail.accepted)throw new Error('Screen rejected new data');
          publication=metadata;initial.textContent=JSON.stringify(metadata);
        }catch(error){
          console.warn('Weekly screen kept previous data:',error.message);
          // Only a short completion window after the 07:00 job. No background
          // five-minute polling throughout the day, and no midnight refresh.
          if(clock.now<clock.morning+WINDOW){schedule(RETRY);return;}
        }
      }
      schedule(next-clock.now-(performance.now()-readAt));
    }catch(error){
      console.warn('Weekly screen clock unavailable:',error.message);
      schedule(++clockFailures<=3?RETRY:DAY);
    }finally{running=false;}
  }
  // Catch up after a sleeping screen wakes; preserve the chosen filters.
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)sync();});
  window.addEventListener('pageshow',event=>{if(event.persisted)sync();});
  sync();
})();

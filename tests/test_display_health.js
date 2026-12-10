// Run: node tests/test_display_health.js
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
function harness() {
  let now=100000, recoveries=0, ticks=0, frame=null;
  const intervals=[], events={}, docEvents={}, reports=[];
  const face={dataset:{value:'10:00'}};
  const context={console, AbortController, Map, Set, Math, JSON,
    Date:class extends Date { static now(){return now;} }, performance:{now:()=>now},
    document:{visibilityState:'visible',querySelector:()=>face,addEventListener:(key,fn)=>{docEvents[key]=fn;}},
    window:{isSecureContext:true,addEventListener:(key,fn)=>{events[key]=fn;}},
    navigator:{wakeLock:{}},
    setInterval:(fn,ms)=>{intervals.push({fn,ms});return intervals.length;},
    setTimeout:()=>1,clearTimeout:()=>{},
    requestAnimationFrame:fn=>{frame=fn;return 1;},
    fetch:async(url,options)=>{reports.push(JSON.parse(options.body));return {ok:true};},
    clock:()=>{ticks++;},
    recoverDashboard:()=>{recoveries++;context.clock();face.dataset.value='10:00';},
    timeParts:()=>({hour:'10',minute:'00'}), serverNow:()=>new Date(),
    wakeLock:null
  };
  vm.createContext(context);
  const source=fs.readFileSync('static/display-health.js','utf8');
  vm.runInContext(source,context);
  return {context,intervals,events,docEvents,reports,face,
    advance(ms){now+=ms;},frame(){if(frame){const f=frame;frame=null;f();}},
    recoveries:()=>recoveries,ticks:()=>ticks};
}
async function settle(){await Promise.resolve();await Promise.resolve();await Promise.resolve();}
async function main(){
  const h=harness();await settle();
  const check=h.intervals.find(i=>i.ms===5000);
  assert.ok(check,'independent 5-second watchdog must be installed');
  h.advance(20000);check.fn();await settle();
  assert.equal(h.recoveries(),1,'missed ticks must recover without focus/app switching');
  assert.ok(h.reports.some(r=>r.event==='recovered'),'successful recovery must be recorded');
  h.advance(20000);check.fn();await settle();
  assert.equal(h.recoveries(),1,'recovery must be rate limited');
  const healthy=harness();await settle();
  for(let i=0;i<8;i++){healthy.advance(5000);healthy.context.clock();healthy.frame();healthy.intervals.find(i=>i.ms===5000).fn();await settle();}
  assert.equal(healthy.recoveries(),0,'healthy clock must not be reset');
  const hidden=harness();await settle();hidden.context.document.visibilityState='hidden';
  hidden.advance(120000);hidden.intervals.find(i=>i.ms===5000).fn();await settle();
  assert.equal(hidden.recoveries(),0,'hidden pages must never trigger recovery');
  const mismatch=harness();await settle();mismatch.face.dataset.value='9:59';
  mismatch.context.clock();mismatch.intervals.find(i=>i.ms===5000).fn();await settle();
  assert.equal(mismatch.recoveries(),0,'a minute-boundary tick race must not reset healthy UI');
  mismatch.advance(5000);mismatch.context.clock();mismatch.frame();mismatch.intervals.find(i=>i.ms===5000).fn();await settle();
  assert.equal(mismatch.recoveries(),1,'persistently stale digits must recover even when tick callback runs');
  const failed=harness();await settle();failed.context.recoverDashboard=()=>{throw Error('private error detail');};
  failed.advance(20000);assert.doesNotThrow(()=>failed.intervals.find(i=>i.ms===5000).fn());await settle();
  assert.ok(failed.reports.some(r=>r.event==='recovery-failed'));
  assert.ok(failed.reports.every(r=>!JSON.stringify(r).includes('private error detail')),'telemetry must not include exception contents');
  const silent=harness();await settle();silent.context.recoverDashboard=()=>{};
  silent.advance(20000);silent.intervals.find(i=>i.ms===5000).fn();await settle();
  assert.ok(silent.reports.some(r=>r.event==='recovery-failed'),'a no-op recovery must not be reported as success');
  const lifecycle=harness();await settle();lifecycle.context.document.visibilityState='hidden';lifecycle.docEvents.visibilitychange();await settle();
  assert.equal(lifecycle.reports.at(-1).event,'hidden');
  console.log('Display watchdog: stall recovery, cooldown, healthy/hidden safety, stale digits, failure isolation, lifecycle telemetry PASS');
}
main().catch(e=>{console.error(e);process.exitCode=1;});

import {useCallback,useEffect,useRef,useState} from 'react';

const TERMINAL=new Set(['COMPLETED','ABANDONED']);

// One observation lane across the shell's two hooks (active pointer + plan snapshot):
// observation HTTP requests are serialized so at most one is in flight at any moment.
// A request arriving while another is in flight waits behind it (never dropped — dropping
// would stall the poll loop — and never overlaps it).
let observationChain=Promise.resolve();
function observeOnce(fn){
  const run=observationChain.then(fn,fn);
  observationChain=run.then(()=>undefined,()=>undefined);
  return run;
}

export function isTerminal(status){return TERMINAL.has(status)}

/** Poll one plan by ID with a single in-flight request and a stable timer.
 *
 * Why by ID and not ``/active``: the active pointer is cleared the instant a plan reaches a
 * terminal state, so polling it would miss the last bond.  Requests are never overlapping:
 * the next timer is scheduled only after the previous response settles, a manual refresh
 * joins the in-flight request instead of starting a second one, and a terminal snapshot
 * stops polling (late responses are dropped by sequence + plan id).
 *
 * Callbacks are read through refs so a re-render never restarts the observer or creates
 * a second timer/subscription.
 */
export function useImportPlan({adapter,planId,onTerminal,enabled=true,interval=1000}){
  const [plan,setPlan]=useState(null);
  const [error,setError]=useState('');
  const [offline,setOffline]=useState(false);
  const [loading,setLoading]=useState(false);
  const seq=useRef(0);
  const timer=useRef(null);
  const inFlight=useRef(null);
  const planIdRef=useRef(planId);
  const activeRef=useRef(false);
  const adapterRef=useRef(adapter);
  const onTerminalRef=useRef(onTerminal);
  const intervalRef=useRef(interval);
  const terminalSeen=useRef('');
  const stopped=useRef(true);

  adapterRef.current=adapter;
  onTerminalRef.current=onTerminal;
  intervalRef.current=interval;
  planIdRef.current=planId;

  const clearTimer=useCallback(()=>{if(timer.current){clearTimeout(timer.current);timer.current=null}},[]);

  const tick=useCallback(id=>{
    if(!id||!activeRef.current)return Promise.resolve(null);
    if(inFlight.current)return inFlight.current;
    clearTimer();
    const current=++seq.current;
    stopped.current=false;
    setLoading(true);
    const request=(async()=>{
      try{
        const value=await observeOnce(()=>adapterRef.current.getImportPlan(id));
        if(current!==seq.current||!activeRef.current||planIdRef.current!==id)return null;
        setPlan(value);
        setError('');
        if(TERMINAL.has(value.status)){
          stopped.current=true;
          clearTimer();
          const key=`${id}:${value.status}`;
          if(terminalSeen.current!==key){
            terminalSeen.current=key;
            onTerminalRef.current?.(value);
          }
          return value;
        }
        if(activeRef.current&&planIdRef.current===id){
          timer.current=setTimeout(()=>{inFlight.current=null;tick(id)},intervalRef.current);
        }
        return value;
      }catch(reason){
        if(current!==seq.current||!activeRef.current||planIdRef.current!==id)return null;
        // A dropped connection keeps the last snapshot; it does not invent a status.
        setError(reason.message||'进度读取失败');
        if(activeRef.current&&planIdRef.current===id){
          timer.current=setTimeout(()=>{inFlight.current=null;tick(id)},intervalRef.current);
        }
        return null;
      }finally{
        if(current===seq.current)setLoading(false);
        inFlight.current=null;
      }
    })();
    inFlight.current=request;
    return request;
  },[clearTimer]);

  useEffect(()=>{
    seq.current+=1;
    clearTimer();
    const previous=inFlight.current;
    inFlight.current=null;
    setPlan(null);setError('');setLoading(false);
    terminalSeen.current='';
    if(!enabled||!planId){activeRef.current=false;return undefined}
    activeRef.current=true;
    stopped.current=false;
    tick(planId);
    return ()=>{
      activeRef.current=false;
      stopped.current=true;
      seq.current+=1;
      clearTimer();
      // Do not abort the adapter call (it has no signal contract); the sequence guard
      // makes its late response a no-op.
      void previous;
    };
  },[enabled,planId,tick,clearTimer]);

  // Manual refresh joins an in-flight request rather than starting a second one.
  const refresh=useCallback(()=>{
    if(!planIdRef.current)return Promise.resolve(null);
    clearTimer();
    if(inFlight.current)return inFlight.current;
    return tick(planIdRef.current);
  },[tick,clearTimer]);

  const stop=useCallback(()=>{clearTimer()},[clearTimer]);
  return {plan,error,offline,refresh,stop,loading};
}

/** Poll the single open plan (DRAFT included) for the cross-page banner.
 *
 * At most one request in flight at any moment; a manual refresh joins the active
 * request; the interval timer is started once per enabled lifecycle and never doubled by
 * re-renders.  ``checked`` flips only after a completed read so the UI can gate creation.
 */
export function useActivePlan({adapter,enabled=true,interval=3000}){
  const [active,setActive]=useState(null);
  const [error,setError]=useState('');
  const [checked,setChecked]=useState(false);
  const seq=useRef(0);
  const inFlight=useRef(null);
  const adapterRef=useRef(adapter);
  const enabledRef=useRef(enabled);
  const intervalRef=useRef(interval);
  const alive=useRef(true);
  adapterRef.current=adapter;
  enabledRef.current=enabled;
  intervalRef.current=interval;

  const refresh=useCallback(()=>{
    if(!enabledRef.current)return Promise.resolve(null);
    if(inFlight.current)return inFlight.current;
    const current=++seq.current;
    const request=(async()=>{
      try{
        const value=await observeOnce(()=>adapterRef.current.getActiveImportPlan());
        if(current!==seq.current||!alive.current)return null;
        setActive(value||null);setError('');setChecked(true);
        return value||null;
      }catch(reason){
        if(current===seq.current&&alive.current){setError(reason.message||'方案状态读取失败');setChecked(true)}
        return null;
      }finally{inFlight.current=null}
    })();
    inFlight.current=request;
    return request;
  },[]);

  useEffect(()=>{
    alive.current=true;
    if(!enabled){seq.current+=1;return undefined}
    // First poll; the timer only fills in while no request is in flight (refresh checks).
    refresh();
    const timer=setInterval(()=>{if(!inFlight.current)refresh()},intervalRef.current);
    return ()=>{alive.current=false;clearInterval(timer);seq.current+=1};
  },[enabled,refresh]);

  return {active,error,refresh,setActive,checked};
}

import {dateAt,time} from './calculation.js';

export function chartDates(start,end,items,closedCalendar={}) {
  const markets=new Set(items.map(item=>item.kind==='curve'?'IB':item.market||(item.code||item.id)?.split('.').at(-1)).filter(Boolean));
  const closed=[...markets].map(market=>new Set(closedCalendar[market]||[]));
  const days=[];
  for(let day=time(start);day<=time(end);day++) {
    const date=dateAt(day);
    if(!closed.length||!closed.every(calendar=>calendar.has(date))) days.push(date);
  }
  return days;
}

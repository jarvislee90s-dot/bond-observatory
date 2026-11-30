import {finite,time} from './calculation.js';
function exited(object,date) {
  return (!object.exitKnownAt||object.exitKnownAt<=date)&&
    (object.exitDate&&date>=object.exitDate||object.exitBy&&date>object.exitBy);
}
export function exerciseBalanceStatus(object,date) {
  const evidence=object.postExerciseBalance;
  if(!evidence||date<=evidence.exerciseDate) return null;
  const {days,firstPositiveDate}=evidence;
  const assessed=days.filter(([day])=>day<=date);
  if(assessed.length===5&&assessed.every(([,status])=>status==='zero_confirmed')&&
     !(firstPositiveDate&&firstPositiveDate<=date)) return 'suspected_exit';
  if(firstPositiveDate&&firstPositiveDate<=date) return 'positive';
  return 'unknown';
}
function applicablePortions(object,date) {
  const terms=object.termPortions;
  return terms?.validFrom<=date&&terms.knownAt<=date?terms.portions:[];
}
export function applicableDeadline(object,date,portionId) {
  const start=object.interestStart||object.activeFrom||object.issueDate;
  if(!start||date<start||exited(object,date)) return null;
  const portions=applicablePortions(object,date);
  if(portions.length) {
    const eligible=portionId?portions.filter(portion=>portion.id===portionId):portions;
    const dates=[...new Set(eligible.map(portion=>portion.deadline))];
    return dates.length===1&&dates[0]>=date?dates[0]:null;
  }
  const balanceStatus=exerciseBalanceStatus(object,date);
  if(balanceStatus==='suspected_exit') return null;
  if (object.referenceDate) {
    if (object.maturityConflict && date>=object.maturityConflict.uncertainFrom && date<=object.maturityConflict.uncertainThrough) return null;
    let deadline=object.referenceDate;
    const historical=(object.historicalTerms||[]).filter(t=>t.validFrom&&t.validFrom<=date&&t.knownAt&&t.knownAt<=date&&(!t.validTo||date<=t.validTo));
    const revised=historical.filter(t=>t.maturityDate).at(-1);
    if(revised && object.maturityConflict) deadline=revised.maturityDate;
    if (deadline<date) {
      const active=balanceStatus==='positive'||(object.activeThrough&&object.activeThrough>=date)||
        object.activeEvidenceDate===date||(object.activeAfterExerciseDates||[]).includes(date);
      if (!active) return null;
      const term=historical.at(-1)||{};
      deadline=term.nextExerciseDate || object.nextExerciseDate ||
        ((term.noFurtherOptions===true || object.noFurtherOptions===true) ? (term.referenceDate||term.maturityDate||object.maturityDate) : null);
    }
    return deadline && finite(time(deadline)) && deadline>=date ? deadline : null;
  }
  const terms=object.terms || [];
  const applicable=terms.filter(t=>t.validFrom<=date&&(!t.validTo||t.validTo>=date)&&t.knownAt&&t.knownAt<=date&&t.verified===true);
  if (applicable.length!==1) return null;
  const term=applicable[0];
  const maturity=term.exerciseDate&&term.exerciseDate<date?
    term.nextExerciseDate||(term.noFurtherOptions===true?term.maturityDate:null):term.exerciseDate||term.maturityDate;
  return maturity && finite(time(maturity)) && maturity>=date ? maturity : null;
}
export function remainingAt(object,date) {
  const deadline=applicableDeadline(object,date);
  return deadline ? (time(deadline)-time(date))/365.25 : null;
}
export function formatRemaining(object,date) {
  const deadline=applicableDeadline(object,date);
  return deadline?formatDeadline(deadline,date):'期限待核';
}
function formatDeadline(deadline,date) {
  const days=Math.round((time(deadline)-time(date)));
  const years=Number(deadline.slice(0,4))-Number(date.slice(0,4));
  if (years>=1 && deadline.slice(4)===date.slice(4)) return `${years}Y`;
  const anniversary=`${Number(date.slice(0,4))+1}${date.slice(4)}`;
  return deadline<anniversary ? `${days}D` : `${(days/365.25).toFixed(2)}Y`;
}
export function remainingLabel(object,date,portionId) {
  const start=object.interestStart||object.activeFrom||object.issueDate;
  if(start&&date<start) return '尚未起息';
  if(exited(object,date)) return '已退出';
  const deadline=applicableDeadline(object,date,portionId);
  if(deadline) return `剩余期限 ${formatDeadline(deadline,date)}`;
  const portions=applicablePortions(object,date);
  if(portions.length) {
    const relevant=portionId?portions.filter(portion=>portion.id===portionId):portions;
    if(relevant.length) return `${portionId?'':'多口径 '}${relevant.map(portion=>portion.label+' '+(portion.deadline<date?'已过兑付日':formatDeadline(portion.deadline,date))).join(' / ')}`;
  }
  const status=exerciseBalanceStatus(object,date);
  if(status==='suspected_exit') return '疑似已退出 · 待核';
  if(status==='positive') return '行权后曾有余额 · 期限待核';
  if(status==='unknown') return '存续待核 · 期限待核';
  return '期限待核';
}
export function matches(object, filters) {
  const text=[object.name,object.code,object.issuer].filter(Boolean).join(' ').toLowerCase();
  if (!text.includes((filters.search||'').trim().toLowerCase())) return false;
  for (const field of ['issuer','category','type','issueYear','role','coverage']) {
    if (filters[field] && String(object[field]??'')!==filters[field]) return false;
  }
  if (filters.wave&&!object.waves?.includes(filters.wave)) return false;
  if (filters.tenorDate) {
    const remaining=remainingAt(object,filters.tenorDate);
    if (remaining===null || remaining<filters.min || remaining>filters.max) return false;
  }
  return true;
}





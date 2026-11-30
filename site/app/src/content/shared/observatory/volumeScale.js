export function volumeLaneMax(rows,{ma5,ma10}={}) {
  return rows.reduce((max,row)=>Math.max(max,row.value??0,ma5?row.ma5??0:0,ma10?row.ma10??0:0),0);
}

export function volumePosition(value,max) {
  return max>0?value/max:0;
}

export function buildReadoutIndex(lanes){
  const index=new Map();
  for(const lane of lanes||[]){const rows=new Map();for(const row of lane.rows||[])if(!rows.has(row.date))rows.set(row.date,row);index.set(lane.id,rows)}
  return index;
}

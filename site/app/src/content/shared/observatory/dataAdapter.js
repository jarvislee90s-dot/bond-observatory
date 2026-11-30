// Task11 supplies the same catalog and result contract through a versioned loader.
export function snapshotAdapter(reviewedRows,preview={catalog:[],curves:[]}) {
  return {
    catalog:[...preview.catalog,...preview.curves],
    families:[...new Set(preview.curves.map(curve=>curve.family))],
    async loadSelection({ids}) {
      const selected=new Set(ids);
      const legacy=reviewedRows('series').filter(row=>{
        const window=preview.windows[row.code];
        return selected.has(row.code)&&(!window||row.date<window[0]||row.date>window[1]);
      });
      const observations=[
        ...preview.observations.filter(row=>selected.has(row.id)),
        ...legacy.map(row=>({
          id:row.code,date:row.date,kind:row.kind==='valuation'?'valuation':'dailySummary',
          price:row.priceFlag?null:row.price,
          basis:row.kind==='valuation'?'快照 · '+(row.source||'独立估值'):'快照 · '+(row.source||'成交日汇总'),
          source:row,
        })),
      ];
      const quantities=preview.quantities.filter(row=>selected.has(row.id));
      return {observations,quantities,calendar:preview.calendar,curveNodes:preview.curveNodes,
        sourceRows:[...observations.map(row=>({代码:row.id,日期:row.date,口径:row.basis,...row.source})),
          ...quantities.flatMap(row=>row.sourceRefs.map(source=>({代码:row.id,日期:row.date,口径:'量能',...source}))),
          ...preview.curveNodes.map(row=>({曲线:row.family,日期:row.date,期限:row.tenor,收益率:row.value,...row.source}))]};
    },
    preview:true,
  };
}

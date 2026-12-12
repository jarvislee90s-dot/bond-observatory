import {assertObservatoryAdapter} from './observatoryAdapter.js';

const emptyFacets=()=>({markets:[],categories:[],bondTypes:[]});
const emptySelection=()=>({observations:[],quantities:[],curveNodes:[],curveTenors:{},calendar:{},closedCalendar:{},sourceRows:[],coverageAlerts:{approxOutstanding:[],missingWindInterbank:[]},selectedItems:[]});

/** Phase-one public build: structurally read-only and free of local-service imports. */
export const cloudPlaceholderAdapter=assertObservatoryAdapter({
  async getMeta(){return {defaultIds:[],defaultItems:[],calendarBounds:{first:'',last:''},observationBounds:{first:'',last:''},curveFamilies:[],curveTenors:{},curveCoverage:{},curveItems:[],facets:emptyFacets()};},
  async queryBasket(){return {total:0,page:1,page_size:50,items:[],facets:emptyFacets()};},
  async listIssuers(){return [];},
  async getSelection(){return emptySelection();},
  async getTradesPage(params={}){return {total:0,page:params.page||1,page_size:params.pageSize||100,items:[]};},
});

export default cloudPlaceholderAdapter;

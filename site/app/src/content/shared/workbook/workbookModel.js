// Read-only workbook model: one bond, six fixed worksheets, Chinese labels with
// units plus the original field names. Pure functions so node --test can cover
// them without a DOM.

export const DETAIL_PAGE_SIZE = 100;
export const DIRECTORY_PAGE_SIZE = 50;

const numeric = (field, label, unit) => ({field, label, unit, kind: 'number'});
const text = (field, label) => ({field, label, kind: 'text'});
const date = (field, label) => ({field, label, kind: 'date'});

export const BOND_COLUMNS = [
  text('bond_code', '券码'),
  text('short_name', '简称'),
  text('issuer', '发行人'),
  text('market', '市场'),
  text('category', '类别'),
  text('bond_type', '品种'),
  text('issue_method', '发行方式'),
  date('issue_date', '发行日'),
  date('interest_start', '起息日'),
  date('first_exercise_date', '行权日'),
  date('maturity_date', '到期日'),
  numeric('issue_size_wan', '发行规模', '万元'),
  text('term_structure', '期限结构'),
  {field: 'callable_flag', label: '含权', kind: 'boolean'},
  {field: 'perpetual_flag', label: '永续', kind: 'boolean'},
  {field: 'cashflow_flag', label: '分期还本', kind: 'boolean'},
  {field: 'historical_terms_json', label: '历史条款', kind: 'json'},
  {field: 'waves_json', label: '分期还本计划', kind: 'json'},
  {field: 'extra_json', label: '附加信息', kind: 'json'},
  date('updated_at', '更新时间'),
];

export const TABLE_COLUMNS = {
  bonds: BOND_COLUMNS,
  dm_valuations: [
    date('trade_date', '日期'),
    numeric('clean_price', '净价'),
    numeric('ytm_pct', '到期收益率', '%'),
    numeric('yte_pct', '行权收益率', '%'),
    numeric('tenor_years', '待偿期', '年'),
    text('tenor_source', '期限来源'),
    text('valuation_source', '估值来源'),
    {field: 'source_json', label: '来源明细', kind: 'json'},
    date('imported_at', '入库时间'),
  ],
  dm_trades: [
    date('trade_date', '成交日'),
    text('trade_time', '成交时刻'),
    text('channel', '渠道'),
    numeric('clean_price', '净价'),
    numeric('ytm_pct', '到期收益率', '%'),
    numeric('yte_pct', '行权收益率', '%'),
    numeric('display_yield_pct', '显示收益率', '%'),
    text('yield_basis', '收益率口径'),
    numeric('tenor_years', '待偿期', '年'),
    text('tenor_source', '期限来源'),
    numeric('volume_wan', '成交面额', '万元'),
    numeric('seq_in_bucket', '同秒序号'),
    text('price_flag', '价格标记'),
    {field: 'source_json', label: '来源明细', kind: 'json'},
    text('dedup_hash', '去重键'),
    date('imported_at', '入库时间'),
  ],
  wind_interbank_daily: [
    date('trade_date', '日期'),
    {field: 'fetch_status', label: '查询状态', kind: 'wind-status'},
    numeric('avg_clean_price', '日均净价'),
    numeric('face_volume_wan', '成交面额', '万元'),
    numeric('amount_wan', '成交金额', '万元'),
    text('source_label', '来源'),
    {field: 'source_json', label: '来源明细', kind: 'json'},
    date('imported_at', '入库时间'),
  ],
  dm_exchange_daily: [
    date('trade_date', '日期'),
    numeric('avg_clean_price', '日均净价'),
    numeric('face_volume_wan', '成交面额', '万元'),
    numeric('amount_wan', '成交金额', '万元'),
    numeric('trade_count', '成交笔数', '笔'),
    text('source_label', '来源'),
    {field: 'source_json', label: '来源明细', kind: 'json'},
    date('imported_at', '入库时间'),
  ],
  historical_outstanding: [
    date('trade_date', '日期'),
    numeric('outstanding_wan', '存量', '万元'),
    {field: 'is_approx', label: '存量口径', kind: 'approx'},
    text('source_label', '来源'),
    date('imported_at', '入库时间'),
  ],
  market_calendar: [
    text('market', '市场'),
    date('trade_date', '日期'),
    {field: 'is_open', label: '是否开市', kind: 'boolean'},
    text('source', '来源'),
  ],
  curve_registry: [
    text('curve_id', '曲线编号'),
    text('family', '曲线族'),
    text('curve_type', '曲线类型'),
    {field: 'tenors_json', label: '期限点', kind: 'json'},
    date('coverage_end', '覆盖截止'),
    date('updated_at', '更新时间'),
  ],
  benchmark_curves: [
    text('curve_id', '曲线编号'),
    date('trade_date', '日期'),
    numeric('tenor_years', '期限', '年'),
    numeric('yield_pct', '收益率', '%'),
  ],
};

export const BOND_SHEETS = [
  {key: 'bonds', label: '基本要素', table: 'bonds'},
  {key: 'dm_valuations', label: '每日估值', table: 'dm_valuations'},
  {key: 'dm_trades', label: '逐笔成交', table: 'dm_trades'},
  {key: 'wind_interbank_daily', label: 'Wind 银行间日量价', table: 'wind_interbank_daily'},
  {key: 'dm_exchange_daily', label: 'DM 交易所日量价', table: 'dm_exchange_daily'},
  {key: 'historical_outstanding', label: '历史存量', table: 'historical_outstanding'},
];

export const PUBLIC_SHEETS = [
  {key: 'market_calendar', label: '交易日历', table: 'market_calendar'},
  {key: 'curve_registry', label: '曲线登记', table: 'curve_registry'},
  {key: 'benchmark_curves', label: '基准曲线', table: 'benchmark_curves'},
];

export const SHEET_BY_KEY = new Map([...BOND_SHEETS, ...PUBLIC_SHEETS].map(sheet => [sheet.key, sheet]));

export const TABLE_META = {
  bonds: {label: '债券基本要素', source: 'DM / Wind', desc: '单只债券主档信息（简称、发行人、起息/行权/到期日、条款）'},
  dm_trades: {label: 'DM 逐笔成交', source: 'DM', desc: '逐笔成交净价、收益率、成交面额与来源渠道'},
  dm_valuations: {label: 'DM 每日估值', source: 'DM', desc: '日频中债/估值净价、YTM/YTE、待偿期'},
  wind_interbank_daily: {label: 'Wind 银行间日量价', source: 'Wind', desc: '银行间债券日均净价、成交面额/金额与查询状态'},
  dm_exchange_daily: {label: 'DM 交易所日量价', source: 'DM', desc: '交易所债券日均净价、成交面额/金额与成交笔数'},
  historical_outstanding: {label: '历史存续余额', source: 'DM / Wind', desc: '日频存量余额（单位：万元）与近似标记'},
  market_calendar: {label: '交易日历', source: '公共', desc: '银行间及交易所开市日历'},
  curve_registry: {label: '曲线登记', source: '公共', desc: '基准曲线族、类型与期限点元数据'},
  benchmark_curves: {label: '基准曲线', source: '中债 / 公共', desc: '各曲线按日期和期限的基准收益率'},
  schema_meta: {label: '数据库元信息', source: '系统内部', desc: 'Schema 版本与单位口径记录'},
  import_plans: {label: '采集导入方案', source: '系统内部', desc: '批量采集任务状态与摘要'},
  import_plan_items: {label: '方案券明细', source: '系统内部', desc: '每个导入方案中单券执行进度'},
};

const INTERBANK = new Set(['IB']);
const EXCHANGE = new Set(['SH', 'SZ', 'BJ']);

/** Market applicability for the two venue-specific daily tables.
 *
 *  An unknown market is NOT assumed applicable: silently querying a venue table
 *  would present an empty result as real data. Callers pass
 *  `{marketKnown: true}` only after the member's market has been read. */
export function applicability(table, market, {marketKnown = true} = {}) {
  const venue = table === 'wind_interbank_daily' ? '银行间' : table === 'dm_exchange_daily' ? '交易所' : null;
  if (!venue) return {applicable: true};
  if (!marketKnown || !market) {
    return {applicable: false, unknownMarket: true, reason: '该券的市场信息尚未读取，无法判断此工作表是否适用。'};
  }
  const tableName = table === 'wind_interbank_daily' ? 'Wind 银行间日量价' : 'DM 交易所日量价';
  const allowed = table === 'wind_interbank_daily' ? INTERBANK : EXCHANGE;
  if (allowed.has(market)) return {applicable: true};
  const other = table === 'wind_interbank_daily' ? '交易所' : '银行间';
  return {applicable: false, reason: `${tableName}仅适用于${venue}债券，当前为 ${market} ${other}债券。`};
}

/** Static context tables ignore the applied date window. */
export function isDateFiltered(table) {
  return table !== 'bonds' && table !== 'curve_registry';
}

export function columnsFor(table) {
  return TABLE_COLUMNS[table] || [];
}

export function headerText(column, showRaw) {
  if (showRaw) return column.field;
  return column.unit ? `${column.label}(${column.unit})` : column.label;
}

export function formatNumber(value, fullPrecision = false) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  if (fullPrecision) return String(value);
  return value.toLocaleString('zh-CN', {maximumFractionDigits: 4});
}

/** Pure display descriptor: {text, tone?, title?} so both the workbook and the
 *  control reference page can share one formatting rule. */
export function describeValue(value, column = {}, {fullPrecision = false} = {}) {
  if (value === null || value === undefined || value === '') return {text: '—'};
  if (column.kind === 'wind-status') {
    if (value === 'NO_TRADE') return {text: 'NO_TRADE（已查无成交）', tone: 'neutral'};
    if (value === 'OK') return {text: 'OK', tone: 'ok'};
    return {text: String(value)};
  }
  if (column.kind === 'approx') {
    return value === 1 || value === '1' ? {text: 'DM 近似', tone: 'warn'} : {text: '精确', tone: 'ok'};
  }
  if (column.kind === 'boolean') return {text: value === 1 || value === '1' || value === true ? '是' : '否'};
  if (typeof value === 'number') {
    const formatted = formatNumber(value, fullPrecision);
    return {text: formatted ?? String(value)};
  }
  if (typeof value === 'object') return {text: JSON.stringify(value)};
  const raw = String(value);
  return {text: raw, title: column.kind === 'json' && raw.length > 40 ? raw : undefined};
}

export function unionFields(items) {
  const fields = [];
  for (const item of items || []) for (const key of Object.keys(item)) if (!fields.includes(key)) fields.push(key);
  return fields;
}

/** Validate a date draft. Display stays YYYY-MM-DD while compact YYYYMMDD input is
 *  accepted; an invalid or out-of-bounds window never replaces the applied range. */
export function validateRangeDraft(draft, bounds = {}) {
  const start = parseDate(draft?.start);
  const end = parseDate(draft?.end);
  if (!start || !end) return {ok: false, error: '请输入有效日期，格式为 YYYY-MM-DD 或 YYYYMMDD。'};
  if (start > end) return {ok: false, error: '开始日期须早于或等于结束日期。'};
  if ((bounds.first && start < bounds.first) || (bounds.last && end > bounds.last)) {
    return {ok: false, error: `可选日期为 ${bounds.first || '—'} 至 ${bounds.last || '—'}。`};
  }
  return {ok: true, start, end};
}

function parseDate(value) {
  const text = String(value ?? '').trim();
  if (!text) return null;
  const compact = /^\d{8}$/.test(text);
  const iso = compact ? `${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6)}` : text;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null;
  const parsed = new Date(`${iso}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === iso ? iso : null;
}

/** Columns to render: known tables keep their curated order and labels even when
 *  the page is empty; unknown/extra fields are appended with their raw name. */
export function resolveColumns(table, items) {
  const known = columnsFor(table);
  const knownFields = new Set(known.map(column => column.field));
  const extra = unionFields(items).filter(field => !knownFields.has(field)).map(field => ({field, label: field, kind: 'text'}));
  return [...known, ...extra];
}

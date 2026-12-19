---
skill_id: credit_spread_comparison
title: 同主体/多券收益率与利差对比
when_to_use: 当用户要求比较同一发行人多只债券、不同债券之间的收益率差异、估值走势或相对中债基准曲线的信用利差（BP）时使用。
tags: yield, spread, ytm, yte, benchmark
---

# 同主体/多券收益率与利差对比

## 1. 适用数据源与表关系

- `bonds`（主键：`bond_code`）：债券要素，含 `short_name`、`issuer`、`market`、`bond_type`、`issue_date`、`first_exercise_date`、`maturity_date`、`callable_flag`、`perpetual_flag`、`term_structure`。
- `dm_valuations`（主键：`(bond_code, trade_date)`）：DM 每日估值，含 `clean_price`、`ytm_pct`、`yte_pct`、`tenor_years`、`tenor_source`、`valuation_source`。
- `dm_trades`（主键：`dedup_hash`）：DM 逐笔成交，含 `clean_price`、`ytm_pct`、`yte_pct`、`display_yield_pct`、`yield_basis`（`YTM` / `YTE` / `RAW`）、`tenor_years`、`volume_wan`、`channel`。
- `curve_registry`（主键：`curve_id`）：基准曲线登记表，含 `family`、`curve_type`、`tenors_json`、`coverage_end`。
- `benchmark_curves`（主键：`(curve_id, trade_date, tenor_years)`）：基准曲线节点收益率，含 `curve_id`、`trade_date`、`tenor_years`、`yield_pct`。

关联方式：估值与成交通过 `bond_code` 关联 `bonds`；利差计算通过 `trade_date` 及最接近的待偿期 `tenor_years` 匹配 `benchmark_curves`（建议同时记录节点期限差 `|v.tenor_years - c.tenor_years|`，并在报告中提示是最近节点匹配还是线性插值）。

## 2. 口径铁律

1. **`YTM` / `YTE` 严格隔离**：
   - 含权债（`callable_flag = 1` 或 `perpetual_flag = 1`）通常存在行权收益率 `yte_pct` 与到期收益率 `ytm_pct` 两个口径，**严禁将 `ytm_pct` 与 `yte_pct` 混在一起求均值、排大小或做跨券直接利差对比**。
   - 查询 `dm_trades` 的 `display_yield_pct` 时必须按 `yield_basis`（`YTM` / `YTE` / `RAW`）过滤或分组。
2. **利差单位规范**：`dm_valuations.ytm_pct`、`dm_valuations.yte_pct`、`benchmark_curves.yield_pct` 单位均为 **%**；信用利差换算为基点（BP）时必须乘以 `100`：`spread_bp = (bond_yield_pct - bench_yield_pct) * 100`。
3. **残存期限对齐透明**：使用最近期限节点匹配基准曲线时，必须输出所匹配的 `bench_tenor_years` 与期限偏差；若偏差超过 `0.5` 年，必须在报告中显著警示不可直接视为精确利差。
4. **单位一致性提醒**：若同时附带成交规模或存续余额信息，`volume_wan`、`issue_size_wan`、`outstanding_wan` 单位均为**万元**；`wind_interbank_daily.fetch_status = 'NO_TRADE'` 时成交价量必为 `NULL`，不可当 `0` 计算均值。

## 3. 标准 SQL 查询模板

### 3.1 查看可用基准曲线清单

```sql
SELECT
  curve_id,
  family,
  curve_type,
  tenors_json,
  coverage_end
FROM curve_registry
ORDER BY family ASC;
```

### 3.2 同发行人多券最新估值对比（严格区分 `YTM` / `YTE`）

```sql
WITH latest_val AS (
  SELECT
    v.*,
    ROW_NUMBER() OVER (PARTITION BY v.bond_code ORDER BY v.trade_date DESC) AS rn
  FROM dm_valuations v
)
SELECT
  b.issuer,
  b.bond_code,
  b.short_name,
  b.market,
  b.term_structure,
  b.callable_flag,
  b.perpetual_flag,
  lv.trade_date,
  lv.tenor_years,
  lv.tenor_source,
  lv.clean_price,
  lv.ytm_pct,
  lv.yte_pct,
  lv.valuation_source
FROM bonds b
JOIN latest_val lv
  ON lv.bond_code = b.bond_code
 AND lv.rn = 1
WHERE b.issuer = 'EXAMPLE_ISSUER'
ORDER BY lv.tenor_years ASC, b.bond_code ASC;
```

### 3.3 指定基准曲线的估值信用利差（最近节点匹配，含偏差监控）

```sql
WITH target_curve AS (
  SELECT curve_id, trade_date, tenor_years, yield_pct
  FROM benchmark_curves
  WHERE curve_id = 'EXAMPLE_CURVE_ID'
    AND trade_date BETWEEN '2026-01-01' AND '2026-12-31'
),
matched AS (
  SELECT
    v.bond_code,
    v.trade_date,
    v.tenor_years AS bond_tenor_years,
    v.ytm_pct,
    v.yte_pct,
    c.tenor_years AS bench_tenor_years,
    c.yield_pct AS bench_yield_pct,
    ROUND(ABS(v.tenor_years - c.tenor_years), 4) AS tenor_gap_years,
    ROW_NUMBER() OVER (
      PARTITION BY v.bond_code, v.trade_date
      ORDER BY ABS(v.tenor_years - c.tenor_years) ASC, c.tenor_years ASC
    ) AS rn
  FROM dm_valuations v
  JOIN target_curve c
    ON c.trade_date = v.trade_date
  WHERE v.bond_code IN ('EXAMPLE1.IB', 'EXAMPLE2.IB')
    AND v.tenor_years IS NOT NULL
)
SELECT
  b.short_name,
  m.bond_code,
  m.trade_date,
  m.bond_tenor_years,
  m.bench_tenor_years,
  m.tenor_gap_years,
  m.bench_yield_pct,
  m.ytm_pct,
  m.yte_pct,
  ROUND((m.ytm_pct - m.bench_yield_pct) * 100.0, 2) AS ytm_spread_bp,
  ROUND((m.yte_pct - m.bench_yield_pct) * 100.0, 2) AS yte_spread_bp
FROM matched m
JOIN bonds b ON b.bond_code = m.bond_code
WHERE m.rn = 1
ORDER BY m.trade_date DESC, m.bond_code ASC;
```

## 4. 标准报告输出结构

1. **核心结论摘要**：概括同主体/券篮子的收益率梯队、相对基准曲线的利差水平以及期间走阔/收窄幅度（BP）。
2. **关键指标表**：列示券码、简称、市场、含权/永续标记、估值日、待偿期（年）、匹配曲线节点（年）、期限偏差（年）、`YTM`（%）、`YTE`（%）、`YTM` 利差（BP）、`YTE` 利差（BP）。
3. **异动日与偏离归纳**：标注估值收益率跳升/下行或相对基准利差显著偏离的交易日，如存在 `dm_trades` 逐笔成交，核对成交收益率与估值偏离（标注 `yield_basis`）。
4. **口径与数据覆盖度说明**：
   - 明确基准曲线 `curve_id` / `family` 与覆盖截止日 `coverage_end`；
   - 明确 `YTM` 与 `YTE` 已分离列示、未混算；
   - 披露最近节点匹配的最大期限偏差；
   - 说明缺失估值或无基准节点的日期范围。

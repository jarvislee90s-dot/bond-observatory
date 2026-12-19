---
skill_id: bond_liquidity_review
title: 单券/多券量价与流动性复盘
when_to_use: 当用户要求分析单只或多只债券的成交活跃度、放量情况、换手率、净价走势或筹码集中区间时使用。
tags: liquidity, volume, turnover, chips
---

# 单券/多券量价与流动性复盘

## 1. 适用数据源与表关系

- `bonds`（主键：`bond_code`）：债券基本要素，包含 `short_name`、`issuer`、`market`（`IB` / `SH` / `SZ` / `BJ`）、`issue_size_wan`、`maturity_date`、`first_exercise_date`、`callable_flag`、`perpetual_flag`。
- `wind_interbank_daily`（主键：`(bond_code, trade_date)`）：银行间日频量价，字段含 `fetch_status`（`OK` / `NO_TRADE`）、`avg_clean_price`、`face_volume_wan`、`amount_wan`、`source_label`。
- `dm_exchange_daily`（主键：`(bond_code, trade_date)`）：交易所日频量价，字段含 `avg_clean_price`、`face_volume_wan`、`amount_wan`、`trade_count`、`source_label`。
- `dm_trades`（主键：`dedup_hash`）：DM 逐笔成交，字段含 `bond_code`、`trade_date`、`trade_time`、`channel`、`clean_price`、`ytm_pct`、`yte_pct`、`display_yield_pct`、`yield_basis`（`YTM` / `YTE` / `RAW`）、`tenor_years`、`volume_wan`、`price_flag`。
- `dm_valuations`（主键：`(bond_code, trade_date)`）：DM 每日估值，字段含 `clean_price`、`ytm_pct`、`yte_pct`、`tenor_years`、`valuation_source`。
- `historical_outstanding`（主键：`(bond_code, trade_date)`）：历史存续余额，字段含 `outstanding_wan`、`is_approx`、`source_label`。
- `market_calendar`（主键：`(market, trade_date)`）：交易日历，字段含 `is_open`（`1` = 开市，`0` = 休市）。

关联方式：所有量价与余额表均通过 `bond_code` 关联 `bonds.bond_code`；换手率需将当日成交面额与 `historical_outstanding.outstanding_wan`（或缺失时回退说明使用 `bonds.issue_size_wan`）按 `(bond_code, trade_date)` 对齐。

## 2. 口径铁律

1. **金额与面额统一单位为万元**：`bonds.issue_size_wan`、`historical_outstanding.outstanding_wan`、`dm_trades.volume_wan`、`wind_interbank_daily.face_volume_wan`、`wind_interbank_daily.amount_wan`、`dm_exchange_daily.face_volume_wan`、`dm_exchange_daily.amount_wan` 单位均为**万元**；报告展示为“亿元”时必须除以 `10000` 并显式标注单位。
2. **`NO_TRADE` 空值铁律**：`wind_interbank_daily.fetch_status = 'NO_TRADE'` 表示确认无成交，此时 `avg_clean_price`、`face_volume_wan`、`amount_wan` 必为 `NULL`。统计日均成交额、均价、换手率均值时**严禁将 `NULL` 当作 `0` 参与均值计算**；统计“有成交天数占比”时应分别汇报总查询交易日数、`OK` 天数与 `NO_TRADE` 天数。
3. **Yield 口径隔离**：`dm_trades` 与 `dm_valuations` 中必须区分 `ytm_pct`（`YTM` 到期收益率）与 `yte_pct`（`YTE` 行权收益率）；使用 `dm_trades.display_yield_pct` 时必须先按 `yield_basis`（`YTM` / `YTE` / `RAW`）分组，严禁混算。
4. **分市场量价分离**：银行间券优先查 `wind_interbank_daily`；交易所券优先查 `dm_exchange_daily`；`dm_trades` 可补充观察日内成交节奏与筹码价位分布，但需提示逐笔渠道覆盖范围差异。
5. **存续余额近似标记**：引用 `historical_outstanding` 时检查 `is_approx`（`1` = 近似推算，`0` = 精确值），存在近似值时必须在报告口径说明中披露。

## 3. 标准 SQL 查询模板

### 3.1 银行间债券量价与换手率汇总（自动剔除 `NO_TRADE` 空值）

```sql
WITH params AS (
  SELECT '2026-01-01' AS start_date, '2026-12-31' AS end_date
)
SELECT
  b.bond_code,
  b.short_name,
  b.issuer,
  b.market,
  COUNT(w.trade_date) AS total_records,
  SUM(CASE WHEN w.fetch_status = 'OK' THEN 1 ELSE 0 END) AS traded_days,
  SUM(CASE WHEN w.fetch_status = 'NO_TRADE' THEN 1 ELSE 0 END) AS no_trade_days,
  ROUND(AVG(CASE WHEN w.fetch_status = 'OK' THEN w.avg_clean_price END), 4) AS avg_clean_price_on_trade,
  ROUND(SUM(CASE WHEN w.fetch_status = 'OK' THEN w.face_volume_wan ELSE 0 END), 2) AS total_face_vol_wan,
  ROUND(AVG(CASE WHEN w.fetch_status = 'OK' THEN w.face_volume_wan END), 2) AS avg_daily_vol_wan_on_trade,
  ROUND(MAX(CASE WHEN w.fetch_status = 'OK' THEN w.face_volume_wan END), 2) AS max_daily_vol_wan,
  ROUND(
    AVG(
      CASE
        WHEN w.fetch_status = 'OK' AND ho.outstanding_wan > 0
        THEN w.face_volume_wan / ho.outstanding_wan * 100.0
      END
    ),
    4
  ) AS avg_turnover_pct_on_trade,
  MAX(COALESCE(ho.is_approx, 0)) AS has_approx_outstanding
FROM bonds b
CROSS JOIN params p
LEFT JOIN wind_interbank_daily w
  ON w.bond_code = b.bond_code
 AND w.trade_date BETWEEN p.start_date AND p.end_date
LEFT JOIN historical_outstanding ho
  ON ho.bond_code = b.bond_code
 AND ho.trade_date = w.trade_date
WHERE b.bond_code IN ('EXAMPLE.IB')
GROUP BY b.bond_code, b.short_name, b.issuer, b.market
ORDER BY total_face_vol_wan DESC;
```

### 3.2 交易所债券日量价明细（含换手率）

```sql
SELECT
  b.bond_code,
  b.short_name,
  d.trade_date,
  d.avg_clean_price,
  d.face_volume_wan,
  d.amount_wan,
  d.trade_count,
  ho.outstanding_wan,
  ho.is_approx,
  CASE
    WHEN ho.outstanding_wan > 0
    THEN ROUND(d.face_volume_wan / ho.outstanding_wan * 100.0, 4)
  END AS turnover_pct
FROM bonds b
JOIN dm_exchange_daily d
  ON d.bond_code = b.bond_code
LEFT JOIN historical_outstanding ho
  ON ho.bond_code = d.bond_code
 AND ho.trade_date = d.trade_date
WHERE b.bond_code IN ('EXAMPLE.SH')
  AND d.trade_date BETWEEN '2026-01-01' AND '2026-12-31'
ORDER BY d.trade_date ASC;
```

### 3.3 DM 逐笔筹码集中区间分布（净价 0.1 元分桶，隔离 `YTM` / `YTE`）

```sql
SELECT
  bond_code,
  yield_basis,
  ROUND(FLOOR(clean_price * 10) / 10.0, 1) AS price_bucket_low,
  ROUND(FLOOR(clean_price * 10) / 10.0 + 0.1, 1) AS price_bucket_high,
  COUNT(*) AS trade_cnt,
  ROUND(SUM(volume_wan), 2) AS total_vol_wan,
  ROUND(AVG(CASE WHEN yield_basis = 'YTM' THEN ytm_pct END), 4) AS avg_ytm_pct,
  ROUND(AVG(CASE WHEN yield_basis = 'YTE' THEN yte_pct END), 4) AS avg_yte_pct
FROM dm_trades
WHERE bond_code = 'EXAMPLE.IB'
  AND trade_date BETWEEN '2026-01-01' AND '2026-12-31'
  AND clean_price IS NOT NULL
GROUP BY bond_code, yield_basis, price_bucket_low, price_bucket_high
ORDER BY total_vol_wan DESC
LIMIT 20;
```

## 4. 标准报告输出结构

1. **核心结论摘要**（3–5 条）：直接点明观察期内最活跃/最清淡的券种、净价运行中枢与关键放量窗口。
2. **关键指标汇总表**：按券码列出简称、市场、总记录天数、`OK` 有成交天数、`NO_TRADE` 无成交天数、成交日均净价（元）、累计成交面额（万元/亿元）、单日最大成交面额（万元）、成交日均换手率（%）。
3. **异动日归纳**：列出成交面额显著放大（如超过成交日中位数 2 倍）或净价大幅波动的日期，结合当日估值 `dm_valuations` 与逐笔成交 `dm_trades` 解释可能的价格驱动与筹码换手区间。
4. **口径与数据覆盖度说明**：
   - 明确数据起止日期与来源表（`wind_interbank_daily` / `dm_exchange_daily` / `dm_trades`）；
   - 说明 `NO_TRADE` 空值已剔除未按 `0` 计入均值；
   - 披露 `outstanding_wan` 单位为万元及 `is_approx = 1` 近似值占比；
   - 注明逐笔收益率已按 `YTM` / `YTE` 口径隔离。

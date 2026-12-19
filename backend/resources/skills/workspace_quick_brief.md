---
skill_id: workspace_quick_brief
title: 自选方案快速总结与报告生成
when_to_use: 当用户要求总结某个已保存自选方案、按预设债券篮子与观察区间生成投研纪要或快速复盘简报时使用。
tags: workspace, brief, summary, report
---

# 自选方案快速总结与报告生成

## 1. 适用数据源与表关系

- **自选方案存储（工具 `list_saved_workspaces`）**：读取 `data_dir/saved_workspaces.json`，返回方案元数据与快照：
  - `id`、`name`、`note`、`pinned`、`updatedAt`
  - `summary`（含 `bondCount`、`curveCount`、`bondCodesPreview`、`dateRange`）
  - `snapshot.config`（含 `ids` 券码/曲线 ID 列表、`hidden`、`start`、`end`）
- **核心业务表（SQL 查询）**：
  - `bonds`（主键：`bond_code`）：核对篮子内每只债券的简称、发行人、市场与期限要素；
  - `dm_valuations`（主键：`(bond_code, trade_date)`）：观察期内估值收益率与净价区间变化；
  - `wind_interbank_daily`（主键：`(bond_code, trade_date)`）：银行间量价与 `fetch_status`（`OK` / `NO_TRADE`）；
  - `dm_exchange_daily`（主键：`(bond_code, trade_date)`）：交易所量价；
  - `dm_trades`（主键：`dedup_hash`）：逐笔成交活跃度与收益率口径 `yield_basis`；
  - `historical_outstanding`（主键：`(bond_code, trade_date)`）：存续余额 `outstanding_wan` 与 `is_approx`。

执行流程：先调用 `list_saved_workspaces(query=...)` 定位目标方案，提取 `snapshot.config.ids` 与 `[start, end]` 日期区间，再分别用只读 SQL 拉取券要素、估值变化与量价汇总。

## 2. 口径铁律

1. **单位铁律**：`bonds.issue_size_wan`、`historical_outstanding.outstanding_wan`、`dm_trades.volume_wan`、`wind_interbank_daily.face_volume_wan`、`amount_wan`、`dm_exchange_daily.face_volume_wan`、`amount_wan` 单位均为**万元**；报告如需以“亿元”呈现须除以 `10000` 并注明。
2. **`NO_TRADE` 空值铁律**：`wind_interbank_daily.fetch_status = 'NO_TRADE'` 代表确认无成交，其 `avg_clean_price`、`face_volume_wan`、`amount_wan` 必为 `NULL`，**不可当作 `0` 参与均值计算**。
3. **`YTM` / `YTE` 分离**：估值变动与成交收益率汇总必须严格区分 `ytm_pct`（`YTM`）与 `yte_pct`（`YTE`），在 `dm_trades` 中按 `yield_basis` 分组，严禁混算。
4. **篮子完整性核对**：若 `snapshot.config.ids` 中包含已隐藏（`hidden`）项或非债券曲线 ID，必须在报告中说明实际纳入统计的券码数量与排除原因。

## 3. 标准 SQL 查询模板

### 3.1 篮子内债券要素与估值覆盖度检查

```sql
SELECT
  b.bond_code,
  b.short_name,
  b.issuer,
  b.market,
  b.maturity_date,
  b.callable_flag,
  b.perpetual_flag,
  b.issue_size_wan,
  MIN(v.trade_date) AS val_min_date,
  MAX(v.trade_date) AS val_max_date,
  COUNT(v.trade_date) AS val_days
FROM bonds b
LEFT JOIN dm_valuations v
  ON v.bond_code = b.bond_code
 AND v.trade_date BETWEEN '2026-01-01' AND '2026-12-31'
WHERE b.bond_code IN ('EXAMPLE1.IB', 'EXAMPLE2.SH')
GROUP BY
  b.bond_code, b.short_name, b.issuer, b.market,
  b.maturity_date, b.callable_flag, b.perpetual_flag, b.issue_size_wan
ORDER BY b.market, b.bond_code;
```

### 3.2 篮子内各券区间首末估值变动（区分 `YTM` / `YTE`）

```sql
WITH ranked AS (
  SELECT
    bond_code,
    trade_date,
    clean_price,
    ytm_pct,
    yte_pct,
    ROW_NUMBER() OVER (PARTITION BY bond_code ORDER BY trade_date ASC) AS rn_asc,
    ROW_NUMBER() OVER (PARTITION BY bond_code ORDER BY trade_date DESC) AS rn_desc
  FROM dm_valuations
  WHERE bond_code IN ('EXAMPLE1.IB', 'EXAMPLE2.SH')
    AND trade_date BETWEEN '2026-01-01' AND '2026-12-31'
),
first_row AS (SELECT * FROM ranked WHERE rn_asc = 1),
last_row AS (SELECT * FROM ranked WHERE rn_desc = 1)
SELECT
  b.bond_code,
  b.short_name,
  f.trade_date AS start_date,
  l.trade_date AS end_date,
  f.clean_price AS start_clean_price,
  l.clean_price AS end_clean_price,
  ROUND(l.clean_price - f.clean_price, 4) AS clean_price_chg,
  f.ytm_pct AS start_ytm_pct,
  l.ytm_pct AS end_ytm_pct,
  ROUND((l.ytm_pct - f.ytm_pct) * 100.0, 2) AS ytm_chg_bp,
  f.yte_pct AS start_yte_pct,
  l.yte_pct AS end_yte_pct,
  ROUND((l.yte_pct - f.yte_pct) * 100.0, 2) AS yte_chg_bp
FROM bonds b
JOIN first_row f ON f.bond_code = b.bond_code
JOIN last_row l ON l.bond_code = b.bond_code
ORDER BY b.bond_code;
```

### 3.3 篮子内银行间与交易所累计成交汇总（剔除 `NO_TRADE` 空值）

```sql
SELECT
  b.bond_code,
  b.short_name,
  b.market,
  COALESCE(w.ok_days, d.ex_days, 0) AS traded_days,
  COALESCE(w.no_trade_days, 0) AS no_trade_days,
  ROUND(COALESCE(w.total_vol_wan, d.total_vol_wan, 0), 2) AS total_face_vol_wan,
  ROUND(COALESCE(w.avg_vol_wan, d.avg_vol_wan), 2) AS avg_daily_vol_wan_on_trade
FROM bonds b
LEFT JOIN (
  SELECT
    bond_code,
    SUM(CASE WHEN fetch_status = 'OK' THEN 1 ELSE 0 END) AS ok_days,
    SUM(CASE WHEN fetch_status = 'NO_TRADE' THEN 1 ELSE 0 END) AS no_trade_days,
    SUM(CASE WHEN fetch_status = 'OK' THEN face_volume_wan ELSE 0 END) AS total_vol_wan,
    AVG(CASE WHEN fetch_status = 'OK' THEN face_volume_wan END) AS avg_vol_wan
  FROM wind_interbank_daily
  WHERE trade_date BETWEEN '2026-01-01' AND '2026-12-31'
  GROUP BY bond_code
) w ON w.bond_code = b.bond_code AND b.market = 'IB'
LEFT JOIN (
  SELECT
    bond_code,
    COUNT(*) AS ex_days,
    SUM(face_volume_wan) AS total_vol_wan,
    AVG(face_volume_wan) AS avg_vol_wan
  FROM dm_exchange_daily
  WHERE trade_date BETWEEN '2026-01-01' AND '2026-12-31'
  GROUP BY bond_code
) d ON d.bond_code = b.bond_code AND b.market <> 'IB'
WHERE b.bond_code IN ('EXAMPLE1.IB', 'EXAMPLE2.SH')
ORDER BY total_face_vol_wan DESC;
```

## 4. 标准报告输出结构

1. **方案概览**：方案名称、备注、观察区间（`start` 至 `end`）、纳入分析的债券数量与曲线数量。
2. **关键指标汇总表**：逐券展示券码、简称、市场、净价变动（元）、`YTM` 变动（BP）、`YTE` 变动（BP）、有成交天数、`NO_TRADE` 天数、累计成交面额（万元）、成交日均面额（万元）。
3. **异动日与重点关注归纳**：提炼区间内涨跌幅最大或放量最突出的债券与具体交易日，供投研复盘跟踪。
4. **口径与数据覆盖度说明**：
   - 标注来源自选方案 `id` 与 `updatedAt`；
   - 披露 `outstanding_wan` / `face_volume_wan` / `volume_wan` 单位均为万元；
   - 确认 `NO_TRADE` 空值未按 `0` 计入均值；
   - 确认 `YTM` 与 `YTE` 已分离计算；
   - 列明库内缺失估值或量价数据的券码与日期缺口。

WITH base AS (
  SELECT f.trade_date,f.code,f.pct_chg,f.total_turnover,
    f.net_active_amount/NULLIF(f.total_turnover,0) net1,
    f.big_net_300k/NULLIF(f.total_turnover,0) big1,
    ROW_NUMBER() OVER(PARTITION BY f.code ORDER BY f.trade_date) seq,
    LEAD(f.pct_chg,1) OVER(PARTITION BY f.code ORDER BY f.trade_date) r1,
    LEAD(f.pct_chg,2) OVER(PARTITION BY f.code ORDER BY f.trade_date) r2,
    LEAD(f.pct_chg,3) OVER(PARTITION BY f.code ORDER BY f.trade_date) r3,
    LEAD(f.pct_chg,4) OVER(PARTITION BY f.code ORDER BY f.trade_date) r4,
    LEAD(f.pct_chg,5) OVER(PARTITION BY f.code ORDER BY f.trade_date) r5
  FROM stock_l2_daily_features_current f
  WHERE f.source_type='ClickHouse' AND f.completeness_status='COMPLETE'
    AND LEFT(f.code,3)=ANY(ARRAY['600','601','603','605','000','001','002','003'])
), features AS (
  SELECT *,
    AVG(net1) OVER(PARTITION BY code ORDER BY trade_date ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) net3,
    AVG(net1) OVER(PARTITION BY code ORDER BY trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) net5,
    AVG(big1) OVER(PARTITION BY code ORDER BY trade_date ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) big3,
    AVG(big1) OVER(PARTITION BY code ORDER BY trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) big5,
    SUM((net1>0)::int) OVER(PARTITION BY code ORDER BY trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) inflow5,
    SUM(pct_chg) OVER(PARTITION BY code ORDER BY trade_date ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) mom3,
    SUM(pct_chg) OVER(PARTITION BY code ORDER BY trade_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) mom5
  FROM base
), sectors AS (
  SELECT DISTINCT ON(trade_date,sector_code)
         trade_date,sector_code,regime,sector_rank,positive_member_ratio,inflow_days_3d
  FROM sector_regime_daily WHERE sector_type='tushare_industry'
  ORDER BY trade_date,sector_code,calculated_at DESC
), universe AS (
  SELECT f.*,s.regime,s.sector_rank,s.positive_member_ratio,s.inflow_days_3d
  FROM features f
  LEFT JOIN sector_stock_membership_daily m
    ON m.trade_date=f.trade_date AND m.stock_code=f.code AND m.sector_type='tushare_industry'
  LEFT JOIN sectors s ON s.trade_date=f.trade_date AND s.sector_code=m.sector_code
  WHERE seq>=5
), date_counts AS (
  SELECT trade_date,DENSE_RANK() OVER(ORDER BY trade_date) date_rank,
         COUNT(*) OVER() date_count FROM (SELECT DISTINCT trade_date FROM universe) d
), tagged AS (
  SELECT u.*,CASE WHEN d.date_rank<=FLOOR(d.date_count*0.62) THEN 'train' ELSE 'validate' END split,
    (u.net1>0 AND u.net3>0 AND u.net5>0 AND u.net3>u.net5
     AND u.big1>0 AND u.big3>0 AND u.big5>0 AND u.inflow5>=3
     AND (u.regime='persistent_leadership' OR
          (u.sector_rank<=50 AND u.positive_member_ratio>=0.50 AND u.inflow_days_3d>=2))
     AND u.pct_chg BETWEEN -3 AND 2 AND u.mom3 BETWEEN -5 AND 4
     AND u.mom5 BETWEEN -7 AND 6
     AND u.total_turnover>=100000000) candidate
  FROM universe u JOIN date_counts d USING(trade_date)
), aggregates AS (
  SELECT split,
    COUNT(*) FILTER(WHERE candidate AND r1 IS NOT NULL) samples,
    COUNT(DISTINCT trade_date) FILTER(WHERE candidate AND r1 IS NOT NULL) dates,
    AVG(r1) FILTER(WHERE candidate AND r1 IS NOT NULL) candidate_1d,
    AVG(r1) FILTER(WHERE r1 IS NOT NULL) baseline_1d,
    AVG(((1+r1/100)*(1+r2/100)*(1+r3/100)-1)*100)
      FILTER(WHERE candidate AND r3 IS NOT NULL) candidate_3d,
    AVG(((1+r1/100)*(1+r2/100)*(1+r3/100)-1)*100)
      FILTER(WHERE r3 IS NOT NULL) baseline_3d,
    AVG(((1+r1/100)*(1+r2/100)*(1+r3/100)*(1+r4/100)*(1+r5/100)-1)*100)
      FILTER(WHERE candidate AND r5 IS NOT NULL) candidate_5d,
    AVG(((1+r1/100)*(1+r2/100)*(1+r3/100)*(1+r4/100)*(1+r5/100)-1)*100)
      FILTER(WHERE r5 IS NOT NULL) baseline_5d
  FROM tagged GROUP BY split
)
SELECT *,candidate_1d-baseline_1d excess_1d,
         candidate_3d-baseline_3d excess_3d,
         candidate_5d-baseline_5d excess_5d
FROM aggregates ORDER BY split;

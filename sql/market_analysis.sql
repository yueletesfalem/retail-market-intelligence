-- PostgreSQL: latest comparable retail-trade month, exact denominators, and release audit.
WITH matched AS (
 SELECT s.month, s.value AS sales, i.value AS inventory, r.value AS published_ratio
 FROM retail_observations s
 JOIN retail_observations i ON i.month=s.month AND i.series_id='44000_inventory_SA'
 JOIN retail_observations r ON r.month=s.month AND r.series_id='44000_ratio_SA'
 WHERE s.series_id='44000_sales_SA'
)
SELECT a.month, a.sales, a.inventory, a.published_ratio,
       round(a.inventory / nullif(a.sales,0),4) AS implied_ratio,
       round(100 * (a.sales / nullif(last_year.sales,0)-1),2) AS sales_yoy_pct
FROM matched a
LEFT JOIN matched last_year ON last_year.month=(a.month-interval '1 year')::date
ORDER BY a.month DESC LIMIT 12;

-- A revision becomes a new value for an existing period, not a duplicate month.
SELECT mode,status,fetched_rows,changed_rows,started_at,finished_at,error_type
FROM etl_runs ORDER BY run_id DESC LIMIT 20;

-- Zero rows returned means the series-month key is unique; the constraint also enforces it.
SELECT series_id,month,count(*) FROM retail_observations GROUP BY series_id,month HAVING count(*)>1;

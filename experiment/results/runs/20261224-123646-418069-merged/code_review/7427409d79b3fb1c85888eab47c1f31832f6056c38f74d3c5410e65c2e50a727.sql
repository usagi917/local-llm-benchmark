SELECT team, amount, rnk, cum_amount, team_total
FROM (
  SELECT
    team,
    amount,
    ROW_NUMBER() OVER w AS rnk,
    SUM(amount) OVER (PARTITION BY team ORDER BY amount DESC
                      ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cum_amount,
    SUM(amount) OVER (PARTITION BY team) AS team_total
  FROM (SELECT DISTINCT team, amount FROM sales WHERE amount IS NOT NULL)
  WINDOW w AS (PARTITION BY team ORDER BY amount DESC)
)
WHERE rnk <= 2
ORDER BY team ASC, rnk ASC;
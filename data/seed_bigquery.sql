-- Replace the destination with a new synthetic table in your sandbox.
CREATE TABLE `YOUR_PROJECT.YOUR_DATASET.pricing_actuals`
PARTITION BY DATE_TRUNC(month, MONTH) AS
SELECT month, product_line,
       21000 + 1400 * EXTRACT(MONTH FROM month) + 8000 * product_index AS earned_premium,
       11000 + 650 * EXTRACT(MONTH FROM month) + 4100 * product_index
         + 250 * (EXTRACT(YEAR FROM month) - 2024) AS incurred_claims,
       CAST(450 + 30 * EXTRACT(MONTH FROM month) + 120 * product_index AS FLOAT64)
         AS earned_exposure,
       14 + EXTRACT(MONTH FROM month) + 4 * product_index AS claim_count
FROM UNNEST(GENERATE_DATE_ARRAY(DATE '2024-01-01', DATE '2026-12-01', INTERVAL 1 MONTH)) AS month
CROSS JOIN UNNEST(['Home', 'Motor', 'Travel']) AS product_line WITH OFFSET AS product_index;

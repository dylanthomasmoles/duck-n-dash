"""Load pricing facts and aggregate actuals and targets in DuckDB."""

import logging
import re
from datetime import date

import duckdb
from google.cloud import bigquery

from fixtures import actuals


def fetch_actuals(year, products, project, location, table):
    if not re.fullmatch(r"[a-z][a-z0-9-]*\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+", table):
        raise ValueError("BQ_TABLE must be a project.dataset.table identifier.")
    if not project or not location:
        raise ValueError("BQ_PROJECT and BQ_LOCATION are required when BQ_TABLE is set.")

    config = bigquery.QueryJobConfig(
        maximum_bytes_billed=1024**3,
        query_parameters=[
            bigquery.ScalarQueryParameter("start", "DATE", date(year, 1, 1)),
            bigquery.ScalarQueryParameter("end", "DATE", date(year + 1, 1, 1)),
            bigquery.ArrayQueryParameter("products", "STRING", list(products)),
        ],
    )
    with bigquery.Client(project=project, location=location) as client:
        job = client.query(
            f"""
            SELECT month, product_line, SUM(earned_premium) AS earned_premium,
                   SUM(incurred_claims) AS incurred_claims,
                   SUM(earned_exposure) AS earned_exposure, SUM(claim_count) AS claim_count
            FROM `{table}`
            WHERE month >= @start AND month < @end
              AND product_line IN UNNEST(@products)
            GROUP BY month, product_line
            """,
            job_config=config,
        )
        result = job.result().to_arrow(create_bqstorage_client=False)
        logging.info("BigQuery job %s billed %s bytes", job.job_id, job.total_bytes_billed)
        return result


def summarize(facts, plan_path):
    with duckdb.connect() as connection:
        connection.read_parquet(str(plan_path)).create_view("plan")
        if connection.execute("""
            SELECT 1 FROM plan GROUP BY month, product_line HAVING COUNT(*) > 1 LIMIT 1
        """).fetchone():
            raise ValueError("Pricing plan contains duplicate month/product keys.")

        connection.register("actuals", facts)
        result = connection.sql("""
            WITH joined AS (
                SELECT a.*, p.planned_premium, p.target_loss_ratio
                FROM actuals a
                LEFT JOIN plan p USING (month, product_line)
            ), totals AS (
                SELECT month, SUM(earned_premium) AS earned_premium,
                       SUM(incurred_claims) AS incurred_claims,
                       SUM(earned_exposure) AS earned_exposure,
                       SUM(claim_count) AS claim_count,
                       COUNT(*) FILTER (
                           WHERE planned_premium IS NULL OR target_loss_ratio IS NULL
                       ) AS missing_plans,
                       SUM(planned_premium) AS planned_premium,
                       SUM(planned_premium * target_loss_ratio) AS target_claims
                FROM joined
                GROUP BY GROUPING SETS ((month), ())
                HAVING COUNT(*) > 0
            )
            SELECT month, earned_premium,
                   incurred_claims / NULLIF(earned_premium, 0) AS loss_ratio,
                   claim_count / NULLIF(earned_exposure, 0) AS claim_frequency,
                   incurred_claims / NULLIF(claim_count, 0) AS average_claim_cost,
                   missing_plans,
                   CASE WHEN missing_plans = 0 THEN planned_premium END AS planned_premium,
                   CASE WHEN missing_plans = 0
                        THEN target_claims / NULLIF(planned_premium, 0) END AS target_loss_ratio
            FROM totals
            ORDER BY month NULLS LAST
        """).to_arrow_table()
    return result.to_pylist()


def load_dashboard(year, products, plan_path, project, location, table):
    facts = fetch_actuals(year, products, project, location, table) if table else actuals(year, products)
    return summarize(facts, plan_path)

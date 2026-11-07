"""Generate the reproducible synthetic pricing inputs."""

from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

PRODUCTS = ("Home", "Motor", "Travel")
YEARS = (2024, 2025, 2026)
PLAN_PATH = Path(__file__).resolve().parent / "data" / "plan.parquet"

ACTUAL_SCHEMA = pa.schema([
    ("month", pa.date32()),
    ("product_line", pa.string()),
    ("earned_premium", pa.int64()),
    ("incurred_claims", pa.int64()),
    ("earned_exposure", pa.float64()),
    ("claim_count", pa.int64()),
])


def actuals(year, products):
    return pa.Table.from_pylist([
        {
            "month": date(year, month, 1),
            "product_line": product,
            "earned_premium": 21000 + 1400 * month + 8000 * index,
            "incurred_claims": 11000 + 650 * month + 4100 * index + 250 * (year - YEARS[0]),
            "earned_exposure": float(450 + 30 * month + 120 * index),
            "claim_count": 14 + month + 4 * index,
        }
        for month in range(1, 13)
        for index, product in enumerate(PRODUCTS)
        if product in products
    ], schema=ACTUAL_SCHEMA)


def write_plan(path=PLAN_PATH):
    rows = [
        {
            "month": date(year, month, 1),
            "product_line": product,
            "planned_premium": 22000 + 1350 * month + 8500 * index + 400 * (year - YEARS[0]),
            "target_loss_ratio": (55 + 4 * index) / 100,
        }
        for year in YEARS
        for month in range(1, 13)
        for index, product in enumerate(PRODUCTS)
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), path)


if __name__ == "__main__":
    write_plan()

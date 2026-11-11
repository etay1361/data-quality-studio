"""Generate the synthetic e-commerce sample dataset (DEVELOPMENT_PLAN.md, task 2.5).

Usage (from the project root):

    python scripts/generate_sample_data.py

The output, ``sample_data/ecommerce_sample.csv``, is fully determined by ``SEED``:
running the script again produces the same file. Every value is synthetic; customer
identifiers are random codes and the file contains no names, emails, or addresses.

The intentional data quality issues are injected at exact, documented counts
(see ``ISSUE_COUNTS`` and ``sample_data/README.md``). Each issue is injected into a
different set of rows, so the counts can be verified independently.

This is a development tool. The application never imports it; it only reads the
generated CSV file.
"""

import argparse
import csv
import io
from datetime import date, timedelta
from pathlib import Path
from typing import Final

import numpy as np

SEED: Final = 20261111
UNIQUE_ORDERS: Final = 985
DUPLICATE_ROWS: Final = 15  # 985 unique orders + 15 exact duplicates = 1,000 rows
OUTPUT_PATH: Final = Path(__file__).resolve().parents[1] / "sample_data" / "ecommerce_sample.csv"

COLUMNS: Final = (
    "order_id",
    "order_date",
    "customer_id",
    "customer_segment",
    "country",
    "city",
    "product_category",
    "product_name",
    "unit_price",
    "quantity",
    "discount_pct",
    "order_total",
    "payment_method",
    "order_status",
    "gift_message",
)

# Exact number of rows affected by each injected issue.
ISSUE_COUNTS: Final = {
    "missing_order_date": 12,
    "us_style_order_date": 20,
    "missing_customer_segment": 25,
    "inconsistent_customer_segment": 30,
    "missing_city": 30,
    "inconsistent_product_category": 25,
    "unit_price_outlier": 6,
    "quantity_as_text": 8,
    "missing_discount": 40,
    "inconsistent_payment_method": 15,
}

SEGMENTS: Final = ("Consumer", "Corporate", "Home Office")
SEGMENT_WEIGHTS: Final = (0.55, 0.30, 0.15)

LOCATIONS: Final = {
    "United States": ("New York", "Chicago", "Austin", "Seattle", "Denver"),
    "Canada": ("Toronto", "Vancouver", "Montreal"),
    "United Kingdom": ("London", "Manchester", "Edinburgh"),
    "Germany": ("Berlin", "Munich", "Hamburg"),
    "Australia": ("Sydney", "Melbourne", "Brisbane"),
}
COUNTRY_WEIGHTS: Final = (0.40, 0.15, 0.20, 0.15, 0.10)

# Category -> (product name, typical unit price in USD).
CATALOG: Final = {
    "Electronics": (
        ("Wireless Earbuds", 79.0),
        ("Bluetooth Speaker", 59.0),
        ("USB-C Charger", 24.0),
        ("Smart Watch", 199.0),
        ("Mechanical Keyboard", 109.0),
    ),
    "Home & Kitchen": (
        ("Coffee Grinder", 45.0),
        ("Chef's Knife", 65.0),
        ("Nonstick Pan", 38.0),
        ("Glass Storage Set", 29.0),
    ),
    "Clothing": (
        ("Running Jacket", 89.0),
        ("Cotton T-Shirt", 18.0),
        ("Wool Socks", 12.0),
        ("Denim Jeans", 59.0),
    ),
    "Books": (
        ("Data Analysis Handbook", 42.0),
        ("Mystery Novel", 15.0),
        ("Cookbook", 27.0),
    ),
    "Sports & Outdoors": (
        ("Yoga Mat", 32.0),
        ("Water Bottle", 16.0),
        ("Trail Backpack", 95.0),
    ),
    "Beauty": (
        ("Face Moisturizer", 24.0),
        ("Shampoo Set", 19.0),
    ),
}

PAYMENT_METHODS: Final = ("Credit Card", "PayPal", "Debit Card", "Gift Card")
PAYMENT_WEIGHTS: Final = (0.50, 0.25, 0.20, 0.05)

FIRST_DATE: Final = date(2025, 1, 1)
LAST_DATE: Final = date(2025, 12, 31)

QUANTITY_WORDS: Final = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def build_rows(seed: int = SEED) -> list[dict[str, str]]:
    """Return the sample rows as text, in final order."""
    rng = np.random.default_rng(seed)
    orders = _base_orders(rng)
    clean_rows = _inject_issues(orders, rng)
    return _add_duplicates(orders, clean_rows, rng)


def to_csv_text(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _base_orders(rng: np.random.Generator) -> list[dict]:
    customer_count = 320
    customer_segments = rng.choice(SEGMENTS, size=customer_count, p=SEGMENT_WEIGHTS)
    countries = list(LOCATIONS)
    customer_countries = rng.choice(countries, size=customer_count, p=COUNTRY_WEIGHTS)
    customer_cities = [str(rng.choice(LOCATIONS[str(country)])) for country in customer_countries]

    day_span = (LAST_DATE - FIRST_DATE).days
    order_days = np.sort(rng.integers(0, day_span + 1, size=UNIQUE_ORDERS))
    categories = list(CATALOG)

    orders = []
    for index, day in enumerate(order_days):
        customer = int(rng.integers(0, customer_count))
        category = categories[int(rng.integers(0, len(categories)))]
        product, list_price = CATALOG[category][int(rng.integers(0, len(CATALOG[category])))]
        unit_price = round(list_price * float(rng.uniform(0.9, 1.1)), 2)
        quantity = int(rng.choice((1, 1, 1, 2, 2, 3, 4, 5)))
        discount = int(rng.choice((0, 0, 0, 5, 10, 15, 20)))
        order_date = FIRST_DATE + timedelta(days=int(day))
        orders.append(
            {
                "order_id": f"ORD-{100001 + index}",
                "order_date": order_date,
                "customer_id": f"CUST-{1001 + customer}",
                "customer_segment": str(customer_segments[customer]),
                "country": str(customer_countries[customer]),
                "city": customer_cities[customer],
                "product_category": category,
                "product_name": product,
                "unit_price": unit_price,
                "quantity": quantity,
                "discount_pct": discount,
                "payment_method": str(rng.choice(PAYMENT_METHODS, p=PAYMENT_WEIGHTS)),
                "order_status": _status(order_date, rng),
            }
        )
    return orders


def _status(order_date: date, rng: np.random.Generator) -> str:
    """Recent orders are still in progress; older ones are mostly delivered."""
    days_before_end = (LAST_DATE - order_date).days
    if days_before_end < 5:
        return str(rng.choice(("Processing", "Shipped")))
    if days_before_end < 12:
        return str(rng.choice(("Shipped", "Delivered"), p=(0.6, 0.4)))
    return str(
        rng.choice(("Delivered", "Cancelled", "Returned"), p=(0.88, 0.06, 0.06)),
    )


def _inject_issues(orders: list[dict], rng: np.random.Generator) -> list[int]:
    """Format every row as text and inject each issue into its own set of rows.

    Returns the indices of rows without any injected issue.
    """
    total_affected = sum(ISSUE_COUNTS.values())
    affected = rng.permutation(len(orders))[:total_affected]
    targets: dict[str, list[int]] = {}
    start = 0
    for issue, count in ISSUE_COUNTS.items():
        targets[issue] = sorted(int(i) for i in affected[start : start + count])
        start += count

    outliers = set(targets["unit_price_outlier"])
    for index, order in enumerate(orders):
        # A misplaced decimal point makes an outlier's price, and so its total, 100x too high.
        unit_price = order["unit_price"] * (100 if index in outliers else 1)
        quantity = order["quantity"]
        discount = order["discount_pct"]
        order["order_total"] = f"{unit_price * quantity * (1 - discount / 100):.2f}"
        order["unit_price"] = f"{unit_price:.2f}"
        order["quantity"] = str(quantity)
        order["discount_pct"] = str(discount)
        order["order_date"] = order["order_date"].isoformat()
        order["gift_message"] = ""  # completely empty column

    for i in targets["missing_order_date"]:
        orders[i]["order_date"] = ""
    for i in targets["us_style_order_date"]:
        orders[i]["order_date"] = date.fromisoformat(orders[i]["order_date"]).strftime("%m/%d/%Y")
    for i in targets["missing_customer_segment"]:
        orders[i]["customer_segment"] = ""
    variants = (str.lower, str.upper, lambda value: f" {value}", lambda value: f"{value} ")
    for n, i in enumerate(targets["inconsistent_customer_segment"]):
        orders[i]["customer_segment"] = variants[n % len(variants)](orders[i]["customer_segment"])
    for i in targets["missing_city"]:
        orders[i]["city"] = ""
    for n, i in enumerate(targets["inconsistent_product_category"]):
        orders[i]["product_category"] = variants[n % len(variants)](orders[i]["product_category"])
    for i in targets["quantity_as_text"]:
        orders[i]["quantity"] = QUANTITY_WORDS[int(orders[i]["quantity"])]
    for i in targets["missing_discount"]:
        # The total was computed with the real discount; only the recorded value is lost.
        orders[i]["discount_pct"] = ""
    payment_variants = (str.lower, str.upper, lambda value: f"{value} ")
    for n, i in enumerate(targets["inconsistent_payment_method"]):
        orders[i]["payment_method"] = payment_variants[n % len(payment_variants)](
            orders[i]["payment_method"]
        )

    return sorted(set(range(len(orders))) - {int(i) for i in affected})


def _add_duplicates(
    orders: list[dict], clean_rows: list[int], rng: np.random.Generator
) -> list[dict[str, str]]:
    """Copy rows without injected issues, so duplicates do not change the other counts."""
    sources = sorted(int(i) for i in rng.choice(clean_rows, size=DUPLICATE_ROWS, replace=False))
    rows = [dict(order) for order in orders]
    # Insert each duplicate a few rows after its source, as a re-submitted order would be.
    for offset, source in enumerate(sources):
        position = source + offset + 1 + int(rng.integers(0, 4))
        rows.insert(min(position, len(rows)), dict(orders[source]))
    return rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH, help="CSV file to write")
    parser.add_argument("--seed", type=int, default=SEED, help="random seed")
    args = parser.parse_args(argv)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rows = build_rows(args.seed)
    args.output.write_text(to_csv_text(rows), encoding="utf-8", newline="")
    print(f"Wrote {len(rows):,} rows x {len(COLUMNS)} columns to {args.output}")


if __name__ == "__main__":
    main()

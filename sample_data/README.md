# E-commerce Sample Dataset

`ecommerce_sample.csv` is a **synthetic** dataset of online-store orders for demonstrating
Data Quality & Analysis Studio. Load it from the **Import** page with
**Sample dataset (synthetic)**. It goes through the same preview and confirmation as an
uploaded file.

All values are generated. Customer identifiers are random codes (`CUST-1001` and so on).
The file contains no names, email addresses, street addresses, or other personal data.

## Generation

The file is generated deterministically by
[`scripts/generate_sample_data.py`](../scripts/generate_sample_data.py) with a fixed
random seed:

```bash
python scripts/generate_sample_data.py
```

Running the script again produces an identical file, and
`tests/unit/test_sample_data.py` verifies that. Do not edit the CSV by hand. Change the
generator and regenerate the file instead.

## Shape

- **1,000 rows**: 985 unique orders and 15 exact duplicate rows.
- **15 columns**.
- UTF-8, comma-separated, with a header in row 1.

| Column | Description |
|---|---|
| `order_id` | Order identifier, `ORD-100001` onwards, in date order |
| `order_date` | Order date in 2025, mostly in ISO format `YYYY-MM-DD`; 20 dates are in US format `MM/DD/YYYY` and 12 are missing (see *Intentional data quality issues*) |
| `customer_id` | Synthetic customer code; repeat customers have several orders |
| `customer_segment` | Consumer, Corporate, or Home Office (fixed per customer) |
| `country` | United States, Canada, United Kingdom, Germany, or Australia (fixed per customer) |
| `city` | A city in the customer's country (fixed per customer) |
| `product_category` | One of six categories |
| `product_name` | A product from that category |
| `unit_price` | Price in USD, within ±10% of the product's list price |
| `quantity` | Units ordered, 1–5 |
| `discount_pct` | Discount percentage: 0, 5, 10, 15, or 20 |
| `order_total` | `unit_price × quantity × (1 − discount_pct / 100)`, rounded to cents |
| `payment_method` | Credit Card, PayPal, Debit Card, or Gift Card |
| `order_status` | Delivered, Cancelled, Returned, Shipped, or Processing; recent orders are still Processing or Shipped |
| `gift_message` | Always empty |

## Intentional data quality issues

Each issue affects its own set of rows. No row carries two injected issues, and the
duplicated rows are copies of rows without issues, so every count below is exact.

| Issue | Column | Rows | Details |
|---|---|---:|---|
| Missing values | `order_date` | 12 | Empty cell |
| Mixed date formats | `order_date` | 20 | US format `MM/DD/YYYY` instead of `YYYY-MM-DD` |
| Missing values | `customer_segment` | 25 | Empty cell |
| Inconsistent text formatting | `customer_segment` | 30 | Lowercase, uppercase, or a leading or trailing space |
| Missing values | `city` | 30 | Empty cell |
| Inconsistent text formatting | `product_category` | 25 | Lowercase, uppercase, or a leading or trailing space |
| Numeric outliers | `unit_price`, `order_total` | 6 | Misplaced decimal point: values are 100 times too high |
| Mixed data types | `quantity` | 8 | The number written as a word, for example `two` |
| Missing values | `discount_pct` | 40 | Empty cell; `order_total` still reflects the real discount |
| Inconsistent text formatting | `payment_method` | 15 | Lowercase, uppercase, or a trailing space |
| Exact duplicate rows | all columns | 15 | A complete copy of an earlier order, placed a few rows after it |
| Completely empty column | `gift_message` | 1,000 | No values at all |

Because `quantity` contains words, pandas reads the whole column as text. Converting it
to a number is a Cleaning task.

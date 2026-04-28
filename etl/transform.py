"""
Transform module — the core logic of the pipeline.

Each function takes a raw DataFrame, validates/cleans it, and returns
a TransformResult with the cleaned data + metrics about what was excluded.
"""

import logging
from dataclasses import dataclass, field

import pandas as pd

log = logging.getLogger(__name__)

# The only valid order statuses — anything else gets excluded
ALLOWED_STATUSES = {"placed", "shipped", "cancelled", "refunded"}


@dataclass
class TransformResult:
    """Cleaned data + stats about what happened during transformation."""
    data: pd.DataFrame
    rows_read: int
    rows_excluded: int
    exclusion_reasons: dict[str, int] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Customers
# --------------------------------------------------------------------------

def transform_customers(df: pd.DataFrame) -> TransformResult:
    """
    Clean customer records:
    1. Lowercase emails (must happen BEFORE dedup)
    2. Remove invalid emails (no @ sign)
    3. Deduplicate by email, keeping earliest signup_date

    Records with missing country_code are kept (it's optional).
    """
    total = len(df)
    reasons = {}
    log.info("Transforming %d customers", total)

    out = df.copy()

    # Step 1: normalize emails to lowercase
    out["email"] = out["email"].astype(str).str.lower()

    # Step 2: kick out emails without @
    bad_email = ~out["email"].str.contains("@", na=False)
    n_bad = int(bad_email.sum())
    if n_bad:
        reasons["invalid_email"] = n_bad
        for _, row in out[bad_email].iterrows():
            log.warning("Dropping customer: invalid email '%s'", row["email"])
    out = out[~bad_email]

    # Step 3: dedup — sort by signup_date so earliest comes first, then drop dupes
    out["signup_date"] = pd.to_datetime(out["signup_date"], errors="coerce")
    out = out.sort_values("signup_date", ascending=True, na_position="last")
    before = len(out)
    out = out.drop_duplicates(subset=["email"], keep="first")
    n_dupes = before - len(out)
    if n_dupes:
        reasons["duplicate_email"] = n_dupes
        log.warning("Dropped %d duplicate email(s)", n_dupes)

    excluded = total - len(out)
    log.info("Customers: %d in, %d excluded, %d out", total, excluded, len(out))

    return TransformResult(
        data=out.reset_index(drop=True),
        rows_read=total,
        rows_excluded=excluded,
        exclusion_reasons=reasons,
    )


# --------------------------------------------------------------------------
# Orders
# --------------------------------------------------------------------------

def transform_orders(df: pd.DataFrame, valid_customer_ids: set[int]) -> TransformResult:
    """
    Clean order records:
    1. Parse timestamps to UTC (handles ISO 8601 + slash formats)
    2. Remove orders with invalid status
    3. Remove orphaned orders (customer_id not in valid set)
    """
    total = len(df)
    reasons = {}
    log.info("Transforming %d orders", total)

    out = df.copy()

    # Parse timestamps — pd.to_datetime with format='mixed' handles most cases
    out["order_ts"] = pd.to_datetime(out["order_ts"], utc=True, format="mixed")

    # Fallback for anything that didn't parse (e.g. slash-separated dates)
    unparsed = out["order_ts"].isna()
    if unparsed.any():
        raw = df.loc[unparsed, "order_ts"]
        # Try common slash formats
        for fmt in ["%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y",
                    "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"]:
            still_bad = out["order_ts"].isna()
            if not still_bad.any():
                break
            out.loc[still_bad, "order_ts"] = pd.to_datetime(
                raw[still_bad], format=fmt, errors="coerce", utc=True
            )

        # Anything still unparseable gets dropped
        still_bad = out["order_ts"].isna()
        n_bad = int(still_bad.sum())
        if n_bad:
            reasons["unparseable_timestamp"] = n_bad
            log.warning("Dropping %d orders with unparseable timestamps", n_bad)
            out = out[~still_bad]

    # Remove invalid statuses
    bad_status = ~out["status"].isin(ALLOWED_STATUSES)
    n_bad = int(bad_status.sum())
    if n_bad:
        reasons["invalid_status"] = n_bad
        for _, row in out[bad_status].iterrows():
            log.warning("Dropping order %s: invalid status '%s'", row["order_id"], row["status"])
    out = out[~bad_status]

    # Remove orphaned orders (customer doesn't exist)
    orphaned = ~out["customer_id"].isin(valid_customer_ids)
    n_orphan = int(orphaned.sum())
    if n_orphan:
        reasons["orphaned_customer_id"] = n_orphan
        for _, row in out[orphaned].iterrows():
            log.warning("Dropping order %s: customer_id %s not found", row["order_id"], row["customer_id"])
    out = out[~orphaned]

    excluded = total - len(out)
    log.info("Orders: %d in, %d excluded, %d out", total, excluded, len(out))

    return TransformResult(
        data=out.reset_index(drop=True),
        rows_read=total,
        rows_excluded=excluded,
        exclusion_reasons=reasons,
    )


# --------------------------------------------------------------------------
# Order Items
# --------------------------------------------------------------------------

def transform_order_items(df: pd.DataFrame, valid_order_ids: set[int]) -> TransformResult:
    """
    Clean order item records:
    1. Cast quantity/price to numeric
    2. Remove items with non-positive quantity or price
    3. Remove orphaned items (order_id not in valid set)
    """
    total = len(df)
    reasons = {}
    log.info("Transforming %d order items", total)

    out = df.copy()

    # Coerce to numeric — anything non-numeric becomes NaN
    out["quantity"] = pd.to_numeric(out["quantity"], errors="coerce")
    out["unit_price"] = pd.to_numeric(out["unit_price"], errors="coerce")

    # Remove non-positive quantity
    bad_qty = out["quantity"].isna() | (out["quantity"] <= 0)
    n_bad = int(bad_qty.sum())
    if n_bad:
        reasons["non_positive_quantity"] = n_bad
        for _, row in out[bad_qty].iterrows():
            log.warning("Dropping item: quantity=%s for order %s", row["quantity"], row["order_id"])
    out = out[~bad_qty]

    # Remove non-positive price
    bad_price = out["unit_price"].isna() | (out["unit_price"] <= 0)
    n_bad = int(bad_price.sum())
    if n_bad:
        reasons["non_positive_unit_price"] = n_bad
        for _, row in out[bad_price].iterrows():
            log.warning("Dropping item: unit_price=%s for order %s", row["unit_price"], row["order_id"])
    out = out[~bad_price]

    # Final type cleanup
    out["quantity"] = out["quantity"].astype(int)
    out["unit_price"] = out["unit_price"].round(2)

    # Remove orphaned items
    orphaned = ~out["order_id"].isin(valid_order_ids)
    n_orphan = int(orphaned.sum())
    if n_orphan:
        reasons["orphaned_order_id"] = n_orphan
        for _, row in out[orphaned].iterrows():
            log.warning("Dropping item: order_id %s not found", row["order_id"])
    out = out[~orphaned]

    excluded = total - len(out)
    log.info("Order items: %d in, %d excluded, %d out", total, excluded, len(out))

    return TransformResult(
        data=out.reset_index(drop=True),
        rows_read=total,
        rows_excluded=excluded,
        exclusion_reasons=reasons,
    )

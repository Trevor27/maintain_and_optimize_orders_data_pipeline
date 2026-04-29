"""Property-based tests for the transform module.

Uses Hypothesis to verify correctness properties across random inputs:
- Emails are always lowercased
- Duplicate emails keep the earliest signup date
- Emails without @ are excluded
- Timestamps are parsed to UTC correctly
- Invalid order statuses are excluded
- Orphaned orders/items are excluded
- Non-positive quantity/price items are excluded
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta

import pandas as pd
import pytest
from hypothesis import given, settings, assume
from hypothesis import strategies as st

from etl.transform import (
    TransformResult,
    transform_customers,
    transform_orders,
    transform_order_items,
    ALLOWED_STATUSES,
)


# ---------------------------------------------------------------------------
# Strategies — reusable random data generators
# ---------------------------------------------------------------------------

_email_local = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789._"),
    min_size=1, max_size=20,
).filter(lambda s: s[0].isalnum() and s[-1].isalnum())

_email_domain = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789"),
    min_size=1, max_size=10,
)

_valid_email = st.builds(
    lambda local, domain, tld: f"{local}@{domain}.{tld}",
    local=_email_local,
    domain=_email_domain,
    tld=st.sampled_from(["com", "org", "net", "io", "co"]),
)

# Alternating upper/lower case for normalization testing
_mixed_case_email = _valid_email.map(
    lambda e: "".join(c.upper() if i % 2 == 0 else c.lower() for i, c in enumerate(e))
)

# Strings guaranteed to NOT contain @
_no_at_string = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "P"), blacklist_characters="@"),
    min_size=1, max_size=30,
).filter(lambda s: "@" not in s)

_signup_date = st.dates(min_value=datetime(2000, 1, 1).date(), max_value=datetime(2025, 12, 31).date())
_pos_int = st.integers(min_value=1, max_value=100_000)
_pos_quantity = st.integers(min_value=1, max_value=10_000)
_pos_price = st.floats(min_value=0.01, max_value=99999.99, allow_nan=False, allow_infinity=False)
_non_pos_quantity = st.integers(min_value=-1000, max_value=0)
_non_pos_price = st.floats(min_value=-9999.99, max_value=0.0, allow_nan=False, allow_infinity=False)
_tz_offset_hours = st.integers(min_value=-12, max_value=14)

_invalid_status = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz_"),
    min_size=1, max_size=20,
).filter(lambda s: s not in ALLOWED_STATUSES)


# ---------------------------------------------------------------------------
# Email normalization — emails should always come out lowercase
# ---------------------------------------------------------------------------

class TestEmailNormalization:

    @given(email=_mixed_case_email, cid=_pos_int, date=_signup_date)
    @settings(max_examples=100)
    def test_email_lowercased(self, email, cid, date):
        df = pd.DataFrame({
            "customer_id": [cid], "email": [email], "full_name": ["Test"],
            "signup_date": [str(date)], "country_code": ["US"], "is_active": [True],
        })
        result = transform_customers(df)
        assert len(result.data) == 1
        assert result.data.iloc[0]["email"] == email.lower()


# ---------------------------------------------------------------------------
# Deduplication — duplicate emails keep the earliest signup date
# ---------------------------------------------------------------------------

class TestEmailDeduplication:

    @given(email=_valid_email, date1=_signup_date, date2=_signup_date,
           cid1=_pos_int, cid2=_pos_int)
    @settings(max_examples=100)
    def test_keeps_earliest_signup(self, email, date1, date2, cid1, cid2):
        assume(cid1 != cid2)
        assume(date1 != date2)

        df = pd.DataFrame({
            "customer_id": [cid1, cid2],
            "email": [email.lower(), email.upper()],
            "full_name": ["User One", "User Two"],
            "signup_date": [str(date1), str(date2)],
            "country_code": ["US", "GB"],
            "is_active": [True, True],
        })
        result = transform_customers(df)
        assert len(result.data) == 1

        earliest = min(date1, date2)
        kept_date = pd.Timestamp(result.data.iloc[0]["signup_date"]).date()
        assert kept_date == earliest
        assert result.exclusion_reasons.get("duplicate_email", 0) == 1


# ---------------------------------------------------------------------------
# Invalid email — missing @ should be excluded
# ---------------------------------------------------------------------------

class TestInvalidEmailExclusion:

    @given(bad_email=_no_at_string, cid=_pos_int, date=_signup_date)
    @settings(max_examples=100)
    def test_no_at_sign_excluded(self, bad_email, cid, date):
        df = pd.DataFrame({
            "customer_id": [cid], "email": [bad_email], "full_name": ["Test"],
            "signup_date": [str(date)], "country_code": ["US"], "is_active": [True],
        })
        result = transform_customers(df)
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("invalid_email", 0) == 1


# ---------------------------------------------------------------------------
# Timestamp parsing — should produce UTC timestamps preserving the instant
# ---------------------------------------------------------------------------

class TestTimestampParsing:

    @given(dt=st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2030, 12, 31)),
           offset_hours=_tz_offset_hours, order_id=_pos_int, customer_id=_pos_int)
    @settings(max_examples=100)
    def test_iso8601_with_offset(self, dt, offset_hours, order_id, customer_id):
        """ISO 8601 with timezone offset should be converted to UTC correctly."""
        tz = timezone(timedelta(hours=offset_hours))
        aware_dt = dt.replace(tzinfo=tz)
        expected_utc = aware_dt.astimezone(timezone.utc)

        df = pd.DataFrame({
            "order_id": [order_id], "customer_id": [customer_id],
            "order_ts": [aware_dt.isoformat()], "status": ["placed"],
            "total_amount": [100.00], "currency": ["USD"],
        })
        result = transform_orders(df, valid_customer_ids={customer_id})
        assert len(result.data) == 1

        parsed = result.data.iloc[0]["order_ts"]
        assert parsed.tzinfo is not None
        assert abs((parsed - pd.Timestamp(expected_utc)).total_seconds()) < 1

    @given(dt=st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2030, 12, 31)),
           order_id=_pos_int, customer_id=_pos_int)
    @settings(max_examples=100)
    def test_iso8601_without_tz_treated_as_utc(self, dt, order_id, customer_id):
        """Timestamps without timezone info should be treated as UTC."""
        ts_str = dt.strftime("%Y-%m-%dT%H:%M:%S")

        df = pd.DataFrame({
            "order_id": [order_id], "customer_id": [customer_id],
            "order_ts": [ts_str], "status": ["shipped"],
            "total_amount": [50.00], "currency": ["EUR"],
        })
        result = transform_orders(df, valid_customer_ids={customer_id})
        assert len(result.data) == 1

        parsed = result.data.iloc[0]["order_ts"]
        assert parsed.tzinfo is not None
        assert abs((parsed - pd.Timestamp(dt, tz="UTC")).total_seconds()) < 1


# ---------------------------------------------------------------------------
# Invalid order status — should be excluded
# ---------------------------------------------------------------------------

class TestInvalidStatusExclusion:

    @given(bad_status=_invalid_status, order_id=_pos_int, customer_id=_pos_int)
    @settings(max_examples=100)
    def test_bad_status_excluded(self, bad_status, order_id, customer_id):
        df = pd.DataFrame({
            "order_id": [order_id], "customer_id": [customer_id],
            "order_ts": ["2024-01-15T10:00:00Z"], "status": [bad_status],
            "total_amount": [100.00], "currency": ["USD"],
        })
        result = transform_orders(df, valid_customer_ids={customer_id})
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("invalid_status", 0) == 1


# ---------------------------------------------------------------------------
# Orphan orders — customer_id not in valid set
# ---------------------------------------------------------------------------

class TestOrphanOrderExclusion:

    @given(order_id=_pos_int, orphan_cid=_pos_int,
           valid_cids=st.frozensets(_pos_int, min_size=1, max_size=10))
    @settings(max_examples=100)
    def test_orphan_order_excluded(self, order_id, orphan_cid, valid_cids):
        assume(orphan_cid not in valid_cids)

        df = pd.DataFrame({
            "order_id": [order_id], "customer_id": [orphan_cid],
            "order_ts": ["2024-01-15T10:00:00Z"], "status": ["placed"],
            "total_amount": [100.00], "currency": ["USD"],
        })
        result = transform_orders(df, valid_customer_ids=set(valid_cids))
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("orphaned_customer_id", 0) == 1


# ---------------------------------------------------------------------------
# Non-positive quantity/price — should be excluded
# ---------------------------------------------------------------------------

class TestNonPositiveExclusion:

    @given(order_id=_pos_int, bad_qty=_non_pos_quantity, price=_pos_price)
    @settings(max_examples=100)
    def test_non_positive_quantity(self, order_id, bad_qty, price):
        df = pd.DataFrame({
            "order_id": [order_id], "line_no": [1], "sku": ["SKU001"],
            "quantity": [bad_qty], "unit_price": [price], "category": ["electronics"],
        })
        result = transform_order_items(df, valid_order_ids={order_id})
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("non_positive_quantity", 0) == 1

    @given(order_id=_pos_int, qty=_pos_quantity, bad_price=_non_pos_price)
    @settings(max_examples=100)
    def test_non_positive_price(self, order_id, qty, bad_price):
        df = pd.DataFrame({
            "order_id": [order_id], "line_no": [1], "sku": ["SKU001"],
            "quantity": [qty], "unit_price": [bad_price], "category": ["electronics"],
        })
        result = transform_order_items(df, valid_order_ids={order_id})
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("non_positive_unit_price", 0) == 1


# ---------------------------------------------------------------------------
# Orphan order items — order_id not in valid set
# ---------------------------------------------------------------------------

class TestOrphanOrderItemExclusion:

    @given(orphan_oid=_pos_int, valid_oids=st.frozensets(_pos_int, min_size=1, max_size=10),
           qty=_pos_quantity, price=_pos_price)
    @settings(max_examples=100)
    def test_orphan_item_excluded(self, orphan_oid, valid_oids, qty, price):
        assume(orphan_oid not in valid_oids)

        df = pd.DataFrame({
            "order_id": [orphan_oid], "line_no": [1], "sku": ["SKU001"],
            "quantity": [qty], "unit_price": [price], "category": ["electronics"],
        })
        result = transform_order_items(df, valid_order_ids=set(valid_oids))
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("orphaned_order_id", 0) == 1

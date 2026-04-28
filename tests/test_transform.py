"""Property-based and unit tests for etl/transform.py.

Tests cover correctness properties 4-11 from the design document:
- Property 4: Email normalization to lowercase
- Property 5: Email deduplication keeps earliest signup date
- Property 6: Invalid email exclusion (missing @)
- Property 7: Timestamp parsing preserves instant
- Property 8: Invalid order status exclusion
- Property 9: Orphan order exclusion
- Property 10: Non-positive quantity or price exclusion
- Property 11: Orphan order item exclusion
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

# Alias for test compatibility
ALLOWED_ORDER_STATUSES = ALLOWED_STATUSES


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

# Email local part: at least 1 alphanumeric char
_email_local = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789._"),
    min_size=1,
    max_size=20,
).filter(lambda s: s[0].isalnum() and s[-1].isalnum())

# Email domain: at least 1 alphanumeric char + dot + tld
_email_domain = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789"),
    min_size=1,
    max_size=10,
)

_valid_email = st.builds(
    lambda local, domain, tld: f"{local}@{domain}.{tld}",
    local=_email_local,
    domain=_email_domain,
    tld=st.sampled_from(["com", "org", "net", "io", "co"]),
)

# Email with mixed case for normalization testing
_mixed_case_email = _valid_email.map(
    lambda e: "".join(
        c.upper() if i % 2 == 0 else c.lower() for i, c in enumerate(e)
    )
)

# Strings that do NOT contain @
_no_at_string = st.text(
    alphabet=st.characters(
        whitelist_categories=("L", "N", "P"),
        blacklist_characters="@",
    ),
    min_size=1,
    max_size=30,
).filter(lambda s: "@" not in s)

# Dates for signup_date
_signup_date = st.dates(
    min_value=datetime(2000, 1, 1).date(),
    max_value=datetime(2025, 12, 31).date(),
)

# Valid order statuses
_valid_status = st.sampled_from(sorted(ALLOWED_ORDER_STATUSES))

# Invalid order statuses: strings not in the allowed set
_invalid_status = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz_"),
    min_size=1,
    max_size=20,
).filter(lambda s: s not in ALLOWED_ORDER_STATUSES)

# Positive integers for IDs
_pos_int = st.integers(min_value=1, max_value=100_000)

# Positive quantity and price
_pos_quantity = st.integers(min_value=1, max_value=10_000)
_pos_price = st.floats(min_value=0.01, max_value=99999.99, allow_nan=False, allow_infinity=False)

# Non-positive quantity (zero or negative)
_non_pos_quantity = st.integers(min_value=-1000, max_value=0)

# Non-positive price (zero or negative)
_non_pos_price = st.floats(min_value=-9999.99, max_value=0.0, allow_nan=False, allow_infinity=False)

# Timezone offsets for timestamp testing
_tz_offset_hours = st.integers(min_value=-12, max_value=14)


# ---------------------------------------------------------------------------
# Property 4: Email normalization to lowercase
# **Validates: Requirements 3.2**
# ---------------------------------------------------------------------------


class TestProperty4EmailNormalization:
    """Property 4: Email normalization to lowercase.

    For any customer record with a non-empty email string containing @,
    after transform_customers the email in the output should equal the
    original email converted to lowercase.
    """

    @given(email=_mixed_case_email, cid=_pos_int, date=_signup_date)
    @settings(max_examples=100)
    def test_email_normalized_to_lowercase(self, email, cid, date):
        """Property 4: Email normalization to lowercase.

        **Validates: Requirements 3.2**
        """
        df = pd.DataFrame(
            {
                "customer_id": [cid],
                "email": [email],
                "full_name": ["Test User"],
                "signup_date": [str(date)],
                "country_code": ["US"],
                "is_active": [True],
            }
        )
        result = transform_customers(df)
        assert len(result.data) == 1
        assert result.data.iloc[0]["email"] == email.lower()


# ---------------------------------------------------------------------------
# Property 5: Email deduplication keeps earliest signup date
# **Validates: Requirements 3.3**
# ---------------------------------------------------------------------------


class TestProperty5EmailDeduplication:
    """Property 5: Email deduplication keeps earliest signup date.

    For any set of customer records where two or more share the same email
    (case-insensitive), transform_customers should retain only the record
    with the earliest signup_date and exclude the rest.
    """

    @given(
        email=_valid_email,
        date1=_signup_date,
        date2=_signup_date,
        cid1=_pos_int,
        cid2=_pos_int,
    )
    @settings(max_examples=100)
    def test_dedup_keeps_earliest_signup(self, email, date1, date2, cid1, cid2):
        """Property 5: Email deduplication keeps earliest signup date.

        **Validates: Requirements 3.3**
        """
        assume(cid1 != cid2)
        assume(date1 != date2)

        df = pd.DataFrame(
            {
                "customer_id": [cid1, cid2],
                "email": [email.lower(), email.upper()],
                "full_name": ["User One", "User Two"],
                "signup_date": [str(date1), str(date2)],
                "country_code": ["US", "GB"],
                "is_active": [True, True],
            }
        )
        result = transform_customers(df)
        assert len(result.data) == 1

        earliest = min(date1, date2)
        kept_date = pd.Timestamp(result.data.iloc[0]["signup_date"]).date()
        assert kept_date == earliest
        assert result.exclusion_reasons.get("duplicate_email", 0) == 1


# ---------------------------------------------------------------------------
# Property 6: Invalid email exclusion (missing @)
# **Validates: Requirements 3.4**
# ---------------------------------------------------------------------------


class TestProperty6InvalidEmailExclusion:
    """Property 6: Invalid email exclusion.

    For any customer record whose email does not contain the @ character,
    transform_customers should exclude that record from the output DataFrame.
    """

    @given(bad_email=_no_at_string, cid=_pos_int, date=_signup_date)
    @settings(max_examples=100)
    def test_email_without_at_excluded(self, bad_email, cid, date):
        """Property 6: Invalid email exclusion (missing @).

        **Validates: Requirements 3.4**
        """
        df = pd.DataFrame(
            {
                "customer_id": [cid],
                "email": [bad_email],
                "full_name": ["Test User"],
                "signup_date": [str(date)],
                "country_code": ["US"],
                "is_active": [True],
            }
        )
        result = transform_customers(df)
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("invalid_email", 0) == 1


# ---------------------------------------------------------------------------
# Property 7: Timestamp parsing preserves instant
# **Validates: Requirements 4.2**
# ---------------------------------------------------------------------------


class TestProperty7TimestampParsing:
    """Property 7: Timestamp parsing preserves instant.

    For any valid datetime instant, formatting it as ISO 8601 with timezone
    offset, ISO 8601 without timezone, or slash-separated date format, and
    then parsing with transform_orders should produce a timezone-aware UTC
    timestamp representing the same instant.
    """

    @given(
        dt=st.datetimes(
            min_value=datetime(2000, 1, 1),
            max_value=datetime(2030, 12, 31),
        ),
        offset_hours=_tz_offset_hours,
        order_id=_pos_int,
        customer_id=_pos_int,
    )
    @settings(max_examples=100)
    def test_iso8601_with_offset_preserves_instant(
        self, dt, offset_hours, order_id, customer_id
    ):
        """Property 7: Timestamp parsing preserves instant (ISO 8601 with offset).

        **Validates: Requirements 4.2**
        """
        tz = timezone(timedelta(hours=offset_hours))
        aware_dt = dt.replace(tzinfo=tz)
        expected_utc = aware_dt.astimezone(timezone.utc)

        # Format as ISO 8601 with offset
        ts_str = aware_dt.isoformat()

        df = pd.DataFrame(
            {
                "order_id": [order_id],
                "customer_id": [customer_id],
                "order_ts": [ts_str],
                "status": ["placed"],
                "total_amount": [100.00],
                "currency": ["USD"],
            }
        )
        result = transform_orders(df, valid_customer_ids={customer_id})
        assert len(result.data) == 1

        parsed_ts = result.data.iloc[0]["order_ts"]
        assert parsed_ts.tzinfo is not None
        # Compare as UTC timestamps (within 1 second tolerance for rounding)
        assert abs((parsed_ts - pd.Timestamp(expected_utc)).total_seconds()) < 1

    @given(
        dt=st.datetimes(
            min_value=datetime(2000, 1, 1),
            max_value=datetime(2030, 12, 31),
        ),
        order_id=_pos_int,
        customer_id=_pos_int,
    )
    @settings(max_examples=100)
    def test_iso8601_without_tz_treated_as_utc(
        self, dt, order_id, customer_id
    ):
        """Property 7: Timestamp parsing preserves instant (ISO 8601 without tz = UTC).

        **Validates: Requirements 4.2**
        """
        # Format without timezone info — should be treated as UTC
        ts_str = dt.strftime("%Y-%m-%dT%H:%M:%S")

        df = pd.DataFrame(
            {
                "order_id": [order_id],
                "customer_id": [customer_id],
                "order_ts": [ts_str],
                "status": ["shipped"],
                "total_amount": [50.00],
                "currency": ["EUR"],
            }
        )
        result = transform_orders(df, valid_customer_ids={customer_id})
        assert len(result.data) == 1

        parsed_ts = result.data.iloc[0]["order_ts"]
        assert parsed_ts.tzinfo is not None
        expected = pd.Timestamp(dt, tz="UTC")
        assert abs((parsed_ts - expected).total_seconds()) < 1


# ---------------------------------------------------------------------------
# Property 8: Invalid order status exclusion
# **Validates: Requirements 4.3**
# ---------------------------------------------------------------------------


class TestProperty8InvalidStatusExclusion:
    """Property 8: Invalid order status exclusion.

    For any order record whose status value is not in the allowed set,
    transform_orders should exclude that record from the output DataFrame.
    """

    @given(
        bad_status=_invalid_status,
        order_id=_pos_int,
        customer_id=_pos_int,
    )
    @settings(max_examples=100)
    def test_invalid_status_excluded(self, bad_status, order_id, customer_id):
        """Property 8: Invalid order status exclusion.

        **Validates: Requirements 4.3**
        """
        df = pd.DataFrame(
            {
                "order_id": [order_id],
                "customer_id": [customer_id],
                "order_ts": ["2024-01-15T10:00:00Z"],
                "status": [bad_status],
                "total_amount": [100.00],
                "currency": ["USD"],
            }
        )
        result = transform_orders(df, valid_customer_ids={customer_id})
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("invalid_status", 0) == 1


# ---------------------------------------------------------------------------
# Property 9: Orphan order exclusion
# **Validates: Requirements 4.4**
# ---------------------------------------------------------------------------


class TestProperty9OrphanOrderExclusion:
    """Property 9: Orphan order exclusion.

    For any order record whose customer_id is not present in the provided
    set of valid customer IDs, transform_orders should exclude that record.
    """

    @given(
        order_id=_pos_int,
        orphan_cid=_pos_int,
        valid_cids=st.frozensets(_pos_int, min_size=1, max_size=10),
    )
    @settings(max_examples=100)
    def test_orphan_order_excluded(self, order_id, orphan_cid, valid_cids):
        """Property 9: Orphan order exclusion.

        **Validates: Requirements 4.4**
        """
        assume(orphan_cid not in valid_cids)

        df = pd.DataFrame(
            {
                "order_id": [order_id],
                "customer_id": [orphan_cid],
                "order_ts": ["2024-01-15T10:00:00Z"],
                "status": ["placed"],
                "total_amount": [100.00],
                "currency": ["USD"],
            }
        )
        result = transform_orders(df, valid_customer_ids=set(valid_cids))
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("orphaned_customer_id", 0) == 1


# ---------------------------------------------------------------------------
# Property 10: Non-positive quantity or price exclusion
# **Validates: Requirements 5.3, 5.4**
# ---------------------------------------------------------------------------


class TestProperty10NonPositiveExclusion:
    """Property 10: Non-positive quantity or price exclusion for order items.

    For any order item record where quantity <= 0 OR unit_price <= 0,
    transform_order_items should exclude that record.
    """

    @given(
        order_id=_pos_int,
        bad_qty=_non_pos_quantity,
        price=_pos_price,
    )
    @settings(max_examples=100)
    def test_non_positive_quantity_excluded(self, order_id, bad_qty, price):
        """Property 10: Non-positive quantity exclusion.

        **Validates: Requirements 5.3**
        """
        df = pd.DataFrame(
            {
                "order_id": [order_id],
                "line_no": [1],
                "sku": ["SKU001"],
                "quantity": [bad_qty],
                "unit_price": [price],
                "category": ["electronics"],
            }
        )
        result = transform_order_items(df, valid_order_ids={order_id})
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("non_positive_quantity", 0) == 1

    @given(
        order_id=_pos_int,
        qty=_pos_quantity,
        bad_price=_non_pos_price,
    )
    @settings(max_examples=100)
    def test_non_positive_price_excluded(self, order_id, qty, bad_price):
        """Property 10: Non-positive unit_price exclusion.

        **Validates: Requirements 5.4**
        """
        df = pd.DataFrame(
            {
                "order_id": [order_id],
                "line_no": [1],
                "sku": ["SKU001"],
                "quantity": [qty],
                "unit_price": [bad_price],
                "category": ["electronics"],
            }
        )
        result = transform_order_items(df, valid_order_ids={order_id})
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("non_positive_unit_price", 0) == 1


# ---------------------------------------------------------------------------
# Property 11: Orphan order item exclusion
# **Validates: Requirements 5.5**
# ---------------------------------------------------------------------------


class TestProperty11OrphanOrderItemExclusion:
    """Property 11: Orphan order item exclusion.

    For any order item record whose order_id is not present in the provided
    set of valid order IDs, transform_order_items should exclude that record.
    """

    @given(
        orphan_oid=_pos_int,
        valid_oids=st.frozensets(_pos_int, min_size=1, max_size=10),
        qty=_pos_quantity,
        price=_pos_price,
    )
    @settings(max_examples=100)
    def test_orphan_order_item_excluded(self, orphan_oid, valid_oids, qty, price):
        """Property 11: Orphan order item exclusion.

        **Validates: Requirements 5.5**
        """
        assume(orphan_oid not in valid_oids)

        df = pd.DataFrame(
            {
                "order_id": [orphan_oid],
                "line_no": [1],
                "sku": ["SKU001"],
                "quantity": [qty],
                "unit_price": [price],
                "category": ["electronics"],
            }
        )
        result = transform_order_items(df, valid_order_ids=set(valid_oids))
        assert len(result.data) == 0
        assert result.exclusion_reasons.get("orphaned_order_id", 0) == 1

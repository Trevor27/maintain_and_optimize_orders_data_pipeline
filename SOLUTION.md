# Solution Design Document

This document describes the design decisions, transformation logic, trade-offs, and assumptions behind the Orders Data Pipeline.

## Schema Design

### Tables

The database uses three tables with strict referential integrity:

| Table | Primary Key | Foreign Keys |
|---|---|---|
| `customers` | `customer_id` (INTEGER) | — |
| `orders` | `order_id` (BIGINT) | `customer_id` → `customers` |
| `order_items` | (`order_id`, `line_no`) composite | `order_id` → `orders` |

**Key constraints:**

- **Email uniqueness** — enforced via a unique index on `lower(email)` rather than a plain `UNIQUE` constraint on the column. This prevents case-variant duplicates at the database level without requiring PostgreSQL extensions (e.g. `citext`).
- **Order status** — a `CHECK` constraint limits `status` to `placed`, `shipped`, `cancelled`, and `refunded`. This is simpler than a lookup table and sufficient for a fixed, small set of values.
- **Positive values** — `CHECK` constraints on `order_items` enforce `quantity > 0` and `unit_price > 0`, providing a database-level safety net beyond the application-layer validation.

### Trade-offs

- **DROP + CREATE vs. migrations:** The `init` command drops and recreates all tables, making it simple and repeatable but destructive. This is appropriate for a pipeline that reloads from source files. A production system would use incremental migrations.
- **No partitioning:** Tables are not partitioned. For the expected data volumes this is fine; partitioning by date on `orders` would be a natural next step at scale.
- **TEXT over ENUM for status:** Using `TEXT` with a `CHECK` constraint is more portable and easier to modify than a PostgreSQL `ENUM` type, which requires `ALTER TYPE` to add values.

## Analytics Views

Three standard (non-materialized) SQL views provide common analytics:

- **`daily_order_metrics`** — aggregates orders by date, returning `order_date`, `orders_count`, `total_revenue`, and `average_order_value`.
- **`top_customers_by_spend`** — uses a CTE to rank customers by lifetime spend and returns the top 10 with `customer_id`, `full_name`, `email`, and `total_spent`.
- **`top_skus`** — uses a CTE to rank SKUs by total revenue (`quantity × unit_price`), returning the top 10 with `sku`, `category`, `total_revenue`, and `total_units_sold`.

Views are non-materialized so they always reflect current data. For large datasets, materialized views with periodic refresh would improve query performance.

## Data Quality Views

Four views surface data quality issues for monitoring:

- **`dq_duplicate_emails`** — customers sharing the same lowercase email (should be empty after ETL deduplication, but useful for auditing raw loads).
- **`dq_orphan_orders`** — orders referencing `customer_id` values not present in the `customers` table.
- **`dq_invalid_order_items`** — order items with non-positive `quantity` or `unit_price`.
- **`dq_invalid_order_status`** — orders with `status` values outside the allowed set.

These views query the loaded data directly. After a clean ETL run they should return zero rows; non-empty results indicate either a transformation bug or data loaded through a different path.

## Transformation Logic

### Email Normalization

All customer emails are converted to lowercase using `str.lower()`. This ensures consistent matching and deduplication. The unique index on `lower(email)` in the database provides a second layer of enforcement.

### Email Deduplication

When multiple customer records share the same email (after lowercasing), only the record with the earliest `signup_date` is kept. The implementation sorts by `signup_date` ascending (NULLs last) and drops duplicates on the `email` column, keeping the first occurrence.

### Invalid Email Exclusion

Emails are validated with a simple check for the presence of the `@` character. Records without `@` in the email are excluded and logged as warnings. This is intentionally minimal — a production system might use a regex or a dedicated validation library, but the requirement specifies only the `@` check.

### Timestamp Parsing

Order timestamps (`order_ts`) are parsed into timezone-aware UTC values using a multi-step approach:

1. **Primary:** `pd.to_datetime(series, utc=True, format='mixed')` handles ISO 8601 with timezone offsets, ISO 8601 without timezone (treated as UTC), and many common formats automatically.
2. **Fallback:** Any values that remain `NaT` after the primary parse are retried against explicit format patterns: `%m/%d/%Y %H:%M:%S`, `%m/%d/%Y %H:%M`, `%m/%d/%Y`, `%d/%m/%Y %H:%M:%S`, `%d/%m/%Y`, `%Y/%m/%d %H:%M:%S`, `%Y/%m/%d`.
3. **Exclusion:** Records with timestamps that cannot be parsed by any method are excluded and logged.

### Status Validation

Orders with a `status` value not in `{placed, shipped, cancelled, refunded}` are excluded. The check is case-sensitive — the source data is expected to use lowercase values.

### Orphan Exclusion

- Orders referencing a `customer_id` not present in the cleaned customer dataset are excluded.
- Order items referencing an `order_id` not present in the cleaned orders dataset are excluded.

This ensures foreign key constraints will not be violated during loading.

### Non-Positive Value Exclusion

Order items with `quantity ≤ 0` or `unit_price ≤ 0` are excluded. Values are cast to numeric types first; non-numeric values are coerced to `NaN` and treated as invalid.

## Loading Strategy

### Primary: Client-Side COPY

Data is loaded using psycopg v3's client-side `COPY ... FROM STDIN` protocol. The loader iterates over DataFrame rows and calls `copy.write_row()` for each tuple. This avoids writing temporary files to disk and streams data directly from the Python process to PostgreSQL over the connection.

### Fallback: Batched INSERT

If `COPY` fails for any reason (e.g. a type mismatch or connection issue), the loader falls back to batched `INSERT` statements using `executemany` with a batch size of 1000 rows. A warning is logged explaining the fallback.

### Transaction Atomicity

All three tables are loaded within a single database transaction. The connection is opened with `autocommit=False`, and `commit()` is called only after customers, orders, and order items have all loaded successfully. If any table load fails, the entire transaction is rolled back — the database never contains partially loaded data.

### Load Order

Tables are loaded in foreign key dependency order:

1. `customers` (no dependencies)
2. `orders` (depends on `customers`)
3. `order_items` (depends on `orders`)

## Assumptions

- **Email validation is minimal:** Only the presence of `@` is checked. No regex or DNS validation is performed.
- **Timestamps without timezone are treated as UTC:** When a timestamp string has no timezone indicator, it is interpreted as UTC rather than local time.
- **Pipeline is idempotent via init:** Running `python main.py init` followed by `python main.py run` produces a clean state. The `init` command drops and recreates all tables, so repeated runs start fresh.
- **Status values are case-sensitive:** The allowed status set uses lowercase values. Source data with uppercase or mixed-case statuses will be excluded.
- **Deduplication uses signup_date only:** When multiple records share an email, the earliest `signup_date` wins regardless of other column values. Records with `NULL` signup dates are deprioritized (sorted last).
- **No incremental/upsert loading:** The pipeline performs a full load each time. There is no merge or upsert logic — the `init` command clears the target tables before each run.
- **Single-machine execution:** The pipeline is designed to run on a single machine. There is no distributed processing or parallel loading.

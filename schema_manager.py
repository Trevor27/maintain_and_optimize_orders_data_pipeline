"""
Schema manager — creates/recreates all tables, indexes, and views.

Uses raw SQL via psycopg v3. No ORM.
"""

import logging
import psycopg

log = logging.getLogger(__name__)


def create_schema(conn: psycopg.Connection) -> None:
    """Drop everything and recreate from scratch."""
    with conn.cursor() as cur:
        # Drop in reverse dependency order
        cur.execute("DROP TABLE IF EXISTS order_items CASCADE")
        cur.execute("DROP TABLE IF EXISTS orders CASCADE")
        cur.execute("DROP TABLE IF EXISTS customers CASCADE")

        _create_tables(cur)
        _create_analytics_views(cur)
        _create_dq_views(cur)

    conn.commit()
    log.info("Schema created successfully")


def _create_tables(cur: psycopg.Cursor) -> None:
    """Create the three core tables with all constraints."""

    cur.execute("""
        CREATE TABLE customers (
            customer_id  INTEGER PRIMARY KEY,
            email        TEXT NOT NULL,
            full_name    TEXT NOT NULL,
            signup_date  DATE,
            country_code CHAR(2),
            is_active    BOOLEAN NOT NULL
        )
    """)

    # Case-insensitive email uniqueness without needing citext extension
    cur.execute("""
        CREATE UNIQUE INDEX idx_customers_email_lower
        ON customers (lower(email))
    """)

    cur.execute("""
        CREATE TABLE orders (
            order_id     BIGINT PRIMARY KEY,
            customer_id  INTEGER NOT NULL REFERENCES customers(customer_id),
            order_ts     TIMESTAMPTZ NOT NULL,
            status       TEXT NOT NULL
                         CHECK (status IN ('placed', 'shipped', 'cancelled', 'refunded')),
            total_amount NUMERIC(12,2) NOT NULL,
            currency     CHAR(3) NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE order_items (
            order_id   BIGINT NOT NULL REFERENCES orders(order_id),
            line_no    INTEGER NOT NULL,
            sku        TEXT NOT NULL,
            quantity   INTEGER NOT NULL CHECK (quantity > 0),
            unit_price NUMERIC(12,2) NOT NULL CHECK (unit_price > 0),
            category   TEXT,
            PRIMARY KEY (order_id, line_no)
        )
    """)


def _create_analytics_views(cur: psycopg.Cursor) -> None:
    """Standard views for common analytics queries."""

    # Daily metrics — simple GROUP BY on date
    cur.execute("""
        CREATE OR REPLACE VIEW daily_order_metrics AS
        SELECT
            order_ts::date AS order_date,
            COUNT(*) AS orders_count,
            SUM(total_amount) AS total_revenue,
            ROUND(AVG(total_amount), 2) AS average_order_value
        FROM orders
        GROUP BY order_ts::date
        ORDER BY order_date
    """)

    # Top 10 customers by lifetime spend — CTE for clarity
    cur.execute("""
        CREATE OR REPLACE VIEW top_customers_by_spend AS
        WITH spend AS (
            SELECT o.customer_id, c.full_name, c.email,
                   SUM(o.total_amount) AS total_spent
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            GROUP BY o.customer_id, c.full_name, c.email
        )
        SELECT customer_id, full_name, email, total_spent
        FROM spend
        ORDER BY total_spent DESC
        LIMIT 10
    """)

    # Top 10 SKUs by revenue
    cur.execute("""
        CREATE OR REPLACE VIEW top_skus AS
        WITH sku_stats AS (
            SELECT sku, category,
                   SUM(quantity * unit_price) AS total_revenue,
                   SUM(quantity) AS total_units_sold
            FROM order_items
            GROUP BY sku, category
        )
        SELECT sku, category, total_revenue, total_units_sold
        FROM sku_stats
        ORDER BY total_revenue DESC
        LIMIT 10
    """)


def _create_dq_views(cur: psycopg.Cursor) -> None:
    """Data quality views — should return 0 rows after a clean ETL run."""

    cur.execute("""
        CREATE OR REPLACE VIEW dq_duplicate_emails AS
        SELECT lower(email) AS email, COUNT(*) AS occurrence_count
        FROM customers
        GROUP BY lower(email)
        HAVING COUNT(*) > 1
    """)

    cur.execute("""
        CREATE OR REPLACE VIEW dq_orphan_orders AS
        SELECT o.*
        FROM orders o
        LEFT JOIN customers c ON c.customer_id = o.customer_id
        WHERE c.customer_id IS NULL
    """)

    cur.execute("""
        CREATE OR REPLACE VIEW dq_invalid_order_items AS
        SELECT * FROM order_items
        WHERE quantity <= 0 OR unit_price <= 0
    """)

    cur.execute("""
        CREATE OR REPLACE VIEW dq_invalid_order_status AS
        SELECT * FROM orders
        WHERE status NOT IN ('placed', 'shipped', 'cancelled', 'refunded')
    """)

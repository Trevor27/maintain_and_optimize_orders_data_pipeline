"""
Orders Data Pipeline — CLI entry point.

Commands:
  python main.py init   — create/recreate database schema
  python main.py run    — run the full ETL pipeline
"""

import argparse
import sys
import time
import traceback

import psycopg

from config import load_config
from logger import setup_logging
from schema_manager import create_schema
from etl.ingest import ingest_customers, ingest_orders, ingest_order_items
from etl.transform import transform_customers, transform_orders, transform_order_items
from etl.load import load_dataframe


def do_init(log):
    """Set up the database schema."""
    start = time.time()
    log.info("Initializing schema...")

    cfg = load_config()
    conn = psycopg.connect(cfg.database.dsn())
    try:
        create_schema(conn)
    finally:
        conn.close()

    log.info("Schema init done in %.2fs", time.time() - start)


def do_run(log):
    """Run the full ETL pipeline."""
    t0 = time.time()
    log.info("Starting pipeline run")

    cfg = load_config()

    # --- Ingest & transform (in dependency order) ---

    # Customers first — orders depend on valid customer IDs
    log.info("Processing customers...")
    customers_raw = ingest_customers(cfg.files.customers_csv)
    customers = transform_customers(customers_raw)
    valid_customer_ids = set(customers.data["customer_id"].tolist())

    # Orders next — order items depend on valid order IDs
    log.info("Processing orders...")
    orders_raw = ingest_orders(cfg.files.orders_jsonl)
    orders = transform_orders(orders_raw, valid_customer_ids)
    valid_order_ids = set(orders.data["order_id"].tolist())

    # Order items last
    log.info("Processing order items...")
    items_raw = ingest_order_items(cfg.files.order_items_csv)
    items = transform_order_items(items_raw, valid_order_ids)

    # --- Load into Postgres (single transaction) ---
    log.info("Loading into database...")
    conn = psycopg.connect(cfg.database.dsn(), autocommit=False)
    try:
        n_customers = load_dataframe(conn, customers.data, "customers",
            ["customer_id", "email", "full_name", "signup_date", "country_code", "is_active"])

        n_orders = load_dataframe(conn, orders.data, "orders",
            ["order_id", "customer_id", "order_ts", "status", "total_amount", "currency"])

        n_items = load_dataframe(conn, items.data, "order_items",
            ["order_id", "line_no", "sku", "quantity", "unit_price", "category"])

        conn.commit()
        log.info("Committed successfully")
    except Exception:
        conn.rollback()
        log.error("Load failed, rolled back transaction")
        raise
    finally:
        conn.close()

    # Summary
    duration = time.time() - t0
    log.info(
        "Pipeline done in %.2fs — customers: %d, orders: %d, items: %d",
        duration, n_customers, n_orders, n_items,
    )


def main():
    parser = argparse.ArgumentParser(description="Orders Data Pipeline")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("init", help="Create/recreate database schema")
    sub.add_parser("run", help="Run the full ETL pipeline")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    log = setup_logging()

    try:
        if args.command == "init":
            do_init(log)
        elif args.command == "run":
            do_run(log)
    except Exception:
        log.error("Fatal error:\n%s", traceback.format_exc())
        sys.exit(1)


if __name__ == "__main__":
    main()

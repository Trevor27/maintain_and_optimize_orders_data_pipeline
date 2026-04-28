# Orders Data Pipeline

A Python ETL pipeline that ingests raw data files (CSV and JSONL), validates and transforms records, loads cleaned data into PostgreSQL, and surfaces analytics through SQL views.

## Prerequisites

- **Python 3.10+**
- **PostgreSQL** — must be running and accessible
- **pip** — Python package manager

## Installation

1. Clone the repository and navigate to the project directory.

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

   This installs:
   - `pandas` — data ingestion and transformation
   - `psycopg[binary]` — PostgreSQL driver (psycopg v3)
   - `pyyaml` — YAML configuration parsing
   - `pytest` — test runner
   - `hypothesis` — property-based testing

## Configuration

The pipeline reads configuration from `config.yaml` and supports environment variable overrides.

### config.yaml

```yaml
database:
  host: localhost
  port: 5433
  dbname: orders_pipeline
  user: postgres
  password: password

files:
  customers_csv: data/customers.csv
  orders_jsonl: data/orders.jsonl
  order_items_csv: data/order_items.csv
```

### Environment Variables

Environment variables take precedence over YAML values.

| Variable | Description |
|---|---|
| `DB_HOST` | PostgreSQL host |
| `DB_PORT` | PostgreSQL port |
| `DB_NAME` | Database name |
| `DB_USER` | Database user |
| `DB_PASSWORD` | Database password |
| `DATABASE_URL` | Full DSN string (e.g. `postgresql://user:pass@host:port/db`) |
| `CUSTOMERS_CSV` | Path to customers CSV file |
| `ORDERS_JSONL` | Path to orders JSONL file |
| `ORDER_ITEMS_CSV` | Path to order items CSV file |

`DATABASE_URL` takes precedence over individual `DB_*` variables when both are set.

## Usage

The pipeline provides two commands via `main.py`:

### Create the database schema

```bash
python main.py init
```

This drops existing tables (if present) and recreates all tables, constraints, indexes, analytics views, and data quality views. Run this before the first pipeline execution or whenever you need a clean schema.

### Run the ETL pipeline

```bash
python main.py run
```

This executes the full pipeline:

1. **Ingest** — reads `customers.csv`, `orders.jsonl`, and `order_items.csv`
2. **Transform** — validates, cleans, and deduplicates records
3. **Load** — inserts cleaned data into PostgreSQL within a single transaction

Tables are loaded in dependency order: customers → orders → order items. The transaction commits only after all three tables load successfully; any failure triggers a full rollback.

### Example workflow

```bash
# 1. Set up the database schema
python main.py init

# 2. Run the ETL pipeline
python main.py run
```

## Sample Data

The `data/` directory contains sample input files:

- `data/customers.csv` — customer records (includes edge cases: duplicate emails, missing country codes, invalid emails)
- `data/orders.jsonl` — order records in JSON Lines format (includes various timestamp formats, invalid statuses, orphaned references)
- `data/order_items.csv` — order line items (includes non-positive quantities/prices, orphaned order IDs)

## Running Tests

```bash
python -m pytest tests/ -v
```

## Project Structure

```
├── main.py                  # CLI entry point (init / run)
├── config.py                # Config loader (YAML + env overrides)
├── config.yaml              # Default configuration file
├── schema_manager.py        # DDL: tables, constraints, views
├── logger.py                # Logging setup
├── requirements.txt         # Python dependencies
├── etl/
│   ├── __init__.py
│   ├── ingest.py            # File reading (CSV, JSONL)
│   ├── transform.py         # Validation & transformation logic
│   └── load.py              # PostgreSQL loading (COPY + fallback)
├── data/
│   ├── customers.csv        # Sample input data
│   ├── orders.jsonl         # Sample input data
│   └── order_items.csv      # Sample input data
├── tests/
│   ├── test_config.py       # Configuration tests
│   ├── test_logger.py       # Logger tests
│   └── test_transform.py    # Transformation tests
├── README.md
└── SOLUTION.md
```
# maintain_and_optimize_orders_data_pipeline

"""
Config loader — reads config.yaml and allows env var overrides.

Precedence: DATABASE_URL > DB_* env vars > YAML values
"""

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yaml


class ConfigError(Exception):
    """Raised when a required config value is missing."""


@dataclass
class DatabaseConfig:
    host: str
    port: int
    dbname: str
    user: str
    password: str

    def dsn(self) -> str:
        return f"postgresql://{self.user}:{self.password}@{self.host}:{self.port}/{self.dbname}"


@dataclass
class FilesConfig:
    customers_csv: Path
    orders_jsonl: Path
    order_items_csv: Path


@dataclass
class PipelineConfig:
    database: DatabaseConfig
    files: FilesConfig


def _parse_database_url(url: str) -> dict:
    """Break a DATABASE_URL into host/port/dbname/user/password."""
    parsed = urlparse(url)
    return {
        "host": parsed.hostname or "",
        "port": parsed.port or 5432,
        "dbname": (parsed.path or "").lstrip("/"),
        "user": parsed.username or "",
        "password": parsed.password or "",
    }


def load_config(config_path: str = "config.yaml") -> PipelineConfig:
    """
    Load pipeline config from YAML + env vars.

    Env vars override YAML. DATABASE_URL overrides individual DB_* vars.
    Raises ConfigError if anything required is missing.
    """
    # Try to load the YAML file — it's fine if it doesn't exist,
    # as long as env vars cover everything
    yaml_cfg = {}
    if os.path.exists(config_path):
        with open(config_path) as f:
            yaml_cfg = yaml.safe_load(f) or {}

    yaml_db = yaml_cfg.get("database") or {}
    yaml_files = yaml_cfg.get("files") or {}

    # --- Database ---
    # DATABASE_URL wins over everything if set
    database_url = os.environ.get("DATABASE_URL")

    if database_url:
        db = _parse_database_url(database_url)
    else:
        # Individual env vars override YAML
        db = {
            "host": os.environ.get("DB_HOST") or yaml_db.get("host"),
            "port": os.environ.get("DB_PORT") or yaml_db.get("port"),
            "dbname": os.environ.get("DB_NAME") or yaml_db.get("dbname"),
            "user": os.environ.get("DB_USER") or yaml_db.get("user"),
            "password": os.environ.get("DB_PASSWORD") or yaml_db.get("password"),
        }

    # Check nothing is missing
    required_db = {
        "host": "database.host (or DB_HOST / DATABASE_URL)",
        "port": "database.port (or DB_PORT / DATABASE_URL)",
        "dbname": "database.dbname (or DB_NAME / DATABASE_URL)",
        "user": "database.user (or DB_USER / DATABASE_URL)",
        "password": "database.password (or DB_PASSWORD / DATABASE_URL)",
    }
    for key, hint in required_db.items():
        if not db.get(key) and db.get(key) != 0:
            raise ConfigError(f"Missing required configuration: {hint}")

    database = DatabaseConfig(
        host=str(db["host"]),
        port=int(db["port"]),
        dbname=str(db["dbname"]),
        user=str(db["user"]),
        password=str(db["password"]),
    )

    # --- File paths ---
    files = {
        "customers_csv": os.environ.get("CUSTOMERS_CSV") or yaml_files.get("customers_csv"),
        "orders_jsonl": os.environ.get("ORDERS_JSONL") or yaml_files.get("orders_jsonl"),
        "order_items_csv": os.environ.get("ORDER_ITEMS_CSV") or yaml_files.get("order_items_csv"),
    }

    required_files = {
        "customers_csv": "files.customers_csv (or CUSTOMERS_CSV)",
        "orders_jsonl": "files.orders_jsonl (or ORDERS_JSONL)",
        "order_items_csv": "files.order_items_csv (or ORDER_ITEMS_CSV)",
    }
    for key, hint in required_files.items():
        if not files.get(key):
            raise ConfigError(f"Missing required configuration: {hint}")

    return PipelineConfig(
        database=database,
        files=FilesConfig(
            customers_csv=Path(files["customers_csv"]),
            orders_jsonl=Path(files["orders_jsonl"]),
            order_items_csv=Path(files["order_items_csv"]),
        ),
    )

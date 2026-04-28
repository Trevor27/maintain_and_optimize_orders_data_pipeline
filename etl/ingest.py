"""Ingestion — read raw files into DataFrames. Thin wrappers around pandas."""

import logging
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)


def ingest_customers(path: Path) -> pd.DataFrame:
    """Read customers CSV."""
    log.info("Reading customers from %s", path)
    df = pd.read_csv(path)
    log.info("Got %d customer rows", len(df))
    return df


def ingest_orders(path: Path) -> pd.DataFrame:
    """Read orders JSONL (one JSON object per line)."""
    log.info("Reading orders from %s", path)
    df = pd.read_json(path, lines=True)
    log.info("Got %d order rows", len(df))
    return df


def ingest_order_items(path: Path) -> pd.DataFrame:
    """Read order items CSV."""
    log.info("Reading order items from %s", path)
    df = pd.read_csv(path)
    log.info("Got %d order item rows", len(df))
    return df

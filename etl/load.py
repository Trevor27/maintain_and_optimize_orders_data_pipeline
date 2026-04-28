"""
Loading module — gets DataFrames into PostgreSQL.

Primary method: psycopg v3 client-side COPY (fast, streams over connection).
Fallback: batched INSERTs if COPY fails for any reason.

Transaction management is NOT handled here — the caller commits/rollbacks.
"""

import logging
import math

import pandas as pd
import psycopg
from psycopg.sql import SQL, Identifier

log = logging.getLogger(__name__)


def _to_python(val):
    """Convert a single pandas/numpy value to a plain Python type.

    psycopg needs native Python types — pandas Timestamps, numpy ints,
    NaN/NaT all need conversion.
    """
    if val is pd.NaT:
        return None
    if isinstance(val, float) and math.isnan(val):
        return None
    if hasattr(val, "to_pydatetime"):  # pandas Timestamp
        return val.to_pydatetime()
    if hasattr(val, "item"):  # numpy scalar (int64, float64, etc.)
        return val.item()
    return val


def _prepare_row(row: tuple) -> tuple:
    """Convert an entire row to Python-native types."""
    return tuple(_to_python(v) for v in row)


def _copy_load(cur, df: pd.DataFrame, table: str, columns: list[str]) -> None:
    """Bulk load via COPY ... FROM STDIN."""
    cols = SQL(", ").join(Identifier(c) for c in columns)
    stmt = SQL("COPY {} ({}) FROM STDIN").format(Identifier(table), cols)

    with cur.copy(stmt) as copy:
        for row in df[columns].itertuples(index=False, name=None):
            copy.write_row(_prepare_row(row))


def _batch_insert(cur, df: pd.DataFrame, table: str, columns: list[str]) -> None:
    """Fallback: insert in batches of 1000 using executemany."""
    cols = SQL(", ").join(Identifier(c) for c in columns)
    placeholders = SQL(", ").join(SQL("%s") for _ in columns)
    stmt = SQL("INSERT INTO {} ({}) VALUES ({})").format(
        Identifier(table), cols, placeholders
    )

    rows = [_prepare_row(r) for r in df[columns].itertuples(index=False, name=None)]

    batch_size = 1000
    for i in range(0, len(rows), batch_size):
        cur.executemany(stmt, rows[i:i + batch_size])


def load_dataframe(
    conn: psycopg.Connection,
    df: pd.DataFrame,
    table: str,
    columns: list[str],
) -> int:
    """
    Load a DataFrame into a Postgres table.

    Tries COPY first (fast). Falls back to batched INSERT if COPY fails.
    Returns number of rows loaded. Does NOT commit — caller handles that.
    """
    n_rows = len(df)
    if n_rows == 0:
        log.info("Nothing to load into %s", table)
        return 0

    cur = conn.cursor()
    try:
        _copy_load(cur, df, table, columns)
    except Exception as e:
        log.warning("COPY into %s failed (%s), falling back to INSERT", table, e)
        conn.rollback()
        _batch_insert(cur, df, table, columns)

    log.info("Loaded %d rows into %s", n_rows, table)
    return n_rows

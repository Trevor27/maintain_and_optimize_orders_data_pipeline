"""Property-based and unit tests for config.py.

Tests cover the three correctness properties from the design document:
- Property 1: Configuration round-trip
- Property 2: Environment variable override precedence
- Property 3: Missing required config raises identified error
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from config import (
    ConfigError,
    DatabaseConfig,
    FilesConfig,
    PipelineConfig,
    load_config,
)


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

# Strategy for non-empty strings suitable for config values (no whitespace-only,
# no NUL bytes, no newlines that would break YAML).
_config_str = st.text(
    alphabet=st.characters(
        whitelist_categories=("L", "N", "P", "S"),
        blacklist_characters="\x00\n\r\t:#{}[]&*?|><!%@`\"'\\",
    ),
    min_size=1,
    max_size=50,
).filter(lambda s: s.strip() == s and len(s.strip()) > 0)

_port = st.integers(min_value=1, max_value=65535)

_path_str = st.text(
    alphabet=st.characters(
        whitelist_categories=("L", "N"),
        blacklist_characters="\x00\n\r\t:#{}[]&*?|><!%@`\"'\\",
    ),
    min_size=1,
    max_size=80,
).filter(lambda s: s.strip() == s and len(s.strip()) > 0)

# Strategy for URL-safe strings (used in DATABASE_URL components).
# urlparse lowercases hostnames and special chars break parsing,
# so we restrict to ASCII alphanumerics.
_url_safe_str = st.text(
    alphabet=st.sampled_from("abcdefghijklmnopqrstuvwxyz0123456789"),
    min_size=1,
    max_size=30,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_yaml_to_tmpfile(db: dict, files: dict) -> str:
    """Write a config YAML to a temp file and return its path."""
    cfg = {"database": db, "files": files}
    fd, path = tempfile.mkstemp(suffix=".yaml")
    try:
        with os.fdopen(fd, "w") as fh:
            yaml.dump(cfg, fh, default_flow_style=False)
    except Exception:
        os.close(fd)
        raise
    return path


def _clean_env():
    """Remove all pipeline-related env vars."""
    for var in (
        "DATABASE_URL",
        "DB_HOST",
        "DB_PORT",
        "DB_NAME",
        "DB_USER",
        "DB_PASSWORD",
        "CUSTOMERS_CSV",
        "ORDERS_JSONL",
        "ORDER_ITEMS_CSV",
    ):
        os.environ.pop(var, None)


# ---------------------------------------------------------------------------
# Property 1: Configuration round-trip
# **Validates: Requirements 2.1, 2.2**
# ---------------------------------------------------------------------------

class TestProperty1ConfigRoundTrip:
    """Property 1: Configuration round-trip.

    For any valid set of database connection parameters and file paths,
    writing them to a YAML config file and then loading with load_config
    should return a PipelineConfig with identical values.
    """

    @given(
        host=_config_str,
        port=_port,
        dbname=_config_str,
        user=_config_str,
        password=_config_str,
        customers_csv=_path_str,
        orders_jsonl=_path_str,
        order_items_csv=_path_str,
    )
    @settings(max_examples=20)
    def test_round_trip(
        self,
        host,
        port,
        dbname,
        user,
        password,
        customers_csv,
        orders_jsonl,
        order_items_csv,
    ):
        """**Validates: Requirements 2.1, 2.2**"""
        _clean_env()
        yaml_path = _write_yaml_to_tmpfile(
            db={"host": host, "port": port, "dbname": dbname, "user": user, "password": password},
            files={
                "customers_csv": customers_csv,
                "orders_jsonl": orders_jsonl,
                "order_items_csv": order_items_csv,
            },
        )
        try:
            cfg = load_config(yaml_path)

            assert cfg.database.host == host
            assert cfg.database.port == port
            assert cfg.database.dbname == dbname
            assert cfg.database.user == user
            assert cfg.database.password == password
            assert str(cfg.files.customers_csv) == customers_csv
            assert str(cfg.files.orders_jsonl) == orders_jsonl
            assert str(cfg.files.order_items_csv) == order_items_csv
        finally:
            os.unlink(yaml_path)


# ---------------------------------------------------------------------------
# Property 2: Environment variable override precedence
# **Validates: Requirements 2.4**
# ---------------------------------------------------------------------------

class TestProperty2EnvVarOverride:
    """Property 2: Environment variable override precedence.

    For any configuration key that has both a YAML value and an environment
    variable value, load_config should return the environment variable value,
    not the YAML value.
    """

    @given(
        yaml_host=_config_str,
        env_host=_config_str,
        yaml_port=_port,
        env_port=_port,
        yaml_dbname=_config_str,
        env_dbname=_config_str,
        yaml_user=_config_str,
        env_user=_config_str,
        yaml_password=_config_str,
        env_password=_config_str,
        yaml_customers=_path_str,
        env_customers=_path_str,
        yaml_orders=_path_str,
        env_orders=_path_str,
        yaml_items=_path_str,
        env_items=_path_str,
    )
    @settings(max_examples=20)
    def test_env_overrides_yaml(
        self,
        yaml_host,
        env_host,
        yaml_port,
        env_port,
        yaml_dbname,
        env_dbname,
        yaml_user,
        env_user,
        yaml_password,
        env_password,
        yaml_customers,
        env_customers,
        yaml_orders,
        env_orders,
        yaml_items,
        env_items,
    ):
        """**Validates: Requirements 2.4**"""
        _clean_env()

        yaml_path = _write_yaml_to_tmpfile(
            db={
                "host": yaml_host,
                "port": yaml_port,
                "dbname": yaml_dbname,
                "user": yaml_user,
                "password": yaml_password,
            },
            files={
                "customers_csv": yaml_customers,
                "orders_jsonl": yaml_orders,
                "order_items_csv": yaml_items,
            },
        )
        try:
            # Set env vars
            os.environ["DB_HOST"] = env_host
            os.environ["DB_PORT"] = str(env_port)
            os.environ["DB_NAME"] = env_dbname
            os.environ["DB_USER"] = env_user
            os.environ["DB_PASSWORD"] = env_password
            os.environ["CUSTOMERS_CSV"] = env_customers
            os.environ["ORDERS_JSONL"] = env_orders
            os.environ["ORDER_ITEMS_CSV"] = env_items

            cfg = load_config(yaml_path)

            assert cfg.database.host == env_host
            assert cfg.database.port == env_port
            assert cfg.database.dbname == env_dbname
            assert cfg.database.user == env_user
            assert cfg.database.password == env_password
            assert str(cfg.files.customers_csv) == env_customers
            assert str(cfg.files.orders_jsonl) == env_orders
            assert str(cfg.files.order_items_csv) == env_items
        finally:
            _clean_env()
            os.unlink(yaml_path)

    @given(
        yaml_host=_config_str,
        yaml_port=_port,
        yaml_dbname=_config_str,
        yaml_user=_config_str,
        yaml_password=_config_str,
        url_host=_url_safe_str,
        url_port=_port,
        url_dbname=_url_safe_str,
        url_user=_url_safe_str,
        url_password=_url_safe_str,
        yaml_customers=_path_str,
        yaml_orders=_path_str,
        yaml_items=_path_str,
    )
    @settings(max_examples=20)
    def test_database_url_overrides_individual_vars(
        self,
        yaml_host,
        yaml_port,
        yaml_dbname,
        yaml_user,
        yaml_password,
        url_host,
        url_port,
        url_dbname,
        url_user,
        url_password,
        yaml_customers,
        yaml_orders,
        yaml_items,
    ):
        """DATABASE_URL takes precedence over individual DB_* env vars.

        **Validates: Requirements 2.4**
        """
        _clean_env()

        yaml_path = _write_yaml_to_tmpfile(
            db={
                "host": yaml_host,
                "port": yaml_port,
                "dbname": yaml_dbname,
                "user": yaml_user,
                "password": yaml_password,
            },
            files={
                "customers_csv": yaml_customers,
                "orders_jsonl": yaml_orders,
                "order_items_csv": yaml_items,
            },
        )
        try:
            # Set individual DB env vars (these should be ignored)
            os.environ["DB_HOST"] = "should-be-ignored"
            os.environ["DB_PORT"] = "9999"
            os.environ["DB_NAME"] = "ignored_db"
            os.environ["DB_USER"] = "ignored_user"
            os.environ["DB_PASSWORD"] = "ignored_pass"

            # Set DATABASE_URL which should take precedence
            database_url = (
                f"postgresql://{url_user}:{url_password}"
                f"@{url_host}:{url_port}/{url_dbname}"
            )
            os.environ["DATABASE_URL"] = database_url

            cfg = load_config(yaml_path)

            assert cfg.database.host == url_host
            assert cfg.database.port == url_port
            assert cfg.database.dbname == url_dbname
            assert cfg.database.user == url_user
            assert cfg.database.password == url_password
        finally:
            _clean_env()
            os.unlink(yaml_path)


# ---------------------------------------------------------------------------
# Property 3: Missing required config raises identified error
# **Validates: Requirements 2.5**
# ---------------------------------------------------------------------------

class TestProperty3MissingConfigError:
    """Property 3: Missing required config raises identified error.

    For any single required configuration key, omitting it from both the YAML
    file and environment variables should cause load_config to raise an error
    whose message contains the name of the missing parameter.
    """

    _REQUIRED_DB_KEYS = [
        ("host", "host"),
        ("port", "port"),
        ("dbname", "dbname"),
        ("user", "user"),
        ("password", "password"),
    ]

    _REQUIRED_FILE_KEYS = [
        ("customers_csv", "customers_csv"),
        ("orders_jsonl", "orders_jsonl"),
        ("order_items_csv", "order_items_csv"),
    ]

    @given(
        host=_config_str,
        port=_port,
        dbname=_config_str,
        user=_config_str,
        password=_config_str,
        customers_csv=_path_str,
        orders_jsonl=_path_str,
        order_items_csv=_path_str,
        key_index=st.integers(min_value=0, max_value=4),
    )
    @settings(max_examples=20)
    def test_missing_db_key_raises_config_error(
        self,
        host,
        port,
        dbname,
        user,
        password,
        customers_csv,
        orders_jsonl,
        order_items_csv,
        key_index,
    ):
        """**Validates: Requirements 2.5**"""
        _clean_env()

        db_dict = {
            "host": host,
            "port": port,
            "dbname": dbname,
            "user": user,
            "password": password,
        }
        files_dict = {
            "customers_csv": customers_csv,
            "orders_jsonl": orders_jsonl,
            "order_items_csv": order_items_csv,
        }

        # Remove one required database key
        key_to_remove, expected_substr = self._REQUIRED_DB_KEYS[key_index]
        del db_dict[key_to_remove]

        yaml_path = _write_yaml_to_tmpfile(db=db_dict, files=files_dict)
        try:
            with pytest.raises(ConfigError, match=expected_substr):
                load_config(yaml_path)
        finally:
            os.unlink(yaml_path)

    @given(
        host=_config_str,
        port=_port,
        dbname=_config_str,
        user=_config_str,
        password=_config_str,
        customers_csv=_path_str,
        orders_jsonl=_path_str,
        order_items_csv=_path_str,
        key_index=st.integers(min_value=0, max_value=2),
    )
    @settings(max_examples=20)
    def test_missing_file_key_raises_config_error(
        self,
        host,
        port,
        dbname,
        user,
        password,
        customers_csv,
        orders_jsonl,
        order_items_csv,
        key_index,
    ):
        """**Validates: Requirements 2.5**"""
        _clean_env()

        db_dict = {
            "host": host,
            "port": port,
            "dbname": dbname,
            "user": user,
            "password": password,
        }
        files_dict = {
            "customers_csv": customers_csv,
            "orders_jsonl": orders_jsonl,
            "order_items_csv": order_items_csv,
        }

        # Remove one required file key
        key_to_remove, expected_substr = self._REQUIRED_FILE_KEYS[key_index]
        del files_dict[key_to_remove]

        yaml_path = _write_yaml_to_tmpfile(db=db_dict, files=files_dict)
        try:
            with pytest.raises(ConfigError, match=expected_substr):
                load_config(yaml_path)
        finally:
            os.unlink(yaml_path)


# ---------------------------------------------------------------------------
# Unit tests for additional coverage
# ---------------------------------------------------------------------------

class TestDatabaseConfigDSN:
    """Unit tests for DatabaseConfig.dsn() method."""

    def test_dsn_format(self):
        db = DatabaseConfig(
            host="localhost", port=5432, dbname="testdb", user="admin", password="secret"
        )
        assert db.dsn() == "postgresql://admin:secret@localhost:5432/testdb"


class TestLoadConfigEdgeCases:
    """Unit tests for edge cases in load_config."""

    def test_missing_yaml_file_with_env_vars(self, tmp_path):
        """load_config should work with only env vars and no YAML file."""
        _clean_env()
        try:
            os.environ["DB_HOST"] = "envhost"
            os.environ["DB_PORT"] = "5433"
            os.environ["DB_NAME"] = "envdb"
            os.environ["DB_USER"] = "envuser"
            os.environ["DB_PASSWORD"] = "envpass"
            os.environ["CUSTOMERS_CSV"] = "c.csv"
            os.environ["ORDERS_JSONL"] = "o.jsonl"
            os.environ["ORDER_ITEMS_CSV"] = "oi.csv"

            cfg = load_config(str(tmp_path / "nonexistent.yaml"))

            assert cfg.database.host == "envhost"
            assert cfg.database.port == 5433
            assert cfg.database.dbname == "envdb"
            assert cfg.files.customers_csv == Path("c.csv")
        finally:
            _clean_env()

    def test_database_url_parsing(self, tmp_path):
        """DATABASE_URL should be parsed into individual components."""
        _clean_env()
        try:
            os.environ["DATABASE_URL"] = "postgresql://myuser:mypass@dbhost:5433/mydb"
            os.environ["CUSTOMERS_CSV"] = "c.csv"
            os.environ["ORDERS_JSONL"] = "o.jsonl"
            os.environ["ORDER_ITEMS_CSV"] = "oi.csv"

            cfg = load_config(str(tmp_path / "nonexistent.yaml"))

            assert cfg.database.host == "dbhost"
            assert cfg.database.port == 5433
            assert cfg.database.dbname == "mydb"
            assert cfg.database.user == "myuser"
            assert cfg.database.password == "mypass"
        finally:
            _clean_env()

    def test_completely_empty_config_raises(self, tmp_path):
        """An empty YAML file with no env vars should raise ConfigError."""
        _clean_env()
        yaml_path = tmp_path / "empty.yaml"
        yaml_path.write_text("")

        with pytest.raises(ConfigError):
            load_config(str(yaml_path))

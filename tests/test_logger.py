"""Tests for logger.py setup_logging function."""

import logging

from logger import setup_logging


def test_setup_logging_returns_pipeline_logger():
    """setup_logging should return a logger named 'pipeline'."""
    logger = setup_logging()
    assert logger.name == "pipeline"
    assert isinstance(logger, logging.Logger)


def test_setup_logging_default_level():
    """Default log level should be INFO."""
    setup_logging("INFO")
    root = logging.getLogger()
    assert root.level == logging.INFO


def test_setup_logging_custom_level():
    """Passing a custom level should configure the root logger accordingly."""
    setup_logging("DEBUG")
    root = logging.getLogger()
    assert root.level == logging.DEBUG


def test_log_format_contains_expected_fields(capfd):
    """Log output should match the specified format with pipe separators."""
    # Reset root logger handlers so basicConfig takes effect
    root = logging.getLogger()
    for handler in root.handlers[:]:
        root.removeHandler(handler)

    logger = setup_logging("INFO")
    logger.info("test message")

    captured = capfd.readouterr()
    output = captured.err  # logging writes to stderr by default
    assert "INFO" in output
    assert "pipeline" in output
    assert "test message" in output
    assert "|" in output


def test_module_logger_uses_root_format(capfd):
    """Module-level loggers obtained via getLogger(__name__) should use the configured format."""
    root = logging.getLogger()
    for handler in root.handlers[:]:
        root.removeHandler(handler)

    setup_logging("INFO")
    module_logger = logging.getLogger("etl.ingest")
    module_logger.info("ingesting data")

    captured = capfd.readouterr()
    output = captured.err
    assert "etl.ingest" in output
    assert "ingesting data" in output

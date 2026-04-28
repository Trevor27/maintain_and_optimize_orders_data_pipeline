"""Simple logging setup for the pipeline."""

import logging

LOG_FORMAT = "%(levelname)s | %(asctime)s | %(name)s | %(message)s"


def setup_logging(level: str = "INFO") -> logging.Logger:
    """Configure logging and return the pipeline logger."""
    log_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(format=LOG_FORMAT, level=log_level)
    logging.getLogger().setLevel(log_level)
    return logging.getLogger("pipeline")

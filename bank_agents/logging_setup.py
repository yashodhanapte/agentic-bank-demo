"""Logging setup. Call configure_logging() once, at program start."""

import logging

from . import tracing


def configure_logging(level: int = logging.INFO) -> None:
    tracing.install()  # every log record gets a .trace attribute
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s trace=%(trace)s %(name)s %(message)s",
    )
    # The HTTP library logs every request at INFO, which drowns out our own lines.
    for noisy in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

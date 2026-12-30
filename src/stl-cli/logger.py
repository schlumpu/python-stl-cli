import logging

import structlog

logger = structlog.getLogger()


def configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.ERROR
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(level),
    )

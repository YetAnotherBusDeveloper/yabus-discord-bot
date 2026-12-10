"""Logging setup: ``LOG_LEVEL`` tunes the bot's own loggers, never discord.py's request logging."""

from __future__ import annotations

import logging

LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"

BOT_LOGGER = "yabus_bot"

# Third-party loggers never go below INFO. At DEBUG, discord.py logs full gateway
# payloads (including interaction tokens), interaction-callback / webhook URLs (the
# token is part of the URL) and HTTP request/response bodies (DM contents).
LIBRARY_FLOOR = logging.INFO

# Also pinned explicitly, so a later change to the root or ``discord`` logger level
# cannot re-enable their DEBUG output. Children (e.g. ``discord.webhook.async_``)
# inherit the pinned level.
PINNED_LIBRARY_LOGGERS = ("discord.gateway", "discord.http", "discord.webhook")


def parse_level(name: str) -> int:
    """``"debug"`` -> ``logging.DEBUG``; unknown names fall back to INFO."""
    return logging.getLevelNamesMapping().get(name.strip().upper(), logging.INFO)


def configure_logging(level_name: str) -> None:
    level = parse_level(level_name)
    library_level = max(level, LIBRARY_FLOOR)
    # Installs a stderr handler (level NOTSET) unless the root logger already has one.
    logging.basicConfig(format=LOG_FORMAT)
    logging.getLogger().setLevel(library_level)
    logging.getLogger(BOT_LOGGER).setLevel(level)
    for name in PINNED_LIBRARY_LOGGERS:
        logging.getLogger(name).setLevel(library_level)

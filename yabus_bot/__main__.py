"""Entry point: ``python -m yabus_bot``."""

from __future__ import annotations

import sys

from .bot import YABusBot
from .config import ConfigError, load_config
from .logging_setup import configure_logging


def main() -> int:
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    # LOG_LEVEL only affects the bot's own loggers; discord.py's request logging
    # stays at INFO or above (it would otherwise log interaction tokens).
    configure_logging(config.log_level)
    bot = YABusBot(config)
    # log_handler=None: keep the logging configured above.
    bot.run(config.discord_token, log_handler=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

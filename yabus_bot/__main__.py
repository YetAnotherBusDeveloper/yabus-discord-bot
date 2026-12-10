"""Entry point: ``python -m yabus_bot``."""

from __future__ import annotations

import logging
import sys

from .bot import YABusBot
from .config import ConfigError, load_config


def main() -> int:
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    bot = YABusBot(config)
    # log_handler=None: keep the logging configured above.
    bot.run(config.discord_token, log_handler=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

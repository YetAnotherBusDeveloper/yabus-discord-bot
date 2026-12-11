"""Runtime configuration, read from the environment (and an optional .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    pass


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class BotConfig:
    discord_token: str
    busapi_base_url: str
    busapi_service_token: str
    busapi_timeout: float = 10.0
    app_link_base: str = "https://busapp.avianjay.sbs"
    dev_guild_id: int | None = None
    sync_commands: bool = False
    event_poller_enabled: bool = True
    log_level: str = "INFO"

    @property
    def account_features_enabled(self) -> bool:
        return bool(self.busapi_service_token)


def load_config(env_file: str | os.PathLike[str] | None = ".env", *, require_token: bool = True) -> BotConfig:
    if env_file:
        _load_dotenv(Path(env_file))
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if require_token and not token:
        raise ConfigError("DISCORD_TOKEN is not set (see .env.example).")
    base_url = os.environ.get("BUSAPI_BASE_URL", "https://bus.avianjay.sbs").strip().rstrip("/")
    if not base_url.startswith(("https://", "http://")):
        raise ConfigError("BUSAPI_BASE_URL must be an http(s) URL.")
    guild = os.environ.get("DEV_GUILD_ID", "").strip()
    try:
        timeout = float(os.environ.get("BUSAPI_TIMEOUT", "10") or 10)
    except ValueError as exc:
        raise ConfigError("BUSAPI_TIMEOUT must be a number.") from exc
    return BotConfig(
        discord_token=token,
        busapi_base_url=base_url,
        busapi_service_token=os.environ.get("BUSAPI_SERVICE_TOKEN", "").strip(),
        busapi_timeout=timeout,
        app_link_base=os.environ.get("APP_LINK_BASE", "https://busapp.avianjay.sbs").strip().rstrip("/"),
        dev_guild_id=int(guild) if guild.isdigit() else None,
        sync_commands=_bool(os.environ.get("SYNC_COMMANDS"), False),
        event_poller_enabled=_bool(os.environ.get("EVENT_POLLER_ENABLED"), True),
        log_level=os.environ.get("LOG_LEVEL", "INFO").strip().upper() or "INFO",
    )

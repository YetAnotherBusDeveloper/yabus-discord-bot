"""Regression tests: LOG_LEVEL=DEBUG must not write Discord interaction tokens to the logs.

discord.py logs every gateway payload (``discord.gateway``) and every webhook /
interaction-callback URL (``discord.webhook``) at DEBUG; interaction payloads and
callback URLs carry the interaction token, and ``discord.http`` logs request and
response bodies (DM contents). ``LOG_LEVEL`` must therefore only lower the bot's own
``yabus_bot`` loggers, never the library's.

Everything here is synthetic: no real token, no network. The gateway and webhook
paths are driven through discord.py's real code, so a library upgrade that changes
those log lines is caught by ``test_synthetic_traffic_reaches_discord_debug_logs``.
"""

import asyncio
import logging

import discord
import pytest
from discord.gateway import DiscordWebSocket
from discord.http import MultipartParameters
from discord.webhook.async_ import AsyncWebhookAdapter

from yabus_bot import __main__ as entrypoint
from yabus_bot.config import BotConfig

# Obviously fake values; never a real token.
INTERACTION_ID = 1234567890123456789
APPLICATION_ID = 987654321098765432
INTERACTION_TOKEN = "synthetic-interaction-token-NOT-REAL-0123456789abcdef"
DM_CONTENT = "synthetic private trip details for regression test"
YABUS_DEBUG_LINE = "synthetic yabus_bot debug line"

SECRETS = (
    INTERACTION_TOKEN,
    f"/interactions/{INTERACTION_ID}/",
    DM_CONTENT,
)

# Loggers whose levels the tests may change; restored afterwards.
TOUCHED_LOGGERS = (
    "yabus_bot",
    "discord",
    "discord.gateway",
    "discord.http",
    "discord.webhook",
    "discord.webhook.async_",
)


class MemoryHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.NOTSET)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(f"{record.levelname} [{record.name}] {record.getMessage()}")

    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def pristine_logging():
    """Restore the logger levels the tests (and main()) change."""
    root = logging.getLogger()
    saved_root_level = root.level
    saved_levels = {name: logging.getLogger(name).level for name in TOUCHED_LOGGERS}
    yield
    root.setLevel(saved_root_level)
    for name, level in saved_levels.items():
        logging.getLogger(name).setLevel(level)


def _interaction_create_payload() -> str:
    """A synthetic INTERACTION_CREATE gateway frame (shape per the Discord API)."""
    return discord.utils._to_json(
        {
            "op": 0,
            "s": 42,
            "t": "INTERACTION_CREATE",
            "d": {
                "id": str(INTERACTION_ID),
                "application_id": str(APPLICATION_ID),
                "type": 2,
                "token": INTERACTION_TOKEN,
                "version": 1,
                "data": {"id": "1", "name": "bus", "type": 1},
                "user": {"id": "111111111111111111", "username": "synthetic"},
            },
        }
    )


class _FakeResponse:
    status = 204
    headers = {"content-type": "text/plain"}

    async def text(self, encoding: str = "utf-8") -> str:
        return ""


class _FakeRequest:
    async def __aenter__(self) -> _FakeResponse:
        return _FakeResponse()

    async def __aexit__(self, *exc) -> None:
        return None


class _FakeSession:
    def request(self, method, url, **kwargs) -> _FakeRequest:
        return _FakeRequest()


async def _emit_synthetic_discord_traffic() -> None:
    # Real discord.py gateway path: logs the full received payload at DEBUG.
    ws = DiscordWebSocket(None, loop=asyncio.get_running_loop())
    ws.shard_id = None
    ws._discord_parsers = {}
    await ws.received_message(_interaction_create_payload())

    # Real discord.py interaction-callback path: logs the callback URL at DEBUG.
    await AsyncWebhookAdapter().create_interaction_response(
        INTERACTION_ID,
        INTERACTION_TOKEN,
        session=_FakeSession(),
        params=MultipartParameters(
            payload={"type": 4, "data": {"content": "ok", "flags": 64}}, multipart=None, files=None
        ),
    )

    # discord.http request logging (format string of discord/http.py), with a DM body.
    logging.getLogger("discord.http").debug(
        "%s %s with %s has returned %s",
        "POST",
        "https://discord.com/api/v10/channels/1/messages",
        discord.utils._to_json({"content": DM_CONTENT}),
        200,
    )

    logging.getLogger("yabus_bot.events").debug(YABUS_DEBUG_LINE)


def _run_main(monkeypatch, log_level: str) -> dict:
    """Run the real entry point with a stub bot; inspect logging once main() configured it."""
    observed: dict = {}

    class StubBot:
        def __init__(self, config: BotConfig) -> None:
            self.config = config

        def run(self, token: str, *, log_handler) -> None:
            observed["log_handler"] = log_handler
            observed["enabled"] = {
                name: {lvl: logging.getLogger(name).isEnabledFor(lvl) for lvl in (logging.DEBUG, logging.INFO)}
                for name in ("yabus_bot.events", "discord.client", "discord.gateway", "discord.http",
                             "discord.webhook.async_")
            }
            memory = MemoryHandler()
            logging.getLogger().addHandler(memory)
            asyncio.run(_emit_synthetic_discord_traffic())
            observed["logs"] = memory.text()

    config = BotConfig(
        discord_token="synthetic-bot-token-not-real",
        busapi_base_url="https://busapi.invalid",
        busapi_service_token="",
        log_level=log_level,
    )
    monkeypatch.setattr(entrypoint, "load_config", lambda: config)
    monkeypatch.setattr(entrypoint, "YABusBot", StubBot)

    # pytest attaches its capture handlers to the root logger for each test phase;
    # detach them so main() sees an unconfigured root logger, as in production.
    root = logging.getLogger()
    pytest_handlers = root.handlers[:]
    for handler in pytest_handlers:
        root.removeHandler(handler)
    try:
        assert entrypoint.main() == 0
    finally:
        for handler in root.handlers[:]:
            root.removeHandler(handler)
        for handler in pytest_handlers:
            root.addHandler(handler)
    return observed


def test_debug_log_level_does_not_log_interaction_tokens(monkeypatch, pristine_logging):
    observed = _run_main(monkeypatch, "DEBUG")
    logs = observed["logs"]

    for secret in SECRETS:
        assert secret not in logs
    # LOG_LEVEL=DEBUG still turns on the bot's own debug output (and proves capture works).
    assert YABUS_DEBUG_LINE in logs
    # discord.py must not install its own handler on top of ours.
    assert observed["log_handler"] is None


def test_log_level_only_lowers_the_bot_loggers(monkeypatch, pristine_logging):
    enabled = _run_main(monkeypatch, "DEBUG")["enabled"]

    assert enabled["yabus_bot.events"][logging.DEBUG]
    for name in ("discord.client", "discord.gateway", "discord.http", "discord.webhook.async_"):
        assert not enabled[name][logging.DEBUG], name
        # Library INFO output (gateway connect/resume, etc.) stays as before.
        assert enabled[name][logging.INFO], name


def test_log_level_can_still_raise_everything(monkeypatch, pristine_logging):
    enabled = _run_main(monkeypatch, "WARNING")["enabled"]

    for name, levels in enabled.items():
        assert not levels[logging.INFO], name


def test_unknown_log_level_falls_back_to_info(monkeypatch, pristine_logging):
    enabled = _run_main(monkeypatch, "VERBOSE")["enabled"]

    assert not enabled["yabus_bot.events"][logging.DEBUG]
    assert enabled["yabus_bot.events"][logging.INFO]
    assert not enabled["discord.gateway"][logging.DEBUG]


def test_synthetic_traffic_reaches_discord_debug_logs(pristine_logging):
    """Canary: with discord.py's loggers at DEBUG the synthetic traffic really does leak.

    If a discord.py upgrade renames these loggers or stops logging there, this fails
    instead of the tests above passing vacuously.
    """
    memory = MemoryHandler()
    root = logging.getLogger()
    root.addHandler(memory)
    root.setLevel(logging.DEBUG)
    for name in TOUCHED_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)

    asyncio.run(_emit_synthetic_discord_traffic())

    logs = memory.text()
    assert "[discord.gateway]" in logs and INTERACTION_TOKEN in logs
    assert "[discord.webhook.async_]" in logs and f"/interactions/{INTERACTION_ID}/{INTERACTION_TOKEN}/callback" in logs
    assert DM_CONTENT in logs

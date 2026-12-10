"""Validate the slash-command payloads the bot would sync to Discord.

No network: the cogs are loaded into a bot that never logs in.
"""

import re

import pytest

from yabus_bot.bot import EXTENSIONS, YABusBot
from yabus_bot.config import BotConfig
from yabus_bot.i18n import COMMAND_TRANSLATIONS, CommandTranslator

NAME = re.compile(r"^[-_a-z0-9]{1,32}$")


@pytest.fixture
async def payloads():
    bot = YABusBot(BotConfig(discord_token="", busapi_base_url="https://busapi.test", busapi_service_token=""))
    for extension in EXTENSIONS:
        await bot.load_extension(extension)
    translator = CommandTranslator()
    result = [await command.get_translated_payload(bot.tree, translator) for command in bot.tree.get_commands()]
    await bot.api.aclose()
    return result


def walk(options, parent=""):
    for option in options:
        yield parent, option
        yield from walk(option.get("options") or [], option["name"])


async def test_command_set(payloads):
    names = sorted(payload["name"] for payload in payloads)
    assert names == ["bus", "remind", "track", "yabus", "youbike"]
    subcommands = {
        payload["name"]: sorted(option["name"] for option in payload.get("options", []) if option["type"] == 1)
        for payload in payloads
    }
    assert subcommands["bus"] == ["favorites", "route", "stop"]
    assert subcommands["remind"] == ["add", "delete", "list", "toggle"]
    assert subcommands["yabus"] == ["about", "link", "status", "unlink"]


async def test_user_and_guild_install_in_every_context(payloads):
    for payload in payloads:
        assert sorted(payload["integration_types"]) == [0, 1], payload["name"]
        assert sorted(payload["contexts"]) == [0, 1, 2], payload["name"]


async def test_payload_limits_and_translations(payloads):
    for payload in payloads:
        assert NAME.match(payload["name"])
        assert 1 <= len(payload["description"]) <= 100
        assert payload["description_localizations"].get("zh-TW"), payload["name"]
        for parent, option in walk(payload.get("options") or []):
            assert NAME.match(option["name"]), (parent, option["name"])
            assert 1 <= len(option["description"]) <= 100
            assert option["description"] in COMMAND_TRANSLATIONS, (parent, option["name"], option["description"])
            assert option["description_localizations"]["zh-TW"] == COMMAND_TRANSLATIONS[option["description"]]
            assert len(option.get("choices") or []) <= 25
            for choice in option.get("choices") or []:
                assert choice["name"] in COMMAND_TRANSLATIONS, choice["name"]


async def test_autocomplete_options(payloads):
    by_name = {payload["name"]: payload for payload in payloads}
    track = {option["name"]: option for option in by_name["track"]["options"]}
    assert [name for name, option in track.items() if option.get("autocomplete")] == ["route", "board", "dest", "device"]
    assert track["device"]["required"] is False

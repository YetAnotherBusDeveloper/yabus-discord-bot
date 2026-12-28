"""Validate the slash-command payloads the bot would sync to Discord.

No network: the cogs are loaded into a bot that never logs in.
"""

import re

import pytest

from yabus_bot.bot import EXTENSIONS, YABusBot
from yabus_bot.config import BotConfig
from yabus_bot.i18n import COMMAND_NAMES, COMMAND_TRANSLATIONS, OPTION_NAMES, CommandTranslator
from yabus_bot.regions import REGIONS

# What Discord accepts: letters of any script, digits, "-" and "_"; lower case where there is one.
NAME = re.compile(r"^[-_\w]{1,32}$")
SUBCOMMAND = 1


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


def subcommands(payload):
    return [option for option in payload.get("options", []) if option["type"] == SUBCOMMAND]


async def test_command_set(payloads):
    names = sorted(payload["name"] for payload in payloads)
    assert names == ["bus", "remind", "track", "yabus", "youbike"]
    found = {payload["name"]: sorted(option["name"] for option in subcommands(payload)) for payload in payloads}
    assert found["bus"] == ["between", "favorites", "menu", "route", "schedule", "stop"]
    assert found["remind"] == ["add", "delete", "list", "toggle"]
    assert found["yabus"] == ["about", "help", "link", "status", "unlink"]


async def test_user_and_guild_install_in_every_context(payloads):
    for payload in payloads:
        assert sorted(payload["integration_types"]) == [0, 1], payload["name"]
        assert sorted(payload["contexts"]) == [0, 1, 2], payload["name"]


def check_names(entry):
    for name in (entry["name"], *entry["name_localizations"].values()):
        assert NAME.match(name) and name == name.lower(), name


async def test_payload_limits_and_translations(payloads):
    for payload in payloads:
        check_names(payload)
        assert 1 <= len(payload["description"]) <= 100
        assert payload["description_localizations"].get("zh-TW"), payload["name"]
        for parent, option in walk(payload.get("options") or []):
            check_names(option)
            assert 1 <= len(option["description"]) <= 100
            assert option["description"] in COMMAND_TRANSLATIONS, (parent, option["name"], option["description"])
            chinese = option["description_localizations"]["zh-TW"]
            assert chinese == COMMAND_TRANSLATIONS[option["description"]] and len(chinese) <= 100
            assert len(option.get("choices") or []) <= 25
            for choice in option.get("choices") or []:
                assert choice["name"] in COMMAND_TRANSLATIONS, choice["name"]
                assert choice["name_localizations"]["zh-TW"] == COMMAND_TRANSLATIONS[choice["name"]]


async def test_commands_and_options_have_chinese_names(payloads):
    brands = {"yabus", "youbike"}
    for payload in payloads:
        chinese = payload["name_localizations"]
        if payload["name"] in brands:
            assert chinese == {}
        else:
            assert chinese["zh-TW"] == chinese["zh-CN"] == COMMAND_NAMES[payload["name"]]
        for command in subcommands(payload) or [payload]:
            if command is not payload:
                assert command["name_localizations"]["zh-TW"] == COMMAND_NAMES[f"{payload['name']} {command['name']}"]
            for option in command.get("options") or []:
                assert option["name_localizations"]["zh-TW"] == OPTION_NAMES[option["name"]]


async def test_chinese_names_do_not_clash(payloads):
    """Discord rejects a command whose siblings, in any language, share a name."""

    def check(siblings):
        taken = set()
        for entry in siblings:
            names = {entry["name"], entry["name_localizations"].get("zh-TW", entry["name"])}
            assert not names & taken, names & taken
            taken |= names

    check(payloads)
    for payload in payloads:
        check(payload.get("options") or [])
        for command in subcommands(payload):
            check(command.get("options") or [])


async def test_no_translation_is_left_over(payloads):
    commands = {payload["name"] for payload in payloads}
    commands |= {f"{payload['name']} {option['name']}" for payload in payloads for option in subcommands(payload)}
    options = {option["name"] for payload in payloads for _, option in walk(payload.get("options") or [])}
    assert set(COMMAND_NAMES) <= commands and set(OPTION_NAMES) <= options


async def test_autocomplete_options(payloads):
    by_name = {payload["name"]: payload for payload in payloads}
    track = {option["name"]: option for option in by_name["track"]["options"]}
    assert [name for name, option in track.items() if option.get("autocomplete")] == ["route", "board", "dest", "device"]
    assert track["device"]["required"] is False
    every = {
        option["name"] for payload in payloads for _, option in walk(payload.get("options") or []) if option.get("autocomplete")
    }
    assert every == {"route", "direction", "stop", "name", "from", "to", "query", "start", "end", "reminder", "board", "dest",
                     "device"}


async def test_youbike_cities_match_busapi(payloads):
    city = next(option for payload in payloads if payload["name"] == "youbike"
                for option in payload["options"] if option["name"] == "city")
    offered = {choice["value"]: choice["name_localizations"]["zh-TW"] for choice in city["choices"]}
    assert offered == {region.bike_city: region.zh for region in REGIONS.values() if region.bike_city}

import logging
from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

from yabus_bot import i18n
from yabus_bot.bot import YABusBot
from yabus_bot.busapi import BusAPIError
from yabus_bot.config import BotConfig

from .fakes import FakeInteraction
from .world import World, running_bot


@pytest.fixture(autouse=True)
def no_ids(monkeypatch):
    monkeypatch.setattr(i18n, "_command_ids", {})


@pytest.fixture
async def bot():
    async with running_bot(World()) as bot:
        yield bot


def failure(exc):
    return app_commands.CommandInvokeError(SimpleNamespace(name="route", qualified_name="bus route"), exc)


async def test_no_command_failure_leaves_the_user_waiting(bot, caplog):
    interaction = FakeInteraction(bot)
    await interaction.response.defer(thinking=True)
    await bot.tree.on_error(interaction, failure(BusAPIError(0, "timeout", "x")))
    assert "無法連線" in interaction.sent[0]["content"]
    # Not even one nobody thought of; that one is logged as well.
    interaction = FakeInteraction(bot, locale="en-US")
    await bot.tree.on_error(interaction, failure(RuntimeError("bug")))
    assert "Something went wrong" in interaction.sent[0]["content"] and "bug" in caplog.text


async def test_a_failure_that_cannot_be_delivered_is_only_logged(bot, caplog):
    interaction = FakeInteraction(bot)

    async def gone(*args, **kwargs):
        raise discord.NotFound(SimpleNamespace(status=404, reason="x"), {"code": 10062, "message": "Unknown interaction"})

    interaction.response.send_message = gone
    await bot.tree.on_error(interaction, failure(BusAPIError(0, "timeout", "x")))
    assert "could not deliver" in caplog.text


def registered(tree, *, without=()):
    """The bot's commands as Discord would report them."""

    def command(item, number):
        payload = item.to_dict(tree)
        payload["options"] = [option for option in payload.get("options", []) if option["name"] not in without]
        return app_commands.AppCommand(data={**payload, "id": number, "application_id": 1, "version": 1}, state=None)

    return [command(item, 100 + index) for index, item in enumerate(tree.get_commands())]


async def test_command_links_work_without_syncing(monkeypatch, bot, caplog):
    async def fetch():
        return registered(bot.tree)

    monkeypatch.setattr(bot.tree, "fetch_commands", fetch)
    with caplog.at_level(logging.WARNING, "yabus_bot"):
        await bot._register_commands()
    assert "SYNC_COMMANDS" not in caplog.text
    number = next(command.id for command in registered(bot.tree) if command.name == "bus")
    assert i18n.mention("zh-TW", "bus menu") == f"</bus menu:{number}>"


async def test_new_commands_discord_does_not_know_are_pointed_out(monkeypatch, bot, caplog):
    async def fetch():
        return registered(bot.tree, without=("between", "menu"))

    monkeypatch.setattr(bot.tree, "fetch_commands", fetch)
    with caplog.at_level(logging.WARNING, "yabus_bot"):
        await bot._register_commands()
    assert "bus between, bus menu" in caplog.text and "SYNC_COMMANDS=1" in caplog.text


async def test_starting_up_survives_not_being_able_to_ask(monkeypatch, bot, caplog):
    async def fetch():
        raise discord.HTTPException(SimpleNamespace(status=500, reason="x"), "down")

    monkeypatch.setattr(bot.tree, "fetch_commands", fetch)
    await bot._register_commands()
    assert "could not read the registered commands" in caplog.text


async def test_syncing_is_only_done_on_request(monkeypatch):
    bot = YABusBot(BotConfig(discord_token="", busapi_base_url="https://busapi.test", busapi_service_token="", sync_commands=True))
    synced = []

    async def sync(*, guild=None):
        synced.append(guild)
        return []

    monkeypatch.setattr(bot.tree, "sync", sync)
    await bot._register_commands()
    assert synced == [None]
    await bot.api.aclose()

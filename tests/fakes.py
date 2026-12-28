"""Stand-ins for Discord: interactions that record what the user would see.

Everything drawn is checked against Discord's limits, which it enforces by
rejecting the whole message.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import discord

USER = 111111111111111111


def check_message(content: str | None = None, embed: discord.Embed | None = None, view: Any = None, **_: Any) -> None:
    assert content is None or 0 < len(content) <= 2000
    if embed is not None:
        assert len(embed) <= 6000
        assert len(embed.title or "") <= 256
        assert len(embed.description or "") <= 4096
        assert len(embed.fields) <= 25
        for field in embed.fields:
            assert 0 < len(field.name) <= 256 and 0 < len(field.value) <= 1024, field
    if view is not None:
        check_components(view.to_components())
        check_fields(view, discord.ui.View)


def check_fields(screen: Any, base: type) -> None:
    """discord.py calls methods such as ``stop`` itself: a field of that name would break it."""
    assert not [name for name in vars(screen) if callable(getattr(base, name, None))]


def check_components(rows: list[dict[str, Any]]) -> None:
    assert len(rows) <= 5
    seen: set[str] = set()
    for row in rows:
        items = row["components"]
        assert sum(5 if item["type"] == 3 else 1 for item in items) <= 5
        for item in items:
            if "url" not in item:
                assert 0 < len(item["custom_id"]) <= 100 and item["custom_id"] not in seen
                seen.add(item["custom_id"])
            if item["type"] == 3:
                check_select(item)
            else:
                assert item.get("label") or item.get("emoji")
                assert len(item.get("label") or "") <= 80


def check_select(item: dict[str, Any]) -> None:
    options = item["options"]
    assert 1 <= len(options) <= 25 and len(item.get("placeholder") or "") <= 150
    values = [option["value"] for option in options]
    assert len(set(values)) == len(values), "Discord rejects repeated values"
    assert sum(option.get("default", False) for option in options) <= 1
    for option in options:
        assert 0 < len(option["label"]) <= 100 and 0 < len(option["value"]) <= 100
        assert len(option.get("description") or "") <= 100


def check_modal(modal: discord.ui.Modal) -> None:
    check_fields(modal, discord.ui.Modal)
    payload = modal.to_dict()
    assert 0 < len(payload["title"]) <= 45
    assert 1 <= len(payload["components"]) <= 5
    for label in payload["components"]:
        assert label["type"] == 18  # A menu inside a form has to be wrapped in a label.
        assert 0 < len(label["label"]) <= 45 and len(label.get("description") or "") <= 100
        item = label["component"]
        assert "disabled" not in item or not item["disabled"]
        if item["type"] == 3:
            check_select(item)
            assert item.get("required", True) is False or item.get("min_values", 1) >= 1
        else:
            assert not item.get("label") and len(item.get("placeholder") or "") <= 100


class FakeInteraction:
    """One command, press or form. ``screen`` is what its message shows in the end."""

    def __init__(self, bot: Any, *, locale: str = "zh-TW", user: int = USER, values: list[str] | None = None,
                 options: dict[str, Any] | None = None) -> None:
        self.client = bot
        self.locale = locale
        self.user = SimpleNamespace(id=user, name="rider")
        self.data = {"values": values or []}
        self.namespace = SimpleNamespace(**(options or {}))
        self.deferred: dict[str, Any] | None = None
        self.shown: list[dict[str, Any]] = []  # every state of this interaction's own message
        self.sent: list[dict[str, Any]] = []  # further messages
        self.modal: discord.ui.Modal | None = None
        self.response = _Response(self)
        self.followup = _Followup(self)

    @property
    def screen(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for state in self.shown:
            merged.update(state)
        return merged

    @property
    def view(self) -> Any:
        return self.screen["view"]

    @property
    def embed(self) -> discord.Embed:
        return self.screen["embed"]

    async def edit_original_response(self, **content: Any) -> SimpleNamespace:
        assert self.response.is_done(), "there is no response to edit yet"
        check_message(**content)
        self.shown.append(content)
        return SimpleNamespace(edit=self.edit_original_response)


class _Response:
    def __init__(self, parent: FakeInteraction) -> None:
        self._parent = parent
        self._done = False

    def is_done(self) -> bool:
        return self._done

    def _respond(self) -> None:
        assert not self._done, "an interaction can be answered only once"
        self._done = True

    async def defer(self, *, ephemeral: bool = False, thinking: bool = False) -> None:
        self._respond()
        self._parent.deferred = {"ephemeral": ephemeral, "thinking": thinking}

    async def edit_message(self, **content: Any) -> None:
        self._respond()
        check_message(**content)
        self._parent.shown.append(content)

    async def send_message(self, content: str | None = None, **rest: Any) -> None:
        self._respond()
        check_message(content, **rest)
        self._parent.sent.append({"content": content, **rest})

    async def send_modal(self, modal: discord.ui.Modal) -> None:
        self._respond()
        check_modal(modal)
        self._parent.modal = modal


class _Followup:
    def __init__(self, parent: FakeInteraction) -> None:
        self._parent = parent

    async def send(self, content: str | None = None, *, wait: bool = False, **rest: Any) -> SimpleNamespace:
        assert self._parent.response.is_done(), "a follow-up needs a response to follow"
        assert None not in rest.values(), "followup.send does not take None"
        check_message(content, **rest)
        message = {"content": content, **rest}
        self._parent.sent.append(message)

        async def edit(**changes: Any) -> None:
            check_message(**changes)
            message.update(changes)

        return SimpleNamespace(edit=edit)


def part(view: Any, name: str) -> Any:
    """A view's button or menu by the name it was added under, if it is on screen."""
    return next((item for item in view.children if (getattr(item, "custom_id", None) or "").endswith(f":{name}")), None)


async def press(bot: Any, view: Any, name: str, *values: str, **context: Any) -> FakeInteraction:
    """Press a button, or pick ``values`` in a menu, as Discord would report it."""
    item = part(view, name)
    assert item is not None, f"no {name!r} on screen"
    assert not getattr(item, "disabled", False), f"{name!r} is disabled"
    interaction = FakeInteraction(bot, values=list(values), **context)
    if not await view.interaction_check(interaction):
        return interaction
    try:
        await item.callback(interaction)
    except Exception as exc:  # noqa: BLE001 - what discord.py does
        await view.on_error(interaction, exc, item)
    return interaction


async def submit(bot: Any, modal: Any, texts: list[str], choices: list[str | None] | None = None,
                 **context: Any) -> FakeInteraction:
    """Fill in a form: its text fields and its menus, each in order."""
    text_left, choice_left = list(texts), list(choices or [])
    for label in modal.children:
        item = label.component
        if isinstance(item, discord.ui.TextInput):
            item._value = text_left.pop(0)
        else:
            chosen = choice_left.pop(0) if choice_left else next((o.value for o in item.options if o.default), None)
            item._values = [chosen] if chosen is not None else []
    interaction = FakeInteraction(bot, **context)
    try:
        await modal.on_submit(interaction)
    except Exception as exc:  # noqa: BLE001
        await modal.on_error(interaction, exc)
    return interaction

"""Every string the bot uses exists in both languages, with the same blanks."""

import re
from pathlib import Path

import pytest

from yabus_bot import i18n
from yabus_bot.i18n import EN, STRINGS, ZH, command_name, mention, t

SOURCES = "\n".join(
    path.read_text(encoding="utf-8")
    for path in Path(i18n.__file__).parent.rglob("*.py") if path.name != "i18n.py"
)


def test_both_languages_are_complete():
    for key, entry in STRINGS.items():
        assert entry.get(ZH) and entry.get(EN), key
        blanks = [sorted(re.findall(r"\{(/?[a-z_ ]+)\}", entry[language])) for language in (ZH, EN)]
        assert blanks[0] == blanks[1], key


def test_commands_are_only_mentioned_as_links():
    # Written out, a command's name would be wrong for anyone who sees it in Chinese.
    names = "|".join({name.split()[0] for name in i18n.COMMAND_NAMES} | {"yabus", "youbike"})
    assert not [key for key, entry in STRINGS.items() for text in entry.values() if re.search(rf"(?<![{{\w])/({names})\b", text)]


def test_keys_in_the_code_exist_and_none_is_left_over():
    quoted = set(re.findall(r"""["']([a-z]+(?:\.[a-z_]+)+)["']""", SOURCES))
    built = set(re.findall(r"""f["']([a-z_.]+\.)\{""", SOURCES))  # f"track.status.{status}"
    families = {key.split(".")[0] for key in STRINGS}
    assert not {key for key in quoted if key.split(".")[0] in families} - set(STRINGS)
    assert not {key for key in STRINGS if key not in quoted and not key.startswith(tuple(built))}


@pytest.fixture
def known_commands(monkeypatch):
    monkeypatch.setattr(i18n, "_command_ids", {"yabus": 42})


def test_commands_in_messages_are_links_once_their_ids_are_known(known_commands):
    # Discord only resolves the English name, whatever the client shows.
    assert "</yabus link:42>" in t(ZH, "error.not_linked") and "</yabus link:42>" in t(EN, "error.not_linked")
    assert mention(ZH, "bus route") == "`/公車 路線`" and mention(EN, "bus route") == "`/bus route`"
    assert command_name(ZH, "yabus unlink") == "yabus 取消連結"


def test_blanks_and_command_links_work_together(known_commands):
    assert t(ZH, "link.already", name="Rider") == "你已經連結 YABus 帳號（Rider）。若要改連其他帳號，先使用 </yabus unlink:42>。"

"""偷 GIF:辨識連結、收藏、挑選與存檔的測試。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from random import Random

from syrupbot.config import Config
from syrupbot.decision import IncomingMessage
from syrupbot.gif_stash import (
    GifStash,
    find_gif_urls,
    gif_label,
    plain_text,
    strip_gif_urls,
)
from syrupbot.gifs import GifPicker
from syrupbot.persona import Persona

_CAT = "https://tenor.com/view/cat-dance-happy-gif-1234567"
_SAD = "https://tenor.com/view/crying-sad-gif-7654321"
_MSG = IncomingMessage(1, "小明", "笑死 " + _CAT, False, False, False, author_id=7)


def _config(**overrides) -> Config:
    base = dict(
        discord_token="x", deepseek_api_key="x", deepseek_base_url="https://x",
        model="m", decision_model="m", temperature=1.0, persona="kokuto",
        decision_strategy="heuristic", reply_probability=0.1, reply_cooldown_seconds=0,
        decision_cooldown_seconds=0, max_context_messages=20,
        allowed_channel_ids=frozenset(), log_level="INFO",
        gif_reply_probability=1.0, gif_cooldown_seconds=0,
    )
    base.update(overrides)
    return Config(**base)


def test_only_long_lived_gif_links_are_stolen() -> None:
    text = (
        f"看這個 {_CAT} 還有 https://media.giphy.com/media/abc/giphy.gif "
        "和 https://cdn.discordapp.com/attachments/1/2/x.gif?ex=1 跟 https://example.com/a.gif"
    )
    assert find_gif_urls(text) == [_CAT, "https://media.giphy.com/media/abc/giphy.gif"]


def test_labels_come_from_the_link() -> None:
    assert gif_label(_CAT) == "cat dance happy"
    assert gif_label("https://giphy.com/gifs/funny-cat-AbC123xyz") == "funny cat"
    assert gif_label("https://media.giphy.com/media/abc/giphy.gif") == ""
    assert gif_label("https://tenor.com/zh-TW/view/%E8%B2%93-%E8%B7%B3%E8%88%9E-gif-99") == "貓 跳舞"


def test_context_text_is_readable_for_the_model() -> None:
    assert strip_gif_urls("笑死 " + _CAT) == "笑死 [GIF:cat dance happy]"
    assert plain_text("笑死 " + _CAT) == "笑死 cat dance happy"


def test_steal_dedupes_and_matches_by_topic(tmp_path: Path) -> None:
    stash = GifStash(tmp_path / "gifs.json", clock=lambda: 1.0)
    assert stash.steal(_CAT, text="笑死 " + _CAT, previous="我家貓在跳舞", author="小明")
    assert stash.steal(_CAT, text=_CAT, previous="又在跳舞", author="小華") is None
    stash.steal(_SAD, text=_SAD, previous="考試考爛了好想哭", author="阿傑")
    assert len(stash) == 2

    rng = Random(0)
    assert stash.best_match("你家的貓會跳舞嗎", rng).url == _CAT
    assert stash.best_match("好想哭喔", rng).url == _SAD
    assert stash.best_match("今天天氣不錯", rng) is None
    assert stash.best_match("貓跳舞", rng, exclude=(_CAT,)) is None


def test_stash_survives_restart_and_drops_least_used(tmp_path: Path) -> None:
    path = tmp_path / "gifs.json"
    ticks = iter(range(10))
    stash = GifStash(path, max_items=2, clock=lambda: float(next(ticks)))
    stash.steal(_CAT, text=_CAT, previous="", author="a")
    stash.mark_used(_CAT)
    stash.steal(_SAD, text=_SAD, previous="", author="b")
    stash.steal("https://tenor.com/view/wow-gif-1", text="", previous="", author="c")
    reloaded = GifStash(path)
    urls = {item.url for item in reloaded._items.values()}
    assert urls == {_CAT, "https://tenor.com/view/wow-gif-1"}  # 沒用過又最舊的被丟掉


def test_picker_steals_and_answers_with_stolen_gif(tmp_path: Path) -> None:
    stash = GifStash(tmp_path / "gifs.json")
    picker = GifPicker(_config(), Persona.load("kokuto"), rng=Random(0), stash=stash)
    stolen = picker.steal(_MSG, "我家貓在跳舞")
    assert [item.url for item in stolen] == [_CAT]

    # 有人要 GIF(黑糖的角色卡沒有 [gifs],只能用偷來的)
    request = IncomingMessage(1, "小華", "黑糖 發個貓跳舞的 gif", False, False, False)
    assert picker.for_request(request).url == _CAT

    # 聊到相關話題時自動回
    chat = IncomingMessage(1, "小華", "我的貓也會跳舞", False, False, False)
    assert picker.for_reply(chat).url == _CAT


def test_gif_for_gif_but_never_the_same_one(tmp_path: Path) -> None:
    stash = GifStash(tmp_path / "gifs.json")
    picker = GifPicker(_config(), Persona.load("kokuto"), rng=Random(0), stash=stash)
    stash.steal(_SAD, text=_SAD, previous="", author="阿傑")
    stash.steal(_CAT, text=_CAT, previous="", author="小明")
    # 有人丟 GIF 過來,就算話題對不上也用別張回敬
    assert picker.for_reply(_MSG).url == _SAD


def test_stealing_can_be_turned_off(tmp_path: Path) -> None:
    stash = GifStash(tmp_path / "gifs.json")
    picker = GifPicker(_config(gif_steal=False), Persona.load("kokuto"), stash=stash)
    assert picker.steal(_MSG, "") == []
    assert len(stash) == 0


def test_bot_gifs_are_stolen_too(tmp_path: Path) -> None:
    stash = GifStash(tmp_path / "gifs.json")
    picker = GifPicker(_config(), Persona.load("kokuto"), stash=stash)
    assert picker.steal(replace(_MSG, author_is_bot=True, author="Elara"), "")


async def test_pipeline_steals_and_shows_readable_context(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, Mock

    from syrupbot.context import ConversationStore
    from syrupbot.decision import ReplyDecision
    from syrupbot.pipeline import ChatPipeline

    persona = Persona.load("kokuto")
    context = ConversationStore(20)
    context.add(1, "小華", "我家貓在跳舞", is_self=False)
    decision = Mock(
        decide=AsyncMock(return_value=ReplyDecision(False, "測試")),
        skip_reason=Mock(return_value=None), channel_allowed=Mock(return_value=True),
    )
    stash = GifStash(tmp_path / "gifs.json")
    picker = GifPicker(_config(gif_reply_probability=0.0), persona, stash=stash)
    pipeline = ChatPipeline(persona, context, decision, Mock(), Mock(), picker)

    await pipeline.handle_turn((_MSG,), 0)
    assert len(stash) == 1
    assert context.messages(1)[-1].content == "笑死 [GIF:cat dance happy]"
    assert pipeline.monitor.counts["gif_steal"] == 1

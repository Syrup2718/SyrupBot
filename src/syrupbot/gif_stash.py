"""偷來的 GIF 收藏:別人貼過的動圖連結,連同當時在聊什麼一起記下來,之後拿來用。

只收 Tenor / Giphy 這類長期有效的連結;Discord 上傳的附件連結大約一天就會失效,
偷了也只會變成壞掉的連結,所以不收。

收藏存在 JSON 檔(預設 data/gifs.json),重啟不會忘。比對「這張適不適合現在」用
中文也適用的字元雙字組(bigram)重疊,不需要外部服務。
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from random import Random
from urllib.parse import unquote, urlsplit

logger = logging.getLogger(__name__)

_URL = re.compile(r"https://[^\s<>]+", re.I)
# 長期有效、Discord 會直接顯示成動圖的來源。
_GIF_HOSTS = ("tenor.com", "giphy.com", "gph.is")
_TENOR_VIEW = re.compile(r"/view/([^/?#]+)")
_GIPHY_GIFS = re.compile(r"/gifs/([^/?#]+)")
_NOISE = re.compile(r"[^\w]+")
_CONTEXT_CHARS = 200
# 至少要有幾個雙字組重疊(例如「跳舞」),才算「跟現在聊的有關」。
_MIN_MATCH = 1


@dataclass
class StolenGif:
    url: str
    label: str  # 從連結猜出來的描述,例如「cat dance」;猜不出來就是空字串
    context: str  # 貼這張時大家在聊什麼(貼圖那則的文字 + 前一則)
    author: str  # 從誰那裡偷來的
    at: float
    uses: int = 0


def find_gif_urls(text: str) -> list[str]:
    """找出訊息裡可以偷的動圖連結。"""
    urls = []
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(").,!?>")
        host = (urlsplit(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in _GIF_HOSTS):
            urls.append(url)
    return urls


def gif_label(url: str) -> str:
    """從 Tenor / Giphy 的網址猜出描述,例如 tenor.com/view/cat-dance-gif-123 → cat dance。"""
    path = unquote(urlsplit(url).path)
    if match := _TENOR_VIEW.search(path):
        # Tenor:描述-gif-數字ID
        words = match.group(1).split("-")
        while words and (words[-1].isdigit() or words[-1].lower() == "gif"):
            words.pop()
    elif match := _GIPHY_GIFS.search(path):
        # Giphy:描述-ID,只有 ID 時沒有描述
        words = match.group(1).split("-")[:-1]
    else:
        return ""
    return " ".join(w for w in words if w and w.lower() != "gif")


def strip_gif_urls(text: str) -> str:
    """把訊息裡的動圖連結換成「[GIF:描述]」,給模型看比較懂。"""
    def replace(match: re.Match[str]) -> str:
        url = match.group(0)
        if not find_gif_urls(url):
            return url
        label = gif_label(url)
        return f"[GIF:{label}]" if label else "[GIF]"

    return _URL.sub(replace, text)


def plain_text(text: str) -> str:
    """比對用:動圖連結只留描述文字,不留網址和「GIF」字樣。"""
    def replace(match: re.Match[str]) -> str:
        url = match.group(0)
        return gif_label(url) if find_gif_urls(url) else url

    return _URL.sub(replace, text).strip()


def _chars(text: str) -> set[str]:
    return set(_NOISE.sub("", text.casefold()))


def _bigrams(text: str) -> set[str]:
    cleaned = _NOISE.sub("", text.casefold())
    return {cleaned[i:i + 2] for i in range(len(cleaned) - 1)}


class GifStash:
    """偷來的 GIF 收藏,有數量上限,超過時丟掉最少用、最舊的。"""

    def __init__(
        self, path: Path | None, *, max_items: int = 200,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._path = path
        self._max = max_items
        self._clock = clock
        self._items: dict[str, StolenGif] = {}
        self._load()

    def __len__(self) -> int:
        return len(self._items)

    def steal(self, url: str, *, text: str, previous: str, author: str) -> StolenGif | None:
        """收下一張動圖;已經有的就只補充語境。回傳新收的那張,重複則回傳 None。"""
        context = " ".join(part for part in (plain_text(previous), plain_text(text)) if part)
        context = context.strip()[:_CONTEXT_CHARS]
        if url in self._items:
            item = self._items[url]
            if context and context not in item.context:
                item.context = f"{item.context} {context}".strip()[-_CONTEXT_CHARS * 2:]
                self._save()
            return None
        item = StolenGif(url, gif_label(url), context, author, self._clock())
        self._items[url] = item
        if len(self._items) > self._max:
            oldest = min(self._items.values(), key=lambda g: (g.uses, g.at))
            del self._items[oldest.url]
        self._save()
        return item

    def best_match(
        self, text: str, rng: Random, *, exclude: tuple[str, ...] = ()
    ) -> StolenGif | None:
        """找跟這段文字最相關的一張;都不相關就回傳 None。"""
        query = _bigrams(plain_text(text))
        chars = _chars(plain_text(text))
        if not query:
            return None
        scored = []
        for item in self._items.values():
            if item.url in exclude:
                continue
            about = f"{item.label} {item.context}"
            shared = len(query & _bigrams(about))
            if shared >= _MIN_MATCH:
                # 雙字組重疊為主,單字重疊只用來分高下。
                scored.append((shared * 10 + len(chars & _chars(about)), item))
        if not scored:
            return None
        best = max(score for score, _ in scored)
        return rng.choice([item for score, item in scored if score == best])

    def random_pick(self, rng: Random, *, exclude: tuple[str, ...] = ()) -> StolenGif | None:
        choices = [item for item in self._items.values() if item.url not in exclude]
        return rng.choice(choices) if choices else None

    def mark_used(self, url: str) -> None:
        if item := self._items.get(url):
            item.uses += 1
            self._save()

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            for raw in data.get("gifs", []):
                item = StolenGif(**raw)
                self._items[item.url] = item
        except (OSError, ValueError, TypeError):
            logger.exception("讀取 GIF 收藏 %s 失敗,先用空的收藏", self._path)

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            payload = {"gifs": [asdict(item) for item in self._items.values()]}
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self._path)
        except OSError:
            logger.exception("儲存 GIF 收藏 %s 失敗", self._path)

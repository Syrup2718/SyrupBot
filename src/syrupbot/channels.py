"""「角色可以在哪些頻道講話」的可變狀態,**每個伺服器各自一份**(可由管理員指令即時調整)。

語意是**允許清單(allowlist)**,以伺服器為單位:
- 某伺服器的清單為空 = 該伺服器所有頻道都可以。
- 清單有內容 = 該伺服器只在清單內的頻道講話與貼表情。
- 一個伺服器怎麼設,完全不影響其他伺服器。

`settings.toml` 的 `[channels] allowed_ids` 是啟動時的初始值,會依頻道所屬的伺服器分開套用;
管理員用指令改過某伺服器後,該伺服器以存檔為準。存檔是 JSON,重啟後不會忘。

判斷「這個頻道屬於哪個伺服器」需要 Discord 的資料,所以由 bot 注入 `guild_of`
查詢函式;本類別本身不碰 Discord,方便測試。decision 與 reaction 都依賴同一個實例。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

GuildLookup = Callable[[int], int | None]


class ChannelPolicy:
    """每個伺服器各自的允許清單;空清單代表該伺服器「所有頻道」。"""

    def __init__(
        self,
        *,
        initial: frozenset[int] = frozenset(),
        path: Path | None = None,
        guild_of: GuildLookup | None = None,
    ) -> None:
        self._path = path
        self._guild_of = guild_of
        # 還沒被指令調整過的伺服器,用這份初始清單(依頻道所屬伺服器分開套用)。
        self._defaults: set[int] = set(initial)
        # 管理員調整過的伺服器:伺服器 ID → 允許的頻道。
        self._guilds: dict[int, set[int]] = {}
        self._legacy = False  # 初始值是否來自舊版存檔(要一起寫回去,不能弄丟)
        if path is not None and path.exists():
            self._load()

    def bind(self, guild_of: GuildLookup) -> None:
        """注入「頻道 → 伺服器」的查詢(bot 建好之後才有)。"""
        self._guild_of = guild_of

    # ── 查詢 ──

    def is_allowed(self, channel_id: int) -> bool:
        """這個頻道允不允許互動(只看它所屬伺服器的清單)。"""
        allowed = self._effective(self._lookup(channel_id))
        return not allowed or channel_id in allowed

    def allowed_ids(self, guild_id: int | None) -> frozenset[int]:
        """某伺服器目前的允許清單(空=該伺服器所有頻道)。"""
        return frozenset(self._effective(guild_id))

    def restricted(self, guild_id: int | None) -> bool:
        """某伺服器是否有設限(False = 該伺服器所有頻道都可以)。"""
        return bool(self._effective(guild_id))

    # ── 管理員調整(只動指定的伺服器)──

    def allow(self, guild_id: int, channel_id: int) -> None:
        """把某頻道加進該伺服器的允許清單。"""
        self._editable(guild_id).add(channel_id)
        self._save()

    def disallow(self, guild_id: int, channel_id: int) -> None:
        """把某頻道移出該伺服器的允許清單。"""
        self._editable(guild_id).discard(channel_id)
        self._save()

    def only(self, guild_id: int, channel_id: int) -> None:
        """設成「這個伺服器只在這一個頻道」。"""
        self._guilds[guild_id] = {channel_id}
        self._save()

    def clear(self, guild_id: int) -> None:
        """解除該伺服器的限制,回到「該伺服器所有頻道都可以」。"""
        self._guilds[guild_id] = set()
        self._save()

    # ── 內部 ──

    def _lookup(self, channel_id: int) -> int | None:
        if self._guild_of is None:
            return None
        try:
            return self._guild_of(channel_id)
        except Exception:  # noqa: BLE001 — 查不到就當作不知道伺服器
            return None

    def _effective(self, guild_id: int | None) -> set[int]:
        """某伺服器實際生效的清單:調整過用存檔,沒調整過用屬於它的初始值。"""
        if guild_id is None:
            # 不知道伺服器(私訊或查不到):沿用整份初始值,跟以前的行為一樣。
            return self._defaults
        if guild_id in self._guilds:
            return self._guilds[guild_id]
        return {cid for cid in self._defaults if self._lookup(cid) == guild_id}

    def _editable(self, guild_id: int) -> set[int]:
        """第一次調整某伺服器時,從它的初始值開始改。"""
        if guild_id not in self._guilds:
            self._guilds[guild_id] = set(self._effective(guild_id))
        return self._guilds[guild_id]

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
            self._guilds = {
                int(gid): {int(cid) for cid in ids}
                for gid, ids in data.get("guilds", {}).items()
            }
            # 舊版存檔是全伺服器共用的一份清單:當成初始值,依伺服器分開套用。
            if data.get("allowed"):
                self._defaults = {int(cid) for cid in data["allowed"]}
                self._legacy = True
        except (OSError, ValueError, AttributeError, TypeError):
            logger.warning("讀取頻道設定失敗,沿用初始值:%s", self._path, exc_info=True)

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, object] = {
                "guilds": {
                    str(gid): sorted(ids) for gid, ids in sorted(self._guilds.items())
                },
            }
            if self._legacy:
                payload["allowed"] = sorted(self._defaults)
            self._path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        except OSError:
            logger.warning("寫入頻道設定失敗:%s", self._path, exc_info=True)

"""頻道政策測試:每個伺服器各自的允許清單與 JSON 持久化。"""

from __future__ import annotations

import json

from syrupbot.channels import ChannelPolicy

# 頻道 → 伺服器:A 伺服器有 1、2、3,B 伺服器有 7、8。
_A, _B = 100, 200
_GUILDS = {1: _A, 2: _A, 3: _A, 7: _B, 8: _B}


def _policy(**kwargs) -> ChannelPolicy:
    return ChannelPolicy(guild_of=_GUILDS.get, **kwargs)


def test_empty_means_all_allowed() -> None:
    policy = _policy()
    assert policy.is_allowed(1) and policy.is_allowed(7) and policy.is_allowed(999)
    assert not policy.restricted(_A)


def test_servers_are_independent() -> None:
    policy = _policy()
    policy.only(_A, 2)
    assert policy.is_allowed(2) is True
    assert policy.is_allowed(1) is False  # A 伺服器的其他頻道被排除
    assert policy.is_allowed(7) is True  # B 伺服器不受影響
    assert policy.is_allowed(8) is True
    assert policy.restricted(_A) and not policy.restricted(_B)


def test_allow_and_disallow_within_a_server() -> None:
    policy = _policy()
    policy.allow(_B, 7)
    assert policy.is_allowed(7) and not policy.is_allowed(8)
    assert policy.is_allowed(1)  # A 不受影響

    policy.disallow(_B, 7)
    # B 的清單空了 → B 回到「所有頻道都可以」
    assert policy.is_allowed(8)
    assert not policy.restricted(_B)


def test_initial_ids_apply_per_server() -> None:
    # 初始值只列了 A 的頻道 1 → 只限制 A,B 照樣全開
    policy = _policy(initial=frozenset({1}))
    assert policy.is_allowed(1) and not policy.is_allowed(2)
    assert policy.is_allowed(7)
    assert policy.allowed_ids(_A) == frozenset({1})
    assert policy.allowed_ids(_B) == frozenset()


def test_first_edit_starts_from_initial_values() -> None:
    policy = _policy(initial=frozenset({1}))
    policy.allow(_A, 2)
    assert policy.allowed_ids(_A) == frozenset({1, 2})


def test_clear_only_resets_that_server() -> None:
    policy = _policy(initial=frozenset({1, 7}))
    policy.clear(_A)
    assert policy.is_allowed(3)  # A 全開
    assert not policy.is_allowed(8)  # B 仍只允許 7


def test_unknown_server_falls_back_to_initial_values() -> None:
    # 私訊或查不到伺服器時,沿用整份初始值(跟以前一樣)
    assert ChannelPolicy().is_allowed(5)
    assert not ChannelPolicy(initial=frozenset({1})).is_allowed(5)


def test_persists_across_instances(tmp_path) -> None:
    path = tmp_path / "channels.json"
    first = _policy(path=path)
    first.only(_A, 2)
    first.allow(_B, 7)

    second = _policy(path=path)
    assert second.allowed_ids(_A) == frozenset({2})
    assert second.allowed_ids(_B) == frozenset({7})
    assert not second.is_allowed(1) and not second.is_allowed(8)


def test_saved_server_overrides_initial(tmp_path) -> None:
    path = tmp_path / "channels.json"
    _policy(path=path).only(_A, 3)
    reloaded = _policy(initial=frozenset({1, 7}), path=path)
    assert reloaded.allowed_ids(_A) == frozenset({3})  # A 以存檔為準
    assert reloaded.allowed_ids(_B) == frozenset({7})  # B 沒調整過,用初始值


def test_old_shared_file_is_split_per_server(tmp_path) -> None:
    path = tmp_path / "channels.json"
    path.write_text(json.dumps({"allowed": [1, 7]}), encoding="utf-8")
    policy = _policy(path=path)
    assert policy.allowed_ids(_A) == frozenset({1})
    assert policy.allowed_ids(_B) == frozenset({7})

    policy.clear(_A)  # 存檔後舊清單也要保留,B 才不會突然全開
    reloaded = _policy(path=path)
    assert not reloaded.restricted(_A)
    assert reloaded.allowed_ids(_B) == frozenset({7})


def test_broken_lookup_is_treated_as_unknown_server() -> None:
    def broken(_: int) -> int:
        raise RuntimeError("discord 還沒準備好")

    assert ChannelPolicy(guild_of=broken).is_allowed(1)

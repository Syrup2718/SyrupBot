"""驗證 /set 子指令只調整下指令的那個伺服器。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from syrupbot.bot import SyrupBot
from syrupbot.channels import ChannelPolicy

_GUILD_A, _GUILD_B = 1, 2
_CHANNELS = {10: _GUILD_A, 20: _GUILD_A, 30: _GUILD_B}


async def test_set_commands_only_touch_their_own_server(tmp_path):
    path = tmp_path / "channels.json"
    ChannelPolicy(path=path).only(_GUILD_A, 10)
    policy = ChannelPolicy(path=path)
    bot = SyrupBot(Mock(), policy)
    policy.bind(_CHANNELS.get)  # 測試裡用固定的「頻道 → 伺服器」對照
    guild = discord.Object(id=123)
    bot.tree.copy_global_to(guild=guild)
    group = bot.tree.get_command("set", guild=guild)
    assert group.default_permissions.manage_guild
    assert {command.name for command in group.commands} == {
        "channel", "allow", "remove", "all", "status",
    }

    send = AsyncMock()
    interaction = SimpleNamespace(
        guild_id=_GUILD_A, response=SimpleNamespace(send_message=send)
    )
    in_a = SimpleNamespace(guild=SimpleNamespace(id=_GUILD_A))
    channel = SimpleNamespace(id=20, mention="<#20>", **vars(in_a))
    existing = SimpleNamespace(id=10, mention="<#10>", **vars(in_a))

    await group.get_command("status").callback(interaction)
    assert "<#10>" in send.await_args.args[0]
    only = group.get_command("channel")
    assert [parameter.name for parameter in only.parameters] == ["channel"]
    await only.callback(interaction, channel=channel)
    assert ChannelPolicy(path=path).allowed_ids(_GUILD_A) == frozenset({20})
    await group.get_command("allow").callback(interaction, channel=existing)
    assert policy.allowed_ids(_GUILD_A) == frozenset({10, 20})
    await group.get_command("remove").callback(interaction, channel=channel)
    assert policy.allowed_ids(_GUILD_A) == frozenset({10})

    # A 伺服器設了限制,B 伺服器完全不受影響
    assert policy.is_allowed(10) and not policy.is_allowed(20)
    assert policy.is_allowed(30)
    assert not policy.restricted(_GUILD_B)

    await group.get_command("all").callback(interaction)
    assert not ChannelPolicy(path=path).restricted(_GUILD_A)
    assert all(call.kwargs["ephemeral"] is True for call in send.await_args_list)

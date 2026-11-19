"""技术支持工单的可信预览和人工确认入口。"""

import asyncio
import re
import sqlite3
from typing import TYPE_CHECKING

from nanobot.bus.events import INBOUND_META_SUPPORT_REVIEW, OutboundMessage
from nanobot.session.display_history import HISTORY_GENERATION_METADATA_KEY
from nanobot.session.keys import session_key_for_channel
from nanobot.session.recovery import RECOVERY_INBOUND_METADATA_KEY
from nanobot.support.cases import SupportCases
from nanobot.support.delivery import confirm_issue
from nanobot.support.evidence import SupportError

if TYPE_CHECKING:
    from nanobot.command.router import CommandContext


async def cmd_support(ctx: "CommandContext") -> OutboundMessage:
    """凭 Gateway 绑定的用户会话确认草稿，模型工具只能请求预览。"""
    session = ctx.session
    metadata = dict(ctx.msg.metadata)
    generation = metadata.get(HISTORY_GENERATION_METADATA_KEY)
    config = ctx.loop.tools_config.support
    content = "用法：/support preview <工单ID> 或 /support confirm <工单ID> <版本>"
    if not config.enabled:
        content = "请先启用技术支持工单工具。"
    elif (ctx.msg.channel != "websocket" or not ctx.is_user_turn or session is None or not session.policy.persist
          or metadata.get(INBOUND_META_SUPPORT_REVIEW) is not True or RECOVERY_INBOUND_METADATA_KEY in metadata
          or not isinstance(generation, str) or not generation):
        content = "请在工单所在的 WebUI 持久会话中提交确认。"
    else:
        parts = ctx.args.split()
        key = session_key_for_channel(ctx.msg.channel, ctx.msg.chat_id)
        cases = SupportCases.for_session(ctx.loop.sessions.sessions_dir, key, generation,
                                         config.github_repository)
        try:
            if len(parts) == 2 and parts[0] == "preview":
                preview = await asyncio.to_thread(cases.preview, parts[1])
                content = preview.render()
                await asyncio.to_thread(cases.record_preview, preview)
            elif len(parts) == 3 and parts[0] == "confirm" and re.fullmatch(r"[1-9][0-9]{0,17}", parts[2]):
                content = await confirm_issue(cases, parts[1], int(parts[2]))
        except SupportError as error:
            content = str(error)
        except sqlite3.Error:
            content = "暂时无法更新工单，请重试。"
    return OutboundMessage(channel=ctx.msg.channel, chat_id=ctx.msg.chat_id, content=content,
                           metadata={**metadata, "render_as": "text"})

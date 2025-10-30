"""Telegram handlers for updates and commands.

This module wires together the membership service with the
python‑telegram‑bot Application.  It defines callback functions for
chat member updates and administrator commands.  Access to admin
commands is restricted to whitelisted user IDs defined in the
configuration.
"""

from __future__ import annotations

import logging
from typing import Optional, Tuple

from telegram import Update, ChatMemberUpdated
from telegram.constants import ChatMemberStatus
from telegram.ext import Application, ContextTypes, CommandHandler, ChatMemberHandler

from .config import settings
from .membership_service import MembershipService
from .scheduler import MembershipScheduler


logger = logging.getLogger(__name__)


def is_admin(user_id: int) -> bool:
    """Return True if the user is allowed to use admin commands."""
    return user_id in settings.admin_ids or user_id == settings.owner_id


class BotHandlers:
    """Container for bot update handlers."""

    def __init__(self, application: Application, scheduler: MembershipScheduler) -> None:
        self.application = application
        self.scheduler = scheduler
        self.service = MembershipService(application, scheduler)

    async def handle_chat_member(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle updates about new chat members.

        When a user joins (via invite link or normal invite), record the
        membership and schedule their removal.
        """
        chat_member_update: ChatMemberUpdated = update.chat_member  # type: ignore[assignment]
        if not chat_member_update:
            return
        new_status = chat_member_update.new_chat_member.status
        if new_status != ChatMemberStatus.MEMBER:
            return
        # For supergroups, ChatMemberUpdated.from_chat_member may include invite link
        invite_link = None
        if chat_member_update.invite_link:
            invite_link = chat_member_update.invite_link.invite_link  # type: ignore[assignment]
        joined_user = chat_member_update.from_user
        logger.info("User %s joined group %s", joined_user.id, update.effective_chat.id)
        # Register join
        self.service.register_join(update, joined_user, invite_link)

    async def cmd_today(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """List members who joined today."""
        user_id = update.effective_user.id
        if not is_admin(user_id):
            return
        args = context.args
        tz = settings.timezone
        order_asc = True
        # Optionally parse [tz] [asc|desc]
        if args:
            # If first arg contains slash (tz) or plus, treat as tz
            tz = args[0]
            if len(args) > 1:
                order = args[1].lower()
                order_asc = order != "desc"
        chat_id = update.effective_chat.id
        memberships = self.service.get_today_memberships(chat_id, tz, asc=order_asc)
        if not memberships:
            await update.message.reply_text("Сегодня никто не вступал.")
            return
        lines = []
        for m in memberships:
            lines.append(
                f"{m.member.first_name or ''} @{m.member.username or ''} (ID {m.member.tg_user_id}) "
                f"— {m.joined_at_utc.strftime('%Y-%m-%d %H:%M:%S')} UTC"
            )
        await update.message.reply_text("\n".join(lines))

    def _parse_extend_args(self, args: list[str]) -> Optional[Tuple[str, int, bool]]:
        """Parse arguments for /extend and /set commands.

        Returns tuple (selector, days, add_mode) or None if parse fails.
        """
        if len(args) != 2:
            return None
        selector = args[0]
        duration = args[1]
        add_mode = False
        if duration.startswith("+"):
            add_mode = True
            duration = duration[1:]
        try:
            days = int(duration)
        except ValueError:
            return None
        return selector, days, add_mode

    async def cmd_extend(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Extend a member's access."""
        user_id = update.effective_user.id
        if not is_admin(user_id):
            return
        parsed = self._parse_extend_args(context.args)
        if not parsed:
            await update.message.reply_text("Использование: /extend <@username|id|phone> <N|+N>")
            return
        selector, days, add_mode = parsed
        success, message = self.service.extend_membership(
            chat_id=update.effective_chat.id,
            selector=selector,
            days=days,
            add_mode=add_mode,
            admin_id=user_id,
        )
        await update.message.reply_text(message if success else f"Ошибка: {message}")

    async def cmd_set(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Set a new expiry for a member."""
        user_id = update.effective_user.id
        if not is_admin(user_id):
            return
        parsed = self._parse_extend_args(context.args)
        if not parsed:
            await update.message.reply_text("Использование: /set <@username|id|phone> <N>")
            return
        selector, days, _ = parsed
        # Force non-add mode
        success, message = self.service.extend_membership(
            chat_id=update.effective_chat.id,
            selector=selector,
            days=days,
            add_mode=False,
            admin_id=user_id,
        )
        await update.message.reply_text(message if success else f"Ошибка: {message}")

    async def cmd_info(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Show membership info."""
        user_id = update.effective_user.id
        if not is_admin(user_id):
            return
        if not context.args:
            await update.message.reply_text("Использование: /info <@username|id|phone>")
            return
        selector = context.args[0]
        info_text = self.service.get_membership_info(update.effective_chat.id, selector)
        if not info_text:
            await update.message.reply_text("Пользователь не найден или не активен.")
            return
        await update.message.reply_text(info_text)

    def register_handlers(self) -> None:
        """Register all handlers with the application."""
        # Chat member updates (join/leave)
        self.application.add_handler(ChatMemberHandler(self.handle_chat_member, ChatMemberHandler.CHAT_MEMBER))
        # Commands
        self.application.add_handler(CommandHandler("today", self.cmd_today))
        self.application.add_handler(CommandHandler("extend", self.cmd_extend))
        self.application.add_handler(CommandHandler("set", self.cmd_set))
        self.application.add_handler(CommandHandler("info", self.cmd_info))

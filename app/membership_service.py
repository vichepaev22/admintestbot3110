"""Business logic for managing memberships.

This module provides a high‑level service class that encapsulates
operations related to group membership: registering new members,
extending or setting expiry dates, retrieving information and
notifying the owner.  It coordinates between the database, the
scheduler and the Telegram API.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, date
from typing import List, Optional, Tuple

from telegram import Update, User
from telegram.ext import Application

from .config import settings
from .database import session_scope
from .models import (
    Base,
    Group,
    Member,
    Membership,
    MembershipStatus,
    Extension,
    ExtensionMode,
    EventLog,
    EventType,
)
from .scheduler import MembershipScheduler


logger = logging.getLogger(__name__)


class MembershipService:
    """Service for managing membership lifecycle."""

    def __init__(self, application: Application, scheduler: MembershipScheduler) -> None:
        self.application = application
        self.scheduler = scheduler

    def _get_or_create_group(self, session, chat_id: int, title: str) -> Group:
        group = session.query(Group).filter_by(tg_chat_id=chat_id).one_or_none()
        if not group:
            group = Group(tg_chat_id=chat_id, title=title)
            session.add(group)
            session.flush()
        return group

    def _get_or_create_member(self, session, group: Group, tg_user: User) -> Member:
        member = (
            session.query(Member)
            .filter_by(group_id=group.id, tg_user_id=tg_user.id)
            .one_or_none()
        )
        if not member:
            member = Member(
                group_id=group.id,
                tg_user_id=tg_user.id,
                username=tg_user.username,
                first_name=tg_user.first_name,
                last_name=tg_user.last_name,
            )
            session.add(member)
            session.flush()
        else:
            # Update names if they changed
            member.username = tg_user.username
            member.first_name = tg_user.first_name
            member.last_name = tg_user.last_name
        return member

    def register_join(
        self,
        update: Update,
        joined_user: User,
        invite_link: Optional[str] = None,
    ) -> None:
        """Register a new member join event.

        Create or update the group and member records, add a
        membership entry with an expiry 30 days from now, schedule
        removal and notify the owner.
        """
        joined_at = datetime.utcnow()
        expires_at = joined_at + timedelta(days=settings.default_duration_days)
        with session_scope() as session:
            group = self._get_or_create_group(session, update.effective_chat.id, update.effective_chat.title or "")
            member = self._get_or_create_member(session, group, joined_user)
            membership = (
                session.query(Membership)
                .filter_by(group_id=group.id, member_id=member.id)
                .one_or_none()
            )
            if membership:
                # Update existing membership
                membership.joined_at_utc = joined_at
                membership.expires_at_utc = expires_at
                membership.status = MembershipStatus.active
                membership.invite_link = invite_link
            else:
                membership = Membership(
                    group_id=group.id,
                    member_id=member.id,
                    joined_at_utc=joined_at,
                    expires_at_utc=expires_at,
                    status=MembershipStatus.active,
                    invite_link=invite_link,
                )
                session.add(membership)
            session.flush()
            # Log join event
            event = EventLog(
                group_id=group.id,
                member_id=member.id,
                membership_id=membership.id,
                type=EventType.join,
                payload=f"invite_link={invite_link}",
            )
            session.add(event)
            session.flush()
            # Schedule removal
            self.scheduler.schedule_removal(membership.id, membership.expires_at_utc)
        # Notify owner
        try:
            owner_id = settings.owner_id
            text = (
                f"👤 Новый участник: {joined_user.first_name or ''} @{joined_user.username or ''} "
                f"(ID {joined_user.id})\n"
                f"Вступил: {joined_at.strftime('%Y-%m-%d %H:%M:%S')} UTC\n"
                f"Истекает: {expires_at.strftime('%Y-%m-%d %H:%M:%S')} UTC"
            )
            if invite_link:
                text += f"\nСсылка: {invite_link}"
            self.application.create_task(
                self.application.bot.send_message(chat_id=owner_id, text=text)
            )
        except Exception as exc:
            logger.warning("Failed to send join notification: %s", exc)

    def _find_membership_by_selector(self, session, group_id: int, selector: str) -> Optional[Membership]:
        """Find an active membership in the group by selector.

        The selector can be a username starting with '@', a numeric Telegram
        user ID or a phone number in E.164 format.  Only active
        memberships are returned.
        """
        query = session.query(Membership).join(Member).filter(
            Membership.group_id == group_id, Membership.status == MembershipStatus.active
        )
        # Username selector
        if selector.startswith("@"):  # username
            uname = selector[1:]
            return query.filter(Member.username.ilike(uname)).one_or_none()
        # Numeric ID
        if selector.isdigit():
            uid = int(selector)
            return query.filter(Member.tg_user_id == uid).one_or_none()
        # Phone number (E.164)
        if selector.startswith("+"):
            phone = selector
            # search by full phone if stored
            return query.filter(Member.phone_e164 == phone).one_or_none()
        return None

    def extend_membership(
        self,
        chat_id: int,
        selector: str,
        days: int,
        add_mode: bool,
        admin_id: int,
    ) -> Tuple[bool, str]:
        """Extend or set a membership expiry.

        Returns a tuple (success, message) describing the outcome.
        """
        if days < 1:
            return False, "Количество дней должно быть 1 или больше."
        with session_scope() as session:
            membership = self._find_membership_by_selector(session, chat_id, selector)
            if not membership:
                return False, "Пользователь не найден или не активен."
            old_expiry = membership.expires_at_utc
            if add_mode:
                # Add N days to current expiry
                membership.expires_at_utc = old_expiry + timedelta(days=days)
                mode = ExtensionMode.add
                delta = days
            else:
                # Set new expiry N days from now
                membership.expires_at_utc = datetime.utcnow() + timedelta(days=days)
                mode = ExtensionMode.set
                delta = days
            session.add(membership)
            session.flush()
            # Record extension
            ext = Extension(
                membership_id=membership.id,
                delta_days=delta,
                mode=mode,
                by_admin_id=admin_id,
            )
            session.add(ext)
            # Log event
            evt = EventLog(
                group_id=membership.group_id,
                member_id=membership.member_id,
                membership_id=membership.id,
                type=EventType.extend,
                payload=f"mode={mode.value},days={delta}",
            )
            session.add(evt)
            session.flush()
            # Reschedule removal
            self.scheduler.schedule_removal(membership.id, membership.expires_at_utc)
            new_expiry = membership.expires_at_utc
        return True, (
            f"Срок доступа для {selector} продлён."
            f" Было до {old_expiry.strftime('%Y-%m-%d %H:%M:%S')} UTC,"
            f" теперь до {new_expiry.strftime('%Y-%m-%d %H:%M:%S')} UTC."
        )

    def get_today_memberships(self, chat_id: int, tz: str, asc: bool = True) -> List[Membership]:
        """Return memberships that were created today in a given time zone.

        The `joined_at_utc` field is converted to the provided time zone
        to determine whether it falls on the same calendar day as
        `datetime.now(tz)`.  Only active memberships are returned.
        """
        import pytz
        tzinfo = pytz.timezone(tz)
        now_tz = datetime.utcnow().astimezone(tzinfo)
        start_of_day = now_tz.replace(hour=0, minute=0, second=0, microsecond=0)
        end_of_day = start_of_day + timedelta(days=1)
        start_utc = start_of_day.astimezone(pytz.utc).replace(tzinfo=None)
        end_utc = end_of_day.astimezone(pytz.utc).replace(tzinfo=None)
        with session_scope() as session:
            query = (
                session.query(Membership)
                .filter(
                    Membership.group_id == (
                        session.query(Group.id).filter(Group.tg_chat_id == chat_id).scalar_subquery()
                    ),
                    Membership.status == MembershipStatus.active,
                    Membership.joined_at_utc >= start_utc,
                    Membership.joined_at_utc < end_utc,
                )
            )
            if asc:
                query = query.order_by(Membership.joined_at_utc.asc())
            else:
                query = query.order_by(Membership.joined_at_utc.desc())
            members = query.all()
            return members

    def get_membership_info(self, chat_id: int, selector: str) -> Optional[str]:
        """Return a formatted string with membership info for a selector."""
        with session_scope() as session:
            membership = self._find_membership_by_selector(session, chat_id, selector)
            if not membership:
                return None
            joined = membership.joined_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')
            expires = membership.expires_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')
            return (
                f"Пользователь: {membership.member.first_name or ''} "
                f"@{membership.member.username or ''} (ID {membership.member.tg_user_id})\n"
                f"Вступил: {joined}\n"
                f"Истекает: {expires}\n"
                f"Статус: {membership.status.value}"
            )

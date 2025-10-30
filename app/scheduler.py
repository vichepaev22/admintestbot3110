"""Asynchronous task scheduler for membership expiries.

This module wraps APScheduler's ``AsyncIOScheduler`` to schedule
membership expiry tasks.  When a membership's expiry is reached, the
member is removed from the group via the Telegram bot.  Scheduled jobs
are recreated on application startup from persisted membership data.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from telegram import ChatPermissions
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError, BadRequest
from telegram.ext import Application

from .database import session_scope
from .models import Membership, MembershipStatus, EventLog, EventType


logger = logging.getLogger(__name__)


class MembershipScheduler:
    """Manages scheduling of membership expiry tasks."""

    def __init__(self, application: Application) -> None:
        self.application = application
        self.scheduler: AsyncIOScheduler = AsyncIOScheduler(timezone="UTC")
        self.started: bool = False

    async def start(self) -> None:
        """Start the underlying APScheduler.

        The scheduler must be started after the event loop is running.  It
        will then begin executing scheduled jobs.
        """
        if not self.started:
            self.scheduler.start()
            self.started = True
            logger.info("Membership scheduler started")

    def shutdown(self) -> None:
        """Shutdown the scheduler gracefully."""
        if self.started:
            self.scheduler.shutdown()
            logger.info("Membership scheduler shut down")

    def schedule_removal(self, membership_id: int, expires_at: datetime) -> None:
        """Schedule a job to remove a member when their membership expires."""
        now = datetime.utcnow().replace(tzinfo=None)
        run_time = expires_at.replace(tzinfo=None)
        if run_time < now:
            run_time = now + timedelta(seconds=5)
        trigger = DateTrigger(run_date=run_time)
        job_id = f"expire_{membership_id}"
        # Remove existing job for this membership id if present
        existing = self.scheduler.get_job(job_id)
        if existing:
            existing.remove()
        self.scheduler.add_job(
            self._expire_membership_job,
            trigger=trigger,
            id=job_id,
            args=[membership_id],
            misfire_grace_time=3600,
            coalesce=True,
        )
        logger.info("Scheduled expiry for membership %s at %s", membership_id, run_time)

    async def _expire_membership_job(self, membership_id: int) -> None:
        """Job executed by the scheduler to remove an expired member."""
        logger.info("Running expiry job for membership %s", membership_id)
        with session_scope() as session:
            membership = session.get(Membership, membership_id)
            if not membership:
                logger.warning("Membership %s not found during expiry job", membership_id)
                return
            if membership.status != MembershipStatus.active:
                logger.info("Membership %s status is %s; skipping removal", membership_id, membership.status)
                return
            # Mark as expired before attempting removal
            membership.status = MembershipStatus.expired
            session.add(membership)
            session.flush()

            group_id = membership.group.tg_chat_id
            user_id = membership.member.tg_user_id
            try:
                # Kick the member: ban and immediately unban to force removal
                await self.application.bot.ban_chat_member(chat_id=group_id, user_id=user_id)
                await self.application.bot.unban_chat_member(chat_id=group_id, user_id=user_id, only_if_banned=True)
                logger.info("Removed expired member %s from group %s", user_id, group_id)
            except BadRequest as exc:
                # Possibly due to insufficient rights or trying to remove an admin/owner
                logger.error("Failed to remove user %s from group %s: %s", user_id, group_id, exc)
                # Log event
                event = EventLog(
                    group_id=membership.group_id,
                    member_id=membership.member_id,
                    membership_id=membership_id,
                    type=EventType.error,
                    payload=str(exc),
                )
                session.add(event)
                return
            # Log expire event
            event = EventLog(
                group_id=membership.group_id,
                member_id=membership.member_id,
                membership_id=membership.id,
                type=EventType.expire,
                payload="expired",
            )
            session.add(event)
        # Send notification to owner
        try:
            owner_id = int(self.application.bot_data.get("owner_id"))
            await self.application.bot.send_message(
                chat_id=owner_id,
                text=(
                    f"🔔 Пользователь {membership.member.first_name or ''}"
                    f" @{membership.member.username or ''} (ID {membership.member.tg_user_id}) "
                    f"был удалён из группы за истечение срока."
                ).strip(),
            )
        except Exception as exc:
            logger.warning("Failed to send expiry notification: %s", exc)

    async def restore_jobs(self) -> None:
        """Restore jobs for all active memberships on startup."""
        with session_scope() as session:
            memberships = (
                session.query(Membership)
                .filter(Membership.status == MembershipStatus.active)
                .all()
            )
            logger.info("Restoring %d scheduled expiry jobs", len(memberships))
            for membership in memberships:
                self.schedule_removal(membership.id, membership.expires_at_utc)

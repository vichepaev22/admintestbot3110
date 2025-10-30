"""SQLAlchemy models for the Telegram membership bot.

The database schema reflects the needs of a closed group membership
management system.  It tracks groups, members, memberships, extensions
and events.  Only a subset of the full specification is implemented in
the MVP, but the structure leaves room for future expansion.
"""

from __future__ import annotations

import enum
import hashlib
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship


# Base class for declarative models
Base = declarative_base()


class MembershipStatus(enum.Enum):
    """Possible states of a membership."""

    active = "active"
    expired = "expired"
    removed = "removed"


class ExtensionMode(enum.Enum):
    """Modes for extending a membership."""

    set = "set"
    add = "add"


class Group(Base):
    """A Telegram chat/group that the bot manages."""

    __tablename__ = "groups"

    id = Column(Integer, primary_key=True)
    tg_chat_id = Column(Integer, unique=True, nullable=False)
    title = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    # Relationships
    memberships = relationship("Membership", back_populates="group")
    events = relationship("EventLog", back_populates="group")


class Member(Base):
    """A Telegram user who has been seen in the group."""

    __tablename__ = "members"
    __table_args__ = (UniqueConstraint("tg_user_id", "group_id", name="uix_member_user_group"),)

    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    tg_user_id = Column(Integer, nullable=False)
    username = Column(String(255), nullable=True)
    first_name = Column(String(255), nullable=True)
    last_name = Column(String(255), nullable=True)
    phone_e164 = Column(String(32), nullable=True)
    phone_hash = Column(String(64), nullable=True)
    is_admin = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    # Relationships
    group = relationship("Group", back_populates="memberships")
    memberships = relationship("Membership", back_populates="member")

    def set_phone(self, phone: str) -> None:
        """Store the phone number and its hash.

        Phone numbers are considered personal data; we store the full E.164
        number and also a SHA‑256 hash for secure comparisons without
        revealing the raw number in logs or notifications.
        """
        self.phone_e164 = phone
        # Compute a hex digest of the phone number
        self.phone_hash = hashlib.sha256(phone.encode()).hexdigest()


class Membership(Base):
    """A membership record linking a member to a group with an expiry."""

    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("group_id", "member_id", name="uix_membership_group_member"),
    )

    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    member_id = Column(Integer, ForeignKey("members.id"), nullable=False)
    joined_at_utc = Column(DateTime(timezone=True), nullable=False)
    expires_at_utc = Column(DateTime(timezone=True), nullable=False)
    status = Column(
        enum.Enum(MembershipStatus),
        default=MembershipStatus.active,
        nullable=False,
    )
    invite_link = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    # Relationships
    group = relationship("Group", back_populates="memberships")
    member = relationship("Member", back_populates="memberships")
    extensions = relationship("Extension", back_populates="membership")
    events = relationship("EventLog", back_populates="membership")


class Extension(Base):
    """Records each extension or setting of membership expiry."""

    __tablename__ = "extensions"

    id = Column(Integer, primary_key=True)
    membership_id = Column(Integer, ForeignKey("memberships.id"), nullable=False)
    delta_days = Column(Integer, nullable=False)
    mode = Column(enum.Enum(ExtensionMode), nullable=False)
    by_admin_id = Column(Integer, nullable=False)  # Telegram user ID of the admin performing the extension
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    membership = relationship("Membership", back_populates="extensions")


class Admin(Base):
    """Whitelisted administrators/owners allowed to use bot commands."""

    __tablename__ = "admins"

    id = Column(Integer, primary_key=True)
    tg_user_id = Column(Integer, unique=True, nullable=False)
    role = Column(String(32), default="admin", nullable=False)  # roles: owner, admin
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class EventType(enum.Enum):
    """Types of events captured in the event log."""

    join = "join"
    extend = "extend"
    expire = "expire"
    remove = "remove"
    error = "error"


class EventLog(Base):
    """Historical log of bot events.

    Each significant action (join, extend, expire, removal, error) writes a
    record to this table.  The payload field stores structured
    information (e.g. JSON encoded string) about the event.
    """

    __tablename__ = "events_log"

    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    member_id = Column(Integer, ForeignKey("members.id"), nullable=True)
    membership_id = Column(Integer, ForeignKey("memberships.id"), nullable=True)
    type = Column(enum.Enum(EventType), nullable=False)
    payload = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    group = relationship("Group", back_populates="events")
    membership = relationship("Membership", back_populates="events")

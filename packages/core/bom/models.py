"""SQLAlchemy 2.0 ORM models for the PLM BOM configuration state machine.

All types are portable between SQLite (default) and PostgreSQL.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from opendatum.bom.enums import AclLevel, ChangeType, LifecycleState, RevisionRule
from opendatum.db import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _enum_values(enum_cls: Any) -> list[str]:
    return [member.value for member in enum_cls]


def _enum_column(enum_cls: Any, length: int, name: str) -> Enum:
    """Portable string-backed enum (no native PostgreSQL ENUM type, no CHECK DDL)."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=length,
        values_callable=_enum_values,
        validate_strings=True,
    )


class Supplier(Base):
    """Supplier master data."""

    __tablename__ = "suppliers"

    supplier_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    region: Mapped[str | None] = mapped_column(String(16), nullable=True)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    moq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_tier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_single_source: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Item(Base):
    """Revision-independent identity of a part or assembly."""

    __tablename__ = "items"

    item_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    supplier_id: Mapped[str | None] = mapped_column(
        ForeignKey("suppliers.supplier_id"), nullable=True
    )
    acl_level: Mapped[AclLevel] = mapped_column(
        _enum_column(AclLevel, 16, "acl_level"), nullable=False, default=AclLevel.PUBLIC
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    revisions: Mapped[list[ItemRevision]] = relationship(
        back_populates="item", order_by="ItemRevision.major_rank, ItemRevision.minor_seq"
    )


class ItemRevision(Base):
    """One revision (major_rev.minor_seq) of an item with its lifecycle state."""

    __tablename__ = "item_revisions"
    __table_args__ = (
        UniqueConstraint("item_id", "major_rev", "minor_seq", name="uq_item_revisions_label"),
        UniqueConstraint("item_id", "major_rank", "minor_seq", name="uq_item_revisions_rank"),
        CheckConstraint("major_rank >= 1 AND minor_seq >= 1", name="positive_sequence"),
        # At most one In-Work revision per item, enforced in the database on both engines.
        Index(
            "uq_item_revisions_single_in_work",
            "item_id",
            unique=True,
            sqlite_where=text("lifecycle_state = 'In-Work'"),
            postgresql_where=text("lifecycle_state = 'In-Work'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.item_id"), nullable=False, index=True
    )
    major_rev: Mapped[str] = mapped_column(String(8), nullable=False)
    major_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    minor_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    lifecycle_state: Mapped[LifecycleState] = mapped_column(
        _enum_column(LifecycleState, 32, "lifecycle_state"),
        nullable=False,
        default=LifecycleState.IN_WORK,
    )
    parent_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey("item_revisions.id"), nullable=True
    )
    change_type: Mapped[ChangeType | None] = mapped_column(
        _enum_column(ChangeType, 32, "change_type"), nullable=True
    )
    change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    unit_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    blueprint_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    item: Mapped[Item] = relationship(back_populates="revisions")
    edges: Mapped[list[BomEdge]] = relationship(
        back_populates="parent_revision",
        order_by="BomEdge.find_no",
        cascade="all, delete-orphan",
    )

    @property
    def label(self) -> str:
        """Human-readable revision label such as ``A.1``."""
        return f"{self.major_rev}.{self.minor_seq}"


class BomEdge(Base):
    """Non-exact BOM line: a parent revision points to a child *item* (revision floats)."""

    __tablename__ = "bom_edges"
    __table_args__ = (
        UniqueConstraint("parent_rev_id", "find_no", name="uq_bom_edges_parent_find_no"),
        CheckConstraint("qty > 0", name="positive_qty"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    parent_rev_id: Mapped[int] = mapped_column(
        ForeignKey("item_revisions.id"), nullable=False, index=True
    )
    child_item_id: Mapped[str] = mapped_column(
        ForeignKey("items.item_id"), nullable=False, index=True
    )
    find_no: Mapped[int] = mapped_column(Integer, nullable=False)
    qty: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default="EA")
    is_phantom: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    parent_revision: Mapped[ItemRevision] = relationship(back_populates="edges")


class PinLedger(Base):
    """Immutable 1:1 PIN snapshot of a fully resolved configuration tree."""

    __tablename__ = "pin_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pin_code: Mapped[str] = mapped_column(String(96), nullable=False, unique=True)
    root_rev_id: Mapped[int] = mapped_column(
        ForeignKey("item_revisions.id"), nullable=False, index=True
    )
    revision_rule: Mapped[RevisionRule] = mapped_column(
        _enum_column(RevisionRule, 32, "revision_rule"), nullable=False
    )
    parent_pin_id: Mapped[int | None] = mapped_column(
        ForeignKey("pin_ledger.id"), nullable=True
    )
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


class EcnRecord(Base):
    """Historical / open engineering change notice."""

    __tablename__ = "ecn_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ecn_id: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    ecn_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    target_item_id: Mapped[str] = mapped_column(
        ForeignKey("items.item_id"), nullable=False, index=True
    )
    from_rev: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_rev: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    unit_cost_delta_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    affected_top_assemblies: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    disposition: Mapped[str | None] = mapped_column(Text, nullable=True)

"""Enumerations for the PLM configuration state machine."""

from __future__ import annotations

from enum import StrEnum


class LifecycleState(StrEnum):
    """Lifecycle of an item revision: In-Work -> Frozen -> Pinned -> Tree Released."""

    IN_WORK = "In-Work"
    FROZEN = "Frozen"
    PINNED = "1:1 PIN Pinned"
    RELEASED = "Released"
    TREE_RELEASED = "Tree Released"


class AclLevel(StrEnum):
    """Access-control level of an item (and viewer clearance)."""

    PUBLIC = "public"
    RESTRICTED = "restricted"


class BumpType(StrEnum):
    """Kind of revision bump: A.3 -> B.1 (MAJOR) or A.1 -> A.2 (MINOR)."""

    MAJOR = "MAJOR"
    MINOR = "MINOR"


class ChangeType(StrEnum):
    """Nature of a revision change, which decides the deterministic freeze checks."""

    DRAWING_CHANGE = "DRAWING_CHANGE"
    METADATA_ONLY = "METADATA_ONLY"
    BOM_ONLY = "BOM_ONLY"


class RevisionRule(StrEnum):
    """Floating-revision resolution rule used when walking a BOM."""

    LATEST_WORKING = "LATEST_WORKING"
    LATEST_FROZEN = "LATEST_FROZEN"


class SharedPartStrategy(StrEnum):
    """How to bump a shared part (where_used_count > 1)."""

    NOTIFY_BUMP = "notify_bump"
    FORK_PART = "fork_part"

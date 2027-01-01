"""Domain exceptions raised by the deterministic PLM rules."""

from __future__ import annotations


class PlmDomainError(Exception):
    """Base class of every PLM domain rule violation."""


class PlmValidationError(PlmDomainError, ValueError):
    """Malformed input (missing reason, bad quantity, duplicate key, ...)."""


class ItemNotFoundError(PlmDomainError, LookupError):
    """The referenced item does not exist."""


class RevisionNotFoundError(PlmDomainError, LookupError):
    """The referenced item revision does not exist."""


class PinNotFoundError(PlmDomainError, LookupError):
    """The referenced PIN code does not exist in the ledger."""


class InvalidStateTransitionError(PlmDomainError):
    """The requested lifecycle transition or mutation is not allowed in the current state."""


class UnchangedBlueprintError(PlmDomainError):
    """A DRAWING_CHANGE revision carries the same blueprint SHA-256 as its source."""


class NoEffectiveChangeError(PlmDomainError):
    """A METADATA_ONLY / BOM_ONLY revision has no deterministic effective change."""


class SharedPartProtectionError(PlmDomainError):
    """Bumping a shared part (where_used_count > 1) requires an explicit strategy."""

    def __init__(self, item_id: str, parents: list[str]) -> None:
        self.item_id = item_id
        self.parents = parents
        super().__init__(
            f"Item {item_id!r} is shared by {len(parents)} parents ({', '.join(parents)}); "
            "specify strategy 'notify_bump' or 'fork_part'."
        )


class BomCycleError(PlmDomainError):
    """The BOM would no longer be a DAG."""

    def __init__(self, path: list[str]) -> None:
        self.path = path
        super().__init__("BOM cycle detected: " + " -> ".join(path))


class PinPrerequisiteError(PlmDomainError):
    """A 1:1 PIN requires the whole tree to be resolved and free of In-Work revisions."""

    def __init__(self, offenders: list[str]) -> None:
        self.offenders = offenders
        super().__init__("PIN prerequisites not met: " + "; ".join(offenders))

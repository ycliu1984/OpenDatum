"""Deterministic PLM BOM state-machine tests (in-memory SQLite, no LLM)."""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateIndex, CreateTable

from opendatum.bom.enums import (
    AclLevel,
    BumpType,
    ChangeType,
    LifecycleState,
    RevisionRule,
    SharedPartStrategy,
)
from opendatum.bom.exceptions import (
    BomCycleError,
    InvalidStateTransitionError,
    ItemNotFoundError,
    NoEffectiveChangeError,
    PinNotFoundError,
    PinPrerequisiteError,
    PlmDomainError,
    PlmValidationError,
    SharedPartProtectionError,
    UnchangedBlueprintError,
)
from opendatum.bom.models import BomEdge, EcnRecord, Item, ItemRevision, PinLedger
from opendatum.bom.schemas import BomTreeNode
from opendatum.bom.service import (
    BomService,
    major_rank_of,
    major_rev_of,
    next_major_rev,
)
from opendatum.db import Base, create_db_engine

DATASET_DIR = Path(__file__).resolve().parent.parent / "examples" / "datasets"

IN_WORK = LifecycleState.IN_WORK
FROZEN = LifecycleState.FROZEN
PINNED = LifecycleState.PINNED
RELEASED = LifecycleState.RELEASED
TREE_RELEASED = LifecycleState.TREE_RELEASED


def sha(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db_session:
        yield db_session
    engine.dispose()


@pytest.fixture
def svc(session: Session) -> BomService:
    return BomService(session)


@pytest.fixture
def demo(svc: BomService) -> BomService:
    svc.import_demo_dataset()
    return svc


def make_item(
    svc: BomService,
    item_id: str,
    *,
    blueprint: str | None = None,
    acl: AclLevel = AclLevel.PUBLIC,
    freeze: bool = False,
) -> ItemRevision:
    svc.create_item(item_id, f"Item {item_id}", category="test", acl_level=acl)
    rev = svc.create_initial_revision(item_id, description="initial", blueprint_sha256=blueprint)
    if freeze:
        svc.freeze_revision(item_id, "A", 1)
    return rev


def bump(svc: BomService, item_id: str, seed: str, **kwargs: object) -> ItemRevision:
    """Bump with a new drawing and freeze it (DRAWING_CHANGE)."""
    result = svc.create_next_revision(item_id, blueprint_sha256=sha(seed), **kwargs)  # type: ignore[arg-type]
    rev = result.revision
    return svc.freeze_revision(rev.item_id, rev.major_rev, rev.minor_seq)


# ----------------------------------------------------------------------------- revision labels
def test_major_rank_sequence_a_z_aa_ab() -> None:
    assert [major_rank_of(x) for x in ("A", "B", "Z", "AA", "AB", "AZ", "BA", "ZZ", "AAA")] == [
        1, 2, 26, 27, 28, 52, 53, 702, 703,
    ]  # fmt: skip
    for rank in (1, 26, 27, 28, 52, 53, 702, 703, 1000):
        assert major_rank_of(major_rev_of(rank)) == rank
    assert next_major_rev("A") == "B"
    assert next_major_rev("Z") == "AA"
    assert next_major_rev("AA") == "AB"
    assert next_major_rev("AZ") == "BA"
    assert next_major_rev("ZZ") == "AAA"


@pytest.mark.parametrize("bad", ["", "a", "A1", "1", "A-B"])
def test_invalid_major_rev_rejected(bad: str) -> None:
    with pytest.raises(PlmValidationError):
        major_rank_of(bad)
    with pytest.raises(PlmValidationError):
        major_rev_of(0)


# ----------------------------------------------------------------------------- import + schema
def test_import_demo_dataset_is_idempotent(svc: BomService, session: Session) -> None:
    first = svc.import_demo_dataset()
    expected_revisions = len(json.loads((DATASET_DIR / "item_revisions.json").read_text("utf-8")))
    with (DATASET_DIR / "bom_edges.csv").open(encoding="utf-8", newline="") as handle:
        expected_edges = len(list(csv.DictReader(handle)))
    assert first["item_revisions"] == expected_revisions
    assert first["bom_edges"] == expected_edges
    assert first["suppliers"] == 4 and first["ecn_records"] == 3 and first["items"] > 10

    second = svc.import_demo_dataset()
    assert set(second.values()) == {0}
    assert len(session.scalars(select(ItemRevision)).all()) == expected_revisions
    assert len(session.scalars(select(BomEdge)).all()) == expected_edges
    assert len(session.scalars(select(EcnRecord)).all()) == 3


def test_imported_major_rank_and_parent_pointer(demo: BomService) -> None:
    rev_b = demo.get_revision("PRT-LNK-UPPER", "B", 1)
    rev_a = demo.get_revision("PRT-LNK-UPPER", "A", 1)
    assert rev_b.major_rank == 2 and rev_a.major_rank == 1
    assert rev_b.parent_revision_id == rev_a.id
    assert rev_b.lifecycle_state == IN_WORK and rev_a.lifecycle_state == FROZEN


def test_unique_find_no_per_parent_revision(svc: BomService, session: Session) -> None:
    parent = make_item(svc, "P")
    make_item(svc, "C")
    session.add(BomEdge(parent_rev_id=parent.id, child_item_id="C", find_no=10, qty=1))
    session.flush()
    session.add(BomEdge(parent_rev_id=parent.id, child_item_id="C", find_no=10, qty=2))
    with pytest.raises(IntegrityError):
        session.flush()


def test_database_blocks_second_in_work_revision(svc: BomService, session: Session) -> None:
    make_item(svc, "X")
    session.add(
        ItemRevision(item_id="X", major_rev="B", major_rank=2, minor_seq=1, lifecycle_state=IN_WORK)
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_ddl_compiles_on_postgresql_dialect() -> None:
    dialect = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        assert str(CreateTable(table).compile(dialect=dialect))
        for index in table.indexes:
            assert str(CreateIndex(index).compile(dialect=dialect))
    partial = next(
        i for i in Base.metadata.tables["item_revisions"].indexes if i.unique and i.dialect_options
    )
    assert "WHERE" in str(CreateIndex(partial).compile(dialect=dialect))


# ----------------------------------------------------------------------------- revisioning
def test_single_in_work_per_item_and_source_must_be_frozen(demo: BomService) -> None:
    # PRT-LNK-UPPER already has B.1 In-Work -> no further bump at all.
    with pytest.raises(InvalidStateTransitionError):
        demo.create_next_revision("PRT-LNK-UPPER")
    # Explicit In-Work source is rejected too.
    with pytest.raises(InvalidStateTransitionError, match="still In-Work"):
        demo.create_next_revision("PRT-LNK-UPPER", source_major_rev="B", source_minor_seq=1)
    # Only one of the two source selectors is invalid input.
    with pytest.raises(PlmValidationError):
        demo.create_next_revision("PRT-BRG-608ZZ", source_major_rev="A")


def test_bump_minor_and_major_with_rank(svc: BomService) -> None:
    make_item(svc, "PART", blueprint=sha("a1"), freeze=True)
    a2 = svc.create_next_revision("PART", bump_type=BumpType.MINOR, blueprint_sha256=sha("a2"))
    assert (a2.revision.major_rev, a2.revision.minor_seq, a2.revision.major_rank) == ("A", 2, 1)
    assert a2.revision.lifecycle_state == IN_WORK
    assert a2.revision.parent_revision_id == svc.get_revision("PART", "A", 1).id
    svc.freeze_revision("PART", "A", 2)
    svc.create_next_revision("PART", blueprint_sha256=sha("a3"))
    svc.freeze_revision("PART", "A", 3)

    b1 = svc.create_next_revision(
        "PART", bump_type=BumpType.MAJOR, blueprint_sha256=sha("b1")
    ).revision
    assert (b1.major_rev, b1.minor_seq, b1.major_rank) == ("B", 1, 2)
    svc.freeze_revision("PART", "B", 1)
    # MINOR from the older A.3 source continues the A line without colliding.
    a4 = svc.create_next_revision(
        "PART", source_major_rev="A", source_minor_seq=3, blueprint_sha256=sha("a4")
    ).revision
    assert (a4.major_rev, a4.minor_seq) == ("A", 4)


def test_bump_major_z_to_aa(svc: BomService, session: Session) -> None:
    svc.create_item("ZPART", "Z part")
    session.add(
        ItemRevision(
            item_id="ZPART", major_rev="Z", major_rank=26, minor_seq=2, lifecycle_state=FROZEN
        )
    )
    session.flush()
    aa1 = svc.create_next_revision("ZPART", bump_type=BumpType.MAJOR).revision
    assert (aa1.major_rev, aa1.minor_seq, aa1.major_rank) == ("AA", 1, 27)
    svc.freeze_revision("ZPART", "AA", 1)
    ab1 = svc.create_next_revision("ZPART", bump_type=BumpType.MAJOR).revision
    assert (ab1.major_rev, ab1.major_rank) == ("AB", 28)
    assert svc.get_latest_revision("ZPART") == ab1


def test_latest_revision_rules(demo: BomService) -> None:
    working = demo.get_latest_revision("PRT-LNK-UPPER", RevisionRule.LATEST_WORKING)
    frozen = demo.get_latest_revision("PRT-LNK-UPPER", RevisionRule.LATEST_FROZEN)
    assert working is not None and working.label == "B.1"
    assert frozen is not None and frozen.label == "A.1"
    assert demo.get_latest_revision("ASM-ARM-GRIP", RevisionRule.LATEST_FROZEN) is None


def test_unchanged_blueprint_trap_blocks_freeze(demo: BomService) -> None:
    with pytest.raises(UnchangedBlueprintError):
        demo.freeze_revision("PRT-LNK-UPPER", "B", 1)
    assert demo.get_revision("PRT-LNK-UPPER", "B", 1).lifecycle_state == IN_WORK
    # Supplying a genuinely new drawing unblocks the freeze.
    demo.update_revision("PRT-LNK-UPPER", "B", 1, blueprint_sha256=sha("new drawing"))
    frozen = demo.freeze_revision("PRT-LNK-UPPER", "B", 1)
    assert frozen.lifecycle_state == FROZEN and frozen.change_type == ChangeType.DRAWING_CHANGE


def test_create_revision_rejects_identical_explicit_blueprint(svc: BomService) -> None:
    make_item(svc, "D", blueprint=sha("same"), freeze=True)
    with pytest.raises(UnchangedBlueprintError):
        svc.create_next_revision("D", blueprint_sha256=sha("same"))
    assert len(svc.list_revisions("D")) == 1  # nothing was written


def test_blueprint_none_is_exempt(svc: BomService) -> None:
    make_item(svc, "N", blueprint=None, freeze=True)
    svc.create_next_revision("N")  # inherits None
    assert svc.freeze_revision("N", "A", 2).lifecycle_state == FROZEN
    # Also exempt when only one side has a drawing.
    make_item(svc, "M", blueprint=sha("m"), freeze=True)
    svc.create_next_revision("M", blueprint_sha256=None)
    assert svc.freeze_revision("M", "A", 2).lifecycle_state == FROZEN


def test_metadata_only_requires_reason_and_effective_change(svc: BomService) -> None:
    make_item(svc, "META", blueprint=sha("m1"), freeze=True)
    with pytest.raises(PlmValidationError):
        svc.create_next_revision("META", change_type=ChangeType.METADATA_ONLY)
    with pytest.raises(PlmValidationError):
        svc.create_next_revision(
            "META", change_type=ChangeType.METADATA_ONLY, change_reason="   "
        )
    assert len(svc.list_revisions("META")) == 1

    svc.create_next_revision(
        "META", change_type=ChangeType.METADATA_ONLY, change_reason="fix description typo"
    )
    # Same blueprint is fine (exempt) but nothing actually changed -> rejected at freeze.
    with pytest.raises(NoEffectiveChangeError):
        svc.freeze_revision("META", "A", 2)
    svc.update_revision("META", "A", 2, description="corrected description")
    rev = svc.freeze_revision("META", "A", 2)
    assert rev.lifecycle_state == FROZEN
    assert rev.blueprint_sha256 == svc.get_revision("META", "A", 1).blueprint_sha256

    # Unit cost counts as an attribute as well.
    svc.create_next_revision(
        "META", change_type=ChangeType.METADATA_ONLY, change_reason="cost update"
    )
    svc.update_revision("META", "A", 3, unit_cost_usd=9.9)
    assert svc.freeze_revision("META", "A", 3).unit_cost_usd == 9.9


def test_freeze_override_metadata_only_on_unchanged_trap(demo: BomService) -> None:
    with pytest.raises(PlmValidationError):
        demo.freeze_revision("PRT-LNK-UPPER", "B", 1, change_type=ChangeType.METADATA_ONLY)
    same_as_a = demo.get_revision("PRT-LNK-UPPER", "A", 1).description
    demo.update_revision("PRT-LNK-UPPER", "B", 1, description=same_as_a)
    with pytest.raises(NoEffectiveChangeError):
        demo.freeze_revision(
            "PRT-LNK-UPPER",
            "B",
            1,
            change_type=ChangeType.METADATA_ONLY,
            change_reason="relabel only",
        )
    demo.update_revision("PRT-LNK-UPPER", "B", 1, description="Reworded, same drawing")
    rev = demo.freeze_revision(
        "PRT-LNK-UPPER", "B", 1, change_type=ChangeType.METADATA_ONLY, change_reason="relabel"
    )
    assert rev.change_type == ChangeType.METADATA_ONLY and rev.lifecycle_state == FROZEN


def test_bom_only_requires_reason_and_effective_bom_change(svc: BomService) -> None:
    make_item(svc, "CHILD1", freeze=True)
    make_item(svc, "CHILD2", freeze=True)
    make_item(svc, "ASM", blueprint=sha("asm"))
    svc.add_bom_edge("ASM", "A", 1, "CHILD1", 10, 2)
    svc.freeze_revision("ASM", "A", 1)

    with pytest.raises(PlmValidationError):
        svc.create_next_revision("ASM", change_type=ChangeType.BOM_ONLY)
    svc.create_next_revision("ASM", change_type=ChangeType.BOM_ONLY, change_reason="add child 2")
    assert [e.child_item_id for e in svc.list_edges("ASM", "A", 2)] == ["CHILD1"]  # CoW copy
    with pytest.raises(NoEffectiveChangeError):
        svc.freeze_revision("ASM", "A", 2)

    svc.add_bom_edge("ASM", "A", 2, "CHILD2", 20, 1)
    assert svc.freeze_revision("ASM", "A", 2).lifecycle_state == FROZEN

    # A qty-only change is an effective BOM change.
    svc.create_next_revision("ASM", change_type=ChangeType.BOM_ONLY, change_reason="qty")
    svc.update_bom_edge("ASM", "A", 3, 10, qty=5)
    assert svc.freeze_revision("ASM", "A", 3).lifecycle_state == FROZEN


def test_freeze_requires_in_work(demo: BomService) -> None:
    with pytest.raises(InvalidStateTransitionError):
        demo.freeze_revision("PRT-BRG-608ZZ", "A", 1)
    with pytest.raises(InvalidStateTransitionError):
        demo.update_revision("PRT-BRG-608ZZ", "A", 1, description="nope")


# ----------------------------------------------------------------------------- BOM edges
def test_only_in_work_parent_can_edit_edges(svc: BomService) -> None:
    make_item(svc, "PARENT")
    make_item(svc, "KID", freeze=True)
    svc.add_bom_edge("PARENT", "A", 1, "KID", 10, 1)
    svc.freeze_revision("PARENT", "A", 1)
    with pytest.raises(InvalidStateTransitionError):
        svc.add_bom_edge("PARENT", "A", 1, "KID", 20, 1)
    with pytest.raises(InvalidStateTransitionError):
        svc.update_bom_edge("PARENT", "A", 1, 10, qty=3)
    with pytest.raises(InvalidStateTransitionError):
        svc.remove_bom_edge("PARENT", "A", 1, 10)
    assert len(svc.list_edges("PARENT", "A", 1)) == 1


def test_edge_validation(svc: BomService) -> None:
    make_item(svc, "PARENT")
    make_item(svc, "KID")
    svc.add_bom_edge("PARENT", "A", 1, "KID", 10, 2, unit="M", is_phantom=True)
    edge = svc.list_edges("PARENT", "A", 1)[0]
    assert (edge.qty, edge.unit, edge.is_phantom) == (2, "M", True)
    with pytest.raises(PlmValidationError):
        svc.add_bom_edge("PARENT", "A", 1, "KID", 10, 1)  # duplicate find_no
    with pytest.raises(PlmValidationError):
        svc.add_bom_edge("PARENT", "A", 1, "KID", 20, 0)  # qty must be positive
    with pytest.raises(ItemNotFoundError):
        svc.add_bom_edge("PARENT", "A", 1, "GHOST-ITEM", 30, 1)
    svc.update_bom_edge("PARENT", "A", 1, 10, qty=7)
    assert svc.list_edges("PARENT", "A", 1)[0].qty == 7
    svc.remove_bom_edge("PARENT", "A", 1, 10)
    assert svc.list_edges("PARENT", "A", 1) == []
    with pytest.raises(PlmValidationError):
        svc.remove_bom_edge("PARENT", "A", 1, 10)


def test_bom_cycle_detection_dfs(svc: BomService) -> None:
    for item in ("A", "B", "C", "D"):
        make_item(svc, item)
    with pytest.raises(BomCycleError):
        svc.add_bom_edge("A", "A", 1, "A", 10, 1)  # self reference
    svc.add_bom_edge("A", "A", 1, "B", 10, 1)
    svc.add_bom_edge("B", "A", 1, "C", 10, 1)
    with pytest.raises(BomCycleError) as direct:
        svc.add_bom_edge("B", "A", 1, "A", 20, 1)
    assert direct.value.path == ["B", "A", "B"]
    with pytest.raises(BomCycleError) as indirect:
        svc.add_bom_edge("C", "A", 1, "A", 10, 1)
    assert indirect.value.path == ["C", "A", "B", "C"]
    svc.add_bom_edge("C", "A", 1, "D", 10, 1)
    with pytest.raises(BomCycleError):  # re-pointing an existing edge is checked too
        svc.update_bom_edge("C", "A", 1, 10, child_item_id="A")
    # Diamond (shared child, not a cycle) stays legal.
    svc.add_bom_edge("A", "A", 1, "D", 20, 1)
    svc.add_bom_edge("B", "A", 1, "D", 30, 1)
    assert len(svc.list_edges("A", "A", 1)) == 2
    assert [e.child_item_id for e in svc.list_edges("C", "A", 1)] == ["D"]  # rejects not persisted


# ----------------------------------------------------------------------------- shared parts
def test_where_used_recursive_and_shared_counts(demo: BomService) -> None:
    mcu = demo.get_where_used("PRT-MCU-CTRL")
    assert [p.item_id for p in mcu.direct_parents] == ["ASM-CTRL-BOX"]
    assert mcu.where_used_count == 1
    assert mcu.top_level_products == ["ASM-ARM-101", "ASM-EXO-100"]
    assert set(mcu.ancestor_item_ids) == {"ASM-CTRL-BOX", "ASM-ARM-101", "ASM-EXO-100"}

    bearing = demo.get_where_used("PRT-BRG-608ZZ")
    assert bearing.where_used_count >= 4
    assert {p.item_id for p in bearing.direct_parents} >= {
        "ASM-ARM-BASE", "ASM-ARM-JNT", "ASM-EXO-HIP", "ASM-EXO-KNEE",
    }  # fmt: skip
    assert bearing.top_level_products == ["ASM-ARM-101", "ASM-EXO-100"]

    box = demo.get_where_used("ASM-CTRL-BOX")
    assert {p.item_id for p in box.direct_parents} == {"ASM-ARM-101", "ASM-EXO-100"}
    assert demo.get_where_used("ASM-ARM-101").where_used_count == 0
    with pytest.raises(ItemNotFoundError):
        demo.get_where_used("NOPE")


def test_shared_part_requires_strategy(demo: BomService) -> None:
    with pytest.raises(SharedPartProtectionError) as caught:
        demo.create_next_revision("ASM-CTRL-BOX", blueprint_sha256=sha("box b2"))
    assert caught.value.parents == ["ASM-ARM-101", "ASM-EXO-100"]
    assert demo.get_latest_revision("ASM-CTRL-BOX").label == "B.1"  # type: ignore[union-attr]
    with pytest.raises(SharedPartProtectionError) as bearing:
        demo.create_next_revision("PRT-BRG-608ZZ", blueprint_sha256=sha("brg"))
    assert len(bearing.value.parents) >= 4


def test_notify_bump_copy_on_write_and_affected_parents(demo: BomService) -> None:
    result = demo.create_next_revision(
        "ASM-CTRL-BOX",
        strategy=SharedPartStrategy.NOTIFY_BUMP,
        blueprint_sha256=sha("box b2"),
    )
    assert result.revision.label == "B.2" and result.revision.lifecycle_state == IN_WORK
    assert sorted(p.item_id for p in result.affected_parents) == ["ASM-ARM-101", "ASM-EXO-100"]
    old = [(e.find_no, e.child_item_id, e.qty) for e in demo.list_edges("ASM-CTRL-BOX", "B", 1)]
    new = [(e.find_no, e.child_item_id, e.qty) for e in demo.list_edges("ASM-CTRL-BOX", "B", 2)]
    assert old == new and len(new) == 3
    # The new edges are independent rows: editing B.2 leaves B.1 untouched.
    demo.update_bom_edge("ASM-CTRL-BOX", "B", 2, 30, qty=9)
    assert demo.list_edges("ASM-CTRL-BOX", "B", 1)[2].qty == 4
    assert demo.list_edges("ASM-CTRL-BOX", "B", 2)[2].qty == 9


def test_fork_part_creates_independent_item(demo: BomService, session: Session) -> None:
    with pytest.raises(PlmValidationError):
        demo.create_next_revision("ASM-CTRL-BOX", strategy=SharedPartStrategy.FORK_PART)
    with pytest.raises(PlmValidationError):  # new_item_id may not collide
        demo.create_next_revision(
            "ASM-CTRL-BOX", strategy=SharedPartStrategy.FORK_PART, new_item_id="ASM-ARM-101"
        )
    assert session.get(Item, "ASM-CTRL-BOX-ARM") is None

    result = demo.create_next_revision(
        "ASM-CTRL-BOX",
        strategy=SharedPartStrategy.FORK_PART,
        new_item_id="ASM-CTRL-BOX-ARM",
        blueprint_sha256=sha("forked box"),
    )
    forked = result.revision
    assert forked.item_id == "ASM-CTRL-BOX-ARM" and forked.label == "A.1"
    assert forked.lifecycle_state == IN_WORK and forked.parent_revision_id is None
    assert result.affected_parents == []
    assert [(e.find_no, e.child_item_id) for e in demo.list_edges("ASM-CTRL-BOX-ARM", "A", 1)] == [
        (10, "PRT-MCU-CTRL"), (20, "PRT-CBL-HARN"), (30, "PRT-FST-M3X12"),
    ]  # fmt: skip
    # Original item is untouched: still one revision, still used by both products.
    assert [r.label for r in demo.list_revisions("ASM-CTRL-BOX")] == ["A.1", "B.1"]
    assert demo.get_where_used("ASM-CTRL-BOX").where_used_count == 2
    assert demo.get_item("ASM-CTRL-BOX-ARM").name == demo.get_item("ASM-CTRL-BOX").name


def test_unshared_part_needs_no_strategy(demo: BomService) -> None:
    result = demo.create_next_revision("PRT-MCU-CTRL", blueprint_sha256=sha("mcu b2"))
    assert result.revision.label == "B.2"
    assert [p.item_id for p in result.affected_parents] == ["ASM-CTRL-BOX"]


# ----------------------------------------------------------------------------- BOM export + ACL
def _by_id(tree: BomTreeNode) -> dict[str, BomTreeNode]:
    return {node.item_id: node for node in tree.walk()}


def test_export_latest_working_vs_latest_frozen(demo: BomService) -> None:
    working = _by_id(demo.export_bom_tree("ASM-ARM-101", RevisionRule.LATEST_WORKING))
    assert working["PRT-LNK-UPPER"].revision_label == "B.1"
    assert working["PRT-LNK-UPPER"].lifecycle_state == IN_WORK
    assert working["ASM-ARM-GRIP"].revision_label == "A.1"
    assert not any(node.is_unresolved for node in working.values())

    frozen = demo.export_bom_tree("ASM-ARM-101", RevisionRule.LATEST_FROZEN)
    nodes = _by_id(frozen)
    assert nodes["PRT-LNK-UPPER"].revision_label == "A.1"
    grip = nodes["ASM-ARM-GRIP"]
    assert grip.is_unresolved is True and grip.children == [] and grip.major_rev is None
    assert nodes["ASM-CTRL-BOX"].revision_label == "B.1"  # B.1, not the Released A.1
    assert nodes["PRT-MCU-CTRL"].revision_label == "B.1"
    assert frozen.find_no is None and frozen.qty == 1
    jnt = nodes["ASM-ARM-JNT"]
    assert (jnt.find_no, jnt.qty) == (20, 3)
    assert [c.find_no for c in frozen.children] == [10, 20, 30, 40, 50]


def test_export_is_unresolved_for_frozenless_root(demo: BomService) -> None:
    tree = demo.export_bom_tree("ASM-ARM-GRIP", RevisionRule.LATEST_FROZEN)
    assert tree.is_unresolved is True and tree.children == []


def test_acl_ghost_node_for_public_viewer(demo: BomService) -> None:
    public = demo.export_bom_tree(
        "ASM-EXO-100", RevisionRule.LATEST_FROZEN, AclLevel.PUBLIC
    )
    ghost = _by_id(public)["ASM-SEC-FW"]
    assert ghost.is_ghost is True
    assert ghost.name == "[RESTRICTED SUB-ASSEMBLY]"
    assert ghost.unit_cost_usd is None and ghost.blueprint_sha256 is None
    assert ghost.children == []
    assert (ghost.find_no, ghost.qty) == (50, 1)
    assert sum(1 for n in public.walk() if n.is_ghost) == 1
    # Default clearance is least-privilege.
    assert _by_id(demo.export_bom_tree("ASM-EXO-100", RevisionRule.LATEST_FROZEN))[
        "ASM-SEC-FW"
    ].is_ghost

    full = _by_id(
        demo.export_bom_tree("ASM-EXO-100", RevisionRule.LATEST_FROZEN, AclLevel.RESTRICTED)
    )["ASM-SEC-FW"]
    assert full.is_ghost is False and full.unit_cost_usd == 145.0
    assert full.name == "Restricted Torque-Control Sensor Pack" and full.blueprint_sha256


def test_acl_ghost_hides_restricted_subtree(svc: BomService) -> None:
    make_item(svc, "TOP")
    make_item(svc, "SECRET", acl=AclLevel.RESTRICTED)
    make_item(svc, "LEAK")
    svc.add_bom_edge("SECRET", "A", 1, "LEAK", 10, 1)
    svc.add_bom_edge("TOP", "A", 1, "SECRET", 10, 1)
    public = svc.export_bom_tree("TOP", RevisionRule.LATEST_WORKING, AclLevel.PUBLIC)
    assert {n.item_id for n in public.walk()} == {"TOP", "SECRET"}
    full = svc.export_bom_tree("TOP", RevisionRule.LATEST_WORKING, AclLevel.RESTRICTED)
    assert {n.item_id for n in full.walk()} == {"TOP", "SECRET", "LEAK"}


# ----------------------------------------------------------------------------- PIN
def test_pin_requires_no_in_work_or_unresolved(demo: BomService, session: Session) -> None:
    with pytest.raises(PinPrerequisiteError) as frozen_rule:
        demo.pin_configuration("ASM-ARM-101", RevisionRule.LATEST_FROZEN)
    assert any("ASM-ARM-GRIP" in o and "unresolved" in o for o in frozen_rule.value.offenders)

    with pytest.raises(PinPrerequisiteError) as working_rule:
        demo.pin_configuration("ASM-ARM-101", RevisionRule.LATEST_WORKING)
    joined = " ".join(working_rule.value.offenders)
    assert "PRT-LNK-UPPER" in joined and "ASM-ARM-GRIP" in joined

    # Failed pins leave no trace and do not touch the root state.
    assert session.scalars(select(PinLedger)).all() == []
    assert demo.get_revision("ASM-ARM-101", "B", 1).lifecycle_state == FROZEN


def test_pin_fails_when_a_deep_descendant_is_in_work(demo: BomService) -> None:
    demo.create_next_revision("PRT-MCU-CTRL", blueprint_sha256=sha("mcu b2"))  # B.2 In-Work
    assert demo.pin_configuration("ASM-EXO-100", RevisionRule.LATEST_FROZEN)  # frozen view is ok
    with pytest.raises(PinPrerequisiteError) as caught:
        demo.pin_configuration("ASM-EXO-100", RevisionRule.LATEST_WORKING)
    assert caught.value.offenders == ["PRT-MCU-CTRL B.2 is In-Work"]


def test_pin_snapshot_hash_and_root_only_state_change(demo: BomService) -> None:
    pin = demo.pin_configuration(
        "ASM-EXO-100", RevisionRule.LATEST_FROZEN, actor="alan", reason="EVT"
    )
    assert pin.pin_code == "PIN-ASM-EXO-100-A.1-001"
    assert pin.actor == "alan" and pin.reason == "EVT" and pin.parent_pin_id is None
    assert pin.revision_rule == RevisionRule.LATEST_FROZEN
    assert pin.snapshot_hash == hashlib.sha256(pin.snapshot_json.encode()).hexdigest()
    assert pin.snapshot_json == json.dumps(
        json.loads(pin.snapshot_json), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )  # canonical, sorted, compact
    snapshot = json.loads(pin.snapshot_json)
    assert (snapshot["item_id"], snapshot["major_rev"], snapshot["minor_seq"]) == (
        "ASM-EXO-100", "A", 1,
    )  # fmt: skip
    box = next(c for c in snapshot["children"] if c["item_id"] == "ASM-CTRL-BOX")
    assert (box["major_rev"], box["minor_seq"]) == ("B", 1)

    assert demo.get_revision("ASM-EXO-100", "A", 1).lifecycle_state == PINNED
    others = [
        r for r in demo.session.scalars(select(ItemRevision)).all() if r.item_id != "ASM-EXO-100"
    ]
    baseline = json.loads((DATASET_DIR / "item_revisions.json").read_text("utf-8"))
    expected = {
        (r["item_id"], r["major_rev"], r["minor_seq"]): r["lifecycle_state"] for r in baseline
    }
    for rev in others:
        assert expected[(rev.item_id, rev.major_rev, rev.minor_seq)] == rev.lifecycle_state.value


def test_repin_chains_parent_pin_and_is_deterministic(demo: BomService) -> None:
    first = demo.pin_configuration("ASM-EXO-100")
    second = demo.pin_configuration("ASM-EXO-100")  # root already Pinned: re-pin allowed
    assert second.pin_code == "PIN-ASM-EXO-100-A.1-002"
    assert second.parent_pin_id == first.id
    assert second.snapshot_hash == first.snapshot_hash
    assert demo.get_revision("ASM-EXO-100", "A", 1).lifecycle_state == PINNED


def test_pin_rejects_released_root_and_unknown_item(svc: BomService) -> None:
    make_item(svc, "LEAF", blueprint=sha("leaf"), freeze=True)
    svc.release_single("LEAF", "A", 1)
    with pytest.raises(InvalidStateTransitionError):
        svc.pin_configuration("LEAF")
    with pytest.raises(ItemNotFoundError):
        svc.pin_configuration("NOPE")


# ----------------------------------------------------------------------------- releases
def test_release_single_frozen_only_and_no_cascade(demo: BomService) -> None:
    rev = demo.release_single("ASM-EXO-HIP", "A", 1)
    assert rev.lifecycle_state == RELEASED
    assert demo.get_revision("PRT-BRG-608ZZ", "A", 1).lifecycle_state == FROZEN  # no cascade
    for args in (
        ("ASM-EXO-HIP", "A", 1),  # already Released
        ("PRT-LNK-UPPER", "B", 1),  # In-Work
        ("ASM-ARM-101", "A", 1),  # Tree Released
    ):
        with pytest.raises(InvalidStateTransitionError):
            demo.release_single(*args)
    demo.pin_configuration("ASM-EXO-100")
    with pytest.raises(InvalidStateTransitionError):  # Pinned cannot be single-released
        demo.release_single("ASM-EXO-100", "A", 1)


def test_release_tree_depth_cascade_and_idempotency(demo: BomService) -> None:
    pin = demo.pin_configuration("ASM-EXO-100")

    shallow = demo.release_tree(pin.pin_code, max_depth=0)
    assert [r.item_id for r in shallow.released] == ["ASM-EXO-100"]
    assert demo.get_revision("ASM-EXO-100", "A", 1).lifecycle_state == TREE_RELEASED
    assert demo.get_revision("ASM-EXO-HIP", "A", 1).lifecycle_state == FROZEN

    depth1 = demo.release_tree(pin.pin_code, max_depth=1)
    assert [r.item_id for r in depth1.skipped] == ["ASM-EXO-100"]
    assert {r.item_id for r in depth1.released} == {
        "ASM-EXO-HIP", "ASM-EXO-KNEE", "PRT-STR-CARBON", "ASM-CTRL-BOX", "ASM-SEC-FW",
    }  # fmt: skip
    assert demo.get_revision("ASM-CTRL-BOX", "B", 1).lifecycle_state == TREE_RELEASED
    assert demo.get_revision("PRT-BRG-608ZZ", "A", 1).lifecycle_state == FROZEN  # depth 2

    full = demo.release_tree(pin.pin_code)
    released_ids = {r.item_id for r in full.released}
    assert released_ids == {"PRT-BRG-608ZZ", "PRT-MCU-CTRL", "PRT-CBL-HARN"}
    # PRT-FST-M3X12 was already Released (shared, issued earlier): skipped, state unchanged.
    assert "PRT-FST-M3X12" in {r.item_id for r in full.skipped}
    assert demo.get_revision("PRT-FST-M3X12", "A", 1).lifecycle_state == RELEASED
    # Revisions outside the pinned snapshot are never touched.
    assert demo.get_revision("PRT-MCU-CTRL", "A", 1).lifecycle_state == RELEASED
    assert demo.get_revision("ASM-ARM-101", "B", 1).lifecycle_state == FROZEN

    again = demo.release_tree(pin.pin_code)
    assert again.released == []
    assert len(again.skipped) == 1 + 5 + 3 + 1  # root, depth 1, depth-2 parts, released M3 screw

def test_release_tree_validation_errors(demo: BomService) -> None:
    with pytest.raises(PinNotFoundError):
        demo.release_tree("PIN-NOPE")
    pin = demo.pin_configuration("ASM-EXO-100")
    with pytest.raises(PlmValidationError):
        demo.release_tree(pin.pin_code, max_depth=-1)
    # Root drifting away from Pinned (e.g. forced In-Work) blocks the cascade atomically.
    root = demo.get_revision("ASM-EXO-100", "A", 1)
    root.lifecycle_state = FROZEN
    with pytest.raises(InvalidStateTransitionError):
        demo.release_tree(pin.pin_code)
    assert demo.get_revision("ASM-EXO-HIP", "A", 1).lifecycle_state == FROZEN


def test_release_tree_shared_part_released_once(svc: BomService) -> None:
    make_item(svc, "SHARED", blueprint=sha("s"), freeze=True)
    make_item(svc, "SUB1", blueprint=sha("1"))
    make_item(svc, "SUB2", blueprint=sha("2"))
    make_item(svc, "TOP", blueprint=sha("t"))
    svc.add_bom_edge("SUB1", "A", 1, "SHARED", 10, 1)
    svc.add_bom_edge("SUB2", "A", 1, "SHARED", 10, 1)
    svc.add_bom_edge("TOP", "A", 1, "SUB1", 10, 1)
    svc.add_bom_edge("TOP", "A", 1, "SUB2", 20, 1)
    svc.add_bom_edge("TOP", "A", 1, "SHARED", 30, 1)  # also a direct child: min depth is 1
    for item in ("SUB1", "SUB2", "TOP"):
        svc.freeze_revision(item, "A", 1)
    pin = svc.pin_configuration("TOP")
    result = svc.release_tree(pin.pin_code, max_depth=1)
    assert {r.item_id for r in result.released} == {"TOP", "SUB1", "SUB2", "SHARED"}
    assert len(result.released) == 4  # SHARED appears once only


# ----------------------------------------------------------------------------- PIN diff
def test_diff_pins_precise_report(demo: BomService) -> None:
    pin_a = demo.pin_configuration("ASM-EXO-100")

    assert bump(demo, "PRT-MCU-CTRL", "mcu b2").label == "B.2"  # revision + blueprint change

    demo.create_next_revision(
        "ASM-EXO-KNEE", change_type=ChangeType.BOM_ONLY, change_reason="raise bearing qty"
    )
    demo.update_bom_edge("ASM-EXO-KNEE", "A", 2, 10, qty=4)
    demo.freeze_revision("ASM-EXO-KNEE", "A", 2)

    demo.create_next_revision(
        "ASM-EXO-HIP", change_type=ChangeType.BOM_ONLY, change_reason="add spare servo"
    )
    demo.add_bom_edge("ASM-EXO-HIP", "A", 2, "PRT-SRV-BUS01", 30, 1)
    demo.freeze_revision("ASM-EXO-HIP", "A", 2)

    demo.create_next_revision(
        "ASM-EXO-100", change_type=ChangeType.BOM_ONLY, change_reason="drop carbon struts"
    )
    demo.remove_bom_edge("ASM-EXO-100", "A", 2, 30)
    demo.freeze_revision("ASM-EXO-100", "A", 2)
    pin_b = demo.pin_configuration("ASM-EXO-100")
    assert pin_b.pin_code == "PIN-ASM-EXO-100-A.2-001"

    report = demo.diff_pins(pin_a.pin_code, pin_b.pin_code)
    assert report.identical is False
    assert report.root_item_a == report.root_item_b == "ASM-EXO-100"

    added = report.of_kind("added")
    assert [(i.item_id, i.parent_item_id, i.after_rev) for i in added] == [
        ("PRT-SRV-BUS01", "ASM-EXO-HIP", "A.1")
    ]
    removed = report.of_kind("removed")
    assert [(i.item_id, i.parent_item_id, i.before_rev) for i in removed] == [
        ("PRT-STR-CARBON", "ASM-EXO-100", "A.1")
    ]
    changed = {i.item_id: (i.before_rev, i.after_rev) for i in report.of_kind("revision_changed")}
    assert changed == {
        "ASM-EXO-100": ("A.1", "A.2"),
        "ASM-EXO-HIP": ("A.1", "A.2"),
        "ASM-EXO-KNEE": ("A.1", "A.2"),
        "PRT-MCU-CTRL": ("B.1", "B.2"),
    }
    blueprint = report.of_kind("blueprint_changed")
    assert [i.item_id for i in blueprint] == ["PRT-MCU-CTRL"]  # BOM_ONLY bumps keep the drawing
    assert blueprint[0].before_blueprint_sha256 != blueprint[0].after_blueprint_sha256
    qty = report.of_kind("qty_changed")
    assert [(i.parent_item_id, i.item_id, i.before_qty, i.after_qty) for i in qty] == [
        ("ASM-EXO-KNEE", "PRT-BRG-608ZZ", 2, 4)
    ]
    assert len(report.items) == 1 + 1 + 4 + 1 + 1


def test_diff_identical_pins(demo: BomService) -> None:
    first = demo.pin_configuration("ASM-EXO-100")
    second = demo.pin_configuration("ASM-EXO-100")
    report = demo.diff_pins(first.pin_code, second.pin_code)
    assert report.identical is True and report.items == []
    with pytest.raises(PinNotFoundError):
        demo.diff_pins(first.pin_code, "PIN-NOPE")


# ----------------------------------------------------------------------------- misc
def test_exception_hierarchy() -> None:
    for exc in (
        BomCycleError,
        InvalidStateTransitionError,
        NoEffectiveChangeError,
        PinPrerequisiteError,
        SharedPartProtectionError,
        UnchangedBlueprintError,
    ):
        assert issubclass(exc, PlmDomainError)


def test_ecn_records_imported(demo: BomService, session: Session) -> None:
    ecn = session.scalars(select(EcnRecord).where(EcnRecord.ecn_id == "ECN-2026-001")).one()
    assert ecn.target_item_id == "PRT-MCU-CTRL"
    assert ecn.affected_top_assemblies == ["ASM-ARM-101", "ASM-EXO-100"]
    assert ecn.from_rev == "A.1" and ecn.to_rev == "B.1"
    chain = demo.get_where_used(ecn.target_item_id).top_level_products
    assert chain == ecn.affected_top_assemblies

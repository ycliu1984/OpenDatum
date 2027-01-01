#!/usr/bin/env python3
"""Idempotent generator for the offline interactive HTML demo report.

Reads ``examples/blueprints/asm_exo_100_a1_trap.pdf`` and ``examples/datasets/`` (loaded into an
in-memory SQLite database so no workspace DB file is modified) and writes a 100% offline,
double-click-ready single-file interactive HTML report to:

    examples/reports/asm_exo_100_trap_report.html
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from opendatum.bom import models as _bom_models  # noqa: F401
from opendatum.bom.enums import BumpType, ChangeType, RevisionRule, SharedPartStrategy
from opendatum.bom.schemas import PinDiffReport
from opendatum.bom.service import BomService
from opendatum.cache import models as _cache_models  # noqa: F401
from opendatum.cli import run_mock_demo_blueprint_verification
from opendatum.db import Base, create_db_engine
from opendatum.graphrag.impact import EcnImpactAnalyzer
from opendatum.reporting.html_report import render_blueprint_html

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PDF = REPO_ROOT / "examples" / "blueprints" / "asm_exo_100_a1_trap.pdf"
DEFAULT_OUTPUT = REPO_ROOT / "examples" / "reports" / "asm_exo_100_trap_report.html"


def _build_demo_pin_diff() -> PinDiffReport:
    """Create a deterministic in-memory PIN diff on ASM-EXO-100 for the BOM/ECN Diff tab."""
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with factory() as session:
            svc = BomService(session)
            svc.import_demo_dataset()
            session.commit()

            # Baseline 1:1 PIN for ASM-EXO-100 A.1 (all descendants are Frozen/Released).
            pin_a = svc.pin_configuration(
                "ASM-EXO-100",
                revision_rule=RevisionRule.LATEST_FROZEN,
                actor="demo-generator",
                reason="Baseline configuration before ECN-2026-003",
            )
            # Candidate bump: cut PRT-BRG-608ZZ A.2 (notify_bump) & ASM-EXO-100 A.2 (BOM_ONLY qty).
            svc.create_next_revision(
                "PRT-BRG-608ZZ",
                bump_type=BumpType.MINOR,
                change_type=ChangeType.METADATA_ONLY,
                change_reason="ECN-2026-003 dual-source bearing qualification",
                unit_cost_usd=1.70,
                strategy=SharedPartStrategy.NOTIFY_BUMP,
            )
            svc.freeze_revision("PRT-BRG-608ZZ", "A", 2)

            svc.create_next_revision(
                "ASM-EXO-HIP",
                bump_type=BumpType.MINOR,
                change_type=ChangeType.BOM_ONLY,
                change_reason="Update bearing qty per red-pen reconciliation",
            )
            svc.update_bom_edge("ASM-EXO-HIP", "A", 2, find_no=10, qty=4.0)
            svc.freeze_revision("ASM-EXO-HIP", "A", 2)

            pin_b = svc.pin_configuration(
                "ASM-EXO-100",
                revision_rule=RevisionRule.LATEST_FROZEN,
                actor="demo-generator",
                reason="Candidate configuration after ECN-2026-003",
            )
            return svc.diff_pins(pin_a.pin_code, pin_b.pin_code)
    finally:
        engine.dispose()


def _write_if_changed(path: Path, text: str) -> bool:
    normalized = text.replace("\r\n", "\n").encode("utf-8")
    if path.exists():
        old_digest = hashlib.sha256(path.read_bytes()).digest()
        if old_digest == hashlib.sha256(normalized).digest():
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(normalized)
    return True


def generate_demo_report(
    pdf_path: Path = DEFAULT_PDF,
    output_path: Path = DEFAULT_OUTPUT,
    *,
    dpi: int = 150,
) -> bool:
    """Idempotently generate the offline interactive demo HTML report.

    Returns ``True`` if the file was written or updated, ``False`` if already byte-identical.
    """
    if not pdf_path.is_file():
        raise FileNotFoundError(f"Demo blueprint PDF not found: {pdf_path}")

    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with factory() as session:
            bom_service = BomService(session)
            bom_service.import_demo_dataset()
            session.commit()

            bundle = run_mock_demo_blueprint_verification(pdf_path, bom_service, dpi=dpi)
            ecn_impact = EcnImpactAnalyzer(session).analyze(
                "PRT-BRG-608ZZ",
                role="public",
                revision_rule=RevisionRule.LATEST_WORKING,
                unit_cost_delta_usd=-0.15,
            )
    finally:
        engine.dispose()

    pin_diff = _build_demo_pin_diff()
    html_content = render_blueprint_html(
        bundle,
        pdf_source=pdf_path,
        pin_diff=pin_diff,
        ecn_impact=ecn_impact,
        title="OpenDatum Demo Report - ASM-EXO-100 Trap Blueprint & ECN-2026-003",
        dpi=dpi,
    )
    return _write_if_changed(output_path, html_content)


def main() -> None:
    written = generate_demo_report()
    tag = "WROTE" if written else "OK   "
    print(f"[{tag}] {DEFAULT_OUTPUT}")


if __name__ == "__main__":
    main()

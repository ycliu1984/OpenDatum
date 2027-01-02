# Changelog

All notable changes to OpenDatum are documented in this file.

## [0.2.0] - 2026-01-02

### Added
- **3D STEP-to-EBOM Linker & ECN Viewer (`packages/core/cad/`, `skills/step-3d-linker/`)**:
  - Deterministic pure-Python ASCII STEP AP203/AP214 parser (`parse_step_text`, `parse_step_file`) extracting `PRODUCT` and `NEXT_ASSEMBLY_USAGE_OCCURRENCE` entities into `AssemblyTree`.
  - CAD-to-EBOM linker (`link_assembly_to_ebom`) with exact-first and `-REV`/`_REV`-normalized matching, `orphan_3d_nodes` and `missing_3d_bom_parts` reporting, and `ecn_impacted`/`acl_restricted` flag propagation.
  - `CADConverter` protocol with lazy `OpenCascadeConverter` (`cascadio`/`OCP`), zero-dependency `FallbackStepConverter` emitting valid binary glTF 2.0 (`.glb`) files, and adapter integration architecture documentation in `docs/cad_converter_interfaces.md` (OpenCascade, Siemens NX, SolidWorks).
  - Self-contained single-file HTML 3D ECN Impact Viewer (`render_3d_ecn_viewer_html`) embedding base64 `.glb` and `LinkReport` JSON with Three.js pulsing red ECN highlights, ACL translucent wireframe ghosting, click-to-focus sidebar, and automatic offline HTML5 Canvas isometric fallback.
- **EBOM-to-MBOM Flattening, Non-Destructive Sync & Routing (`packages/core/mbom/`, `skills/ebom-to-mbom/`)**:
  - Recursive single and nested phantom assembly flattening (`flatten_ebom_to_mbom`) with quantity multiplication, `flattened_from` traceability, `mfg_part_map`, multi-view support, and DFS cycle detection.
  - Non-destructive `sync_ebom_to_mbom` preserving `origin="manufacturing"` fixtures, tooling, and consumables (`locked_by_mfg=True`) and retained `operation_code`/`notes`/custom `mfg_part_number` while reporting `orphaned_operation_links`.
  - Deterministic offline routing & operation-BOM drafter (`draft_routing_and_op_bom` for `OP10`–`OP40`) preserving pre-assigned `operation_code` values.
  - Multi-process dispatch selector (`recommend_process_plans` and `switch_to_backup_plan`) with normalized tag scoring, `required_tags`/`is_active` hard filtering, deterministic priority ranking, and validated manual backup switching.
  - 100% offline single-file MBOM Sync & Backup Routing HTML report (`render_mbom_sync_report_html`) with inline CSS and interactive vanilla JS backup plan switching.
- **GitHub Pages v0.2.0 Demo Suite (`scripts/build_v02_pages.py`)**:
  - Deterministic builder generating `index.html` (preserving the v0.1 `ASM-EXO-100` Trap Blueprint & ECN-2026-003 report), `3d-ecn-viewer.html`, and `mbom-routing-report.html` linked by a compact top navigation bar.

## [0.1.0]

### Added
- PLM BOM state machine, 1:1 PIN ledger, Where-Used graph, dual-layer scanned blueprint verification, SHA-256 content-addressed inference cache, read-only GraphRAG ECN impact engine, 30-question offline benchmark suite, and v0.1 single-file HTML demo report.

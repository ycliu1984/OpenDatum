---
name: ebom-to-mbom
description: Transform an engineering BOM (EBOM) into a manufacturing BOM (MBOM) by flattening phantom assemblies with quantity multiplication, preserving shop-floor fixtures, tooling, and consumables across non-destructive EBOM revision re-syncs, drafting deterministic routing and operation BOMs (OP10-OP40), and generating a 100% offline HTML sync and routing report via OpenDatum's deterministic MBOM engine. Use when the user asks to flatten phantom BOMs, convert EBOM to MBOM, re-sync an ECN BOM change without losing manufacturing fixtures, draft shop-floor routings, or export an MBOM sync report.
license: Apache-2.0
version: "0.1.0"
model-tier: reasoning
requires-approval: false
triggers:
  - transform EBOM to MBOM and flatten phantom assemblies
  - sync updated EBOM revision into existing MBOM non-destructively
  - draft manufacturing routing operations and operation BOM
  - render offline EBOM-to-MBOM sync and routing HTML report
---

# EBOM-to-MBOM Transformer & Sync

Run deterministic phantom flattening, non-destructive EBOM-to-MBOM re-sync, rule-based routing drafting, and offline HTML report generation by delegating to `opendatum.mbom` via the thin wrapper script `scripts/run_mbom_sync.py`. Because this skill operates on input JSON payloads without mutating PLM database state, `requires-approval` is `false`.

## Core Workflow

### Step 1: Execute the Deterministic MBOM Sync Wrapper

Invoke `scripts/run_mbom_sync.py` with a demo or exported EBOM-to-MBOM JSON payload and optional JSON/HTML output paths:

```bash
python skills/ebom-to-mbom/scripts/run_mbom_sync.py \
  --demo-json examples/openexo/asm_exo_100_mbom_demo.json \
  --out-json PATH_TO_MBOM_SYNC.json \
  --out-html PATH_TO_MBOM_REPORT.html
```

Supported arguments:
- `--demo-json` (required): Path to JSON payload defining `root_part_number`, `view_name`, `mfg_part_map`, `ebom_v1`, optional `ebom_v2`, and `manufacturing_items`.
- `--out-json` (optional): Output path to persist the resulting `MBOMView` and `SyncDiffReport` as structured JSON.
- `--out-html` (optional): Output path for the 100% offline self-contained HTML report with summary metrics, MBOM item badges, Routing & Op-BOM table, and Sync Diff panel.

### Step 2: Report Deterministic Findings

Summarize the structured JSON stdout from `run_mbom_sync.py` verbatim:
1. **Phantom Flattening**: List every dissolved phantom in `v1_flattened_phantoms` and `sync_diff.flattened_phantoms` along with multiplied quantities.
2. **Non-Destructive Sync Diff**: Report `added_from_ebom`, `updated_from_ebom`, `removed_ebom_items`, `preserved_mfg_items`, and any `orphaned_operation_links`.
3. **Routing & Operation BOM**: Summarize drafted operations (`OP10` through `OP40`), consumed parts, assigned fixtures/tooling, and estimated minutes.
4. **Generated Artifacts**: Return exact `--out-json` and `--out-html` paths when requested.

## Safety & Accuracy Red Lines

- **Deterministic Calculations Only**: Never multiply phantom quantities or compute sync diffs manually in prose; always report exact output from `scripts/run_mbom_sync.py` (`opendatum.mbom`).
- **Strict Manufacturing Preservation**: Never drop or overwrite `origin == "manufacturing"` items (fixtures, tooling, consumables), their `locked_by_mfg` flags, or pre-assigned `operation_code` values during re-sync or routing refresh.
- **Orphan Link Visibility**: Always surface every entry in `orphaned_operation_links` so manufacturing engineers can update affected shop-floor work instructions.

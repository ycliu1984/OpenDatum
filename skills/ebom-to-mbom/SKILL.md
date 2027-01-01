---
name: ebom-to-mbom
description: Transform an engineering BOM (EBOM) into a manufacturing BOM (MBOM) by flattening phantom assemblies with quantity multiplication, preserving shop-floor fixtures, tooling, and consumables across non-destructive EBOM revision re-syncs, drafting deterministic routing and operation BOMs (OP10-OP40), recommending or overriding multi-process dispatch plans with backup switching, and generating a 100% offline HTML sync and routing report via OpenDatum's deterministic MBOM engine. Use when the user asks to flatten phantom BOMs, convert EBOM to MBOM, re-sync an ECN BOM change without losing manufacturing fixtures, recommend or switch backup manufacturing process plans, or export an MBOM sync report.
license: Apache-2.0
version: "0.1.0"
model-tier: reasoning
requires-approval: false
triggers:
  - transform EBOM to MBOM and flatten phantom assemblies
  - sync updated EBOM revision into existing MBOM non-destructively
  - draft manufacturing routing operations and operation BOM
  - recommend primary process plan or switch to backup routing plan
  - render offline EBOM-to-MBOM sync and routing HTML report
---

# EBOM-to-MBOM Transformer, Sync & Process Selector

Run deterministic phantom flattening, non-destructive EBOM-to-MBOM re-sync, rule-based routing drafting, multi-process dispatch plan selection/backup override, and 100% offline HTML report generation by delegating to `opendatum.mbom` via `scripts/run_mbom_sync.py`. Because this skill operates on input JSON payloads without mutating PLM database state, `requires-approval` is `false`.

## Core Workflow

### Step 1: Execute the Deterministic MBOM Sync & Process Selector Wrapper

Invoke `scripts/run_mbom_sync.py` with a demo or exported EBOM-to-MBOM JSON payload and optional dispatch override and output paths:

```bash
python skills/ebom-to-mbom/scripts/run_mbom_sync.py \
  --demo-json examples/openexo/asm_exo_100_mbom_demo.json \
  --out-json PATH_TO_MBOM_SYNC.json \
  --out-html PATH_TO_MBOM_REPORT.html
```

To override requested/required tags or switch to an eligible backup process plan:

```bash
python skills/ebom-to-mbom/scripts/run_mbom_sync.py \
  --demo-json examples/openexo/asm_exo_100_mbom_demo.json \
  --requested-tags "plant-tw,autoclave" \
  --required-tags "plant-tw,iso-13485" \
  --backup-plan-id PLAN-EXO-BACKUP \
  --operator "eng.operator" \
  --override-reason "Autoclave scheduled maintenance" \
  --out-json PATH_TO_MBOM_SYNC.json \
  --out-html PATH_TO_MBOM_REPORT.html
```

Supported arguments:
- `--demo-json` (required): Path to JSON payload defining `root_part_number`, `view_name`, `mfg_part_map`, `ebom_v1`, optional `ebom_v2`, `manufacturing_items`, and optional `dispatch_request` / `process_plans`.
- `--out-json` (optional): Output path to persist `mbom_view`, `sync_diff`, and `routing_decision` as structured JSON.
- `--out-html` (optional): Output path for the 100% offline single-file HTML report (with interactive client-side backup plan switching when `process_plans` is present).
- `--requested-tags` (optional): Comma-separated config tags overriding `dispatch_request.requested_tags`.
- `--required-tags` (optional): Comma-separated mandatory config tags overriding `dispatch_request.required_tags`.
- `--backup-plan-id` (optional): Eligible backup plan ID applied via `switch_to_backup_plan`.
- `--operator` (optional): Operator identifier logged on manual backup override.
- `--override-reason` (optional): Override reason logged on manual backup override.

### Step 2: Report Deterministic Findings

Summarize the structured JSON stdout from `run_mbom_sync.py` verbatim:
1. **Phantom Flattening**: List dissolved phantoms in `v1_flattened_phantoms` and `sync_diff.flattened_phantoms` along with multiplied quantities.
2. **Non-Destructive Sync Diff**: Report `added_from_ebom`, `updated_from_ebom`, `removed_ebom_items`, `preserved_mfg_items`, and `orphaned_operation_links`.
3. **Process Plan Decision**: When `routing_decision` is present, report `recommended_plan_id`, `selected_plan_id`, `is_manual_override`, `override_by`, `override_reason`, and ranked candidates.
4. **Generated Artifacts**: Return exact `--out-json` and `--out-html` paths when requested.

## Safety & Accuracy Red Lines

- **Deterministic Calculations Only**: Never compute phantom quantities, sync diffs, or process-plan scores by hand; always delegate to `scripts/run_mbom_sync.py` (`opendatum.mbom`).
- **Strict Manufacturing Preservation**: Never drop or overwrite `origin == "manufacturing"` items, `locked_by_mfg` flags, or pre-assigned `operation_code` values.
- **Eligible Backup Plans Only**: Never force an inactive or missing-required-tag process plan; rely on `switch_to_backup_plan` validation.

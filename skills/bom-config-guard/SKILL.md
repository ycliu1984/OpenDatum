---
name: bom-config-guard
description: Audit and safely execute PLM BOM lifecycle transitions including Where-Used checks, 1:1 PIN structural diffs, revision freezing, revision bumping with shared-part protection, 1:1 PIN snapshotting, and PIN-driven tree releases through OpenDatum's deterministic CLI. Use when the user asks to freeze a revision, bump or fork a shared part, compare two PIN snapshots, create a 1:1 PIN, or release a BOM tree.
license: Apache-2.0
version: "0.1.0"
model-tier: reasoning
requires-approval: true
triggers:
  - freeze or revise BOM item revision
  - check shared part Where-Used before bumping
  - create 1:1 PIN configuration snapshot
  - compare two PIN snapshots with pin-diff
  - release BOM tree from a PIN
---

# BOM Configuration Guard

Enforce OpenDatum's deterministic PLM state machine (`In-Work -> Frozen -> 1:1 PIN Pinned -> Tree Released`) exclusively via `opendatum bom ... --json`. Always preview state transitions in dry-run mode and require explicit human approval before passing `--confirm`.

## Read-Only Inspection Commands

Run read-only diagnostics first without modifying the database:

```bash
opendatum bom where-used --item-id ITEM_ID --json
opendatum bom pin-diff --pin-a PIN_A --pin-b PIN_B --out-html PATH_TO_DIFF.html --json
```

Use `--db SQLALCHEMY_URL` whenever targeting a non-default database.

## Safe Two-Phase Mutation Workflow

All mutating commands (`freeze`, `revise`, `pin`, `release-tree`) default to safe dry-run mode (`applied: false`, full transaction rollback after deterministic validation) unless `--confirm` is explicitly passed.

### Phase 1: Deterministic Dry-Run Validation (No DB Writes)

Run the target command without `--confirm` (or with `--dry-run`) to validate every PLM invariant:

```bash
opendatum bom freeze --item-id ITEM_ID --rev A.1 --change-type DRAWING_CHANGE --reason "REASON" --json
opendatum bom revise --item-id ITEM_ID --bump-type MINOR --change-type DRAWING_CHANGE --blueprint-sha256 SHA256 --reason "REASON" --json
opendatum bom pin --item-id ROOT_ITEM_ID --rule LATEST_FROZEN --actor ACTOR --reason "REASON" --json
opendatum bom release-tree --pin-code PIN_CODE --max-depth DEPTH --json
```

Inspect the JSON response:
- If `ok: false`, report `error_type` and `error` verbatim and stop. Do not attempt workarounds.
  - `UnchangedBlueprintError`: Drawing SHA-256 equals the source revision; require a new drawing or explicit `METADATA_ONLY` / `BOM_ONLY` change type with reason.
  - `SharedPartProtectionError`: `where_used_count > 1`; run `opendatum bom where-used --item-id ITEM_ID --json` and ask the human to choose `--strategy notify_bump` or `--strategy fork_part --new-item-id NEW_ID`.
  - `PinPrerequisiteError`: One or more descendants are `In-Work` or unresolved; list every offender returned by the CLI.
- If `ok: true` and `dry_run: true`, summarize the exact validated transition, affected parents, or release scope.

### Phase 2: Explicit Human Approval and Commit

Because `requires-approval: true`, wait for explicit human confirmation before committing. Only after approval, re-run the exact validated command with `--confirm`:

```bash
opendatum bom freeze --item-id ITEM_ID --rev A.1 --change-type DRAWING_CHANGE --reason "REASON" --confirm --json
```

Report the final committed JSON output (`applied: true`) cleanly to the user.

## Anti-Hallucination & Safety Red Lines

- **Never Auto-Commit**: Never pass `--confirm` without explicit user approval for that exact transition and parameter set.
- **No Bypassing PLM Invariants**: Never fabricate a `blueprint_sha256` hash to evade `UnchangedBlueprintError`, never skip shared-part strategy selection (`notify_bump` vs `fork_part`), and never override `PinPrerequisiteError`.
- **Single-Source Truth**: Quote revision labels, `where_used_count`, PIN codes, `snapshot_hash`, and diff items verbatim from CLI JSON output.
- **Respect ACL Ghost Boundaries**: Never fabricate or infer names, costs, or sub-structures behind `[RESTRICTED SUB-ASSEMBLY]`.
- **Zero Inline Business Logic**: Never run custom SQL or ad-hoc Python to mutate PLM tables directly.

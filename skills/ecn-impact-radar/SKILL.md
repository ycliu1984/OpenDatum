---
name: ecn-impact-radar
description: Run read-only multi-level Where-Used ECN blast-radius analysis, multiplicative quantity and BOM cost rollup, single-source and long-lead-time supplier risk detection, and offline interactive HTML impact report generation via OpenDatum's deterministic CLI. Use when the user asks to assess ECN impact, trace affected top-level products, evaluate supplier single-source or lead-time risks, or check cost impact across assemblies under role-based ACL rules.
license: Apache-2.0
version: "0.1.0"
model-tier: reasoning
requires-approval: false
triggers:
  - analyze ECN multi-level impact
  - trace Where-Used blast radius and top-level products
  - evaluate single-source and long-lead-time supplier risks
  - compute ECN cost rollup and generate impact HTML report
---

# ECN Impact Radar

Perform strictly read-only multi-level engineering change notice (ECN) impact analysis through the deterministic `opendatum` CLI. Because this skill never mutates PLM state, `requires-approval` is `false`.

## Core Workflow

### Step 1: Run Deterministic Multi-Level Impact Analysis

Invoke the read-only ECN impact command with the caller's role and optional HTML output:

```bash
opendatum ecn impact --item-id ITEM_ID --role VIEWER_ROLE --json
```

Optional flags:
- `--out-html PATH_TO_IMPACT.html` to generate a 100% offline interactive BOM/ECN Diff Mode HTML report.
- `--rule LATEST_WORKING|LATEST_FROZEN` to control floating revision resolution.
- `--cost-delta FLOAT` to propagate a proposed per-unit USD cost delta upward across multiplied quantities.
- `--long-lead-days INT` to adjust the long-lead-time threshold (default 28 days).
- `--db SQLALCHEMY_URL` to query a specific SQLite or PostgreSQL database.

If additional direct parent detail is needed, run:

```bash
opendatum bom where-used --item-id ITEM_ID --json
```

### Step 2: Synthesize Deterministic Findings

Present the structured JSON fields under `report` clearly:
1. **Blast Radius**: `where_used_count`, all `impacted_parents` by depth, `top_level_products`, multiplied `cumulative_qty` per top product, and `total_target_qty_across_top_products`.
2. **Cost Rollup & Completeness**:
   - Check `cost_complete` first.
   - When `cost_complete` is `true`, report exact `total_impacted_bom_cost_usd`, `total_target_extended_cost_usd`, and `total_cost_delta_usd` (if requested).
   - When `cost_complete` is `false`, explicitly mark BOM cost as **INCOMPLETE / LOCKED**, list every reason in `cost_incomplete_reasons`, and list every masked item ID in `restricted_nodes_masked`.
3. **Supply-Chain Risk Radar**: Highlight every entry in `supplier_risks` with `SINGLE_SOURCE`, `LONG_LEAD_TIME`, `HIGH_RISK_TIER`, `lead_time_days`, `region`, and `severity`.
4. **Historical / Open ECN Context**: Summarize `related_ecns` touching the impacted graph.
5. **Report Artifact**: If `--out-html` was supplied, provide the generated offline HTML report path.

## Anti-Hallucination & Safety Red Lines

- **Zero Cost Guessing**: When `cost_complete` is `false` or any cost field is `null`, strictly report it as locked/incomplete. **NEVER** estimate, interpolate, approximate, or infer missing costs for masked or unresolved assemblies.
- **Strict ACL Ghost Masking**: Always preserve `[RESTRICTED SUB-ASSEMBLY]` verbatim. Never speculate about hidden sub-components, secret names, supplier identities, or unit costs of restricted items.
- **Fail-Closed Roles**: Always pass the caller's actual `--role` (default `public`); never escalate `--role` to `restricted` or `admin` unless the user is explicitly authorized and requests it.
- **Strictly Read-Only**: Never invoke mutating `opendatum bom` write commands from this skill. Hand off approved change execution to `bom-config-guard`.
- **Deterministic Numbers Only**: Never recompute quantities or costs by hand in prose; report exact numbers from `opendatum ecn impact --json`.

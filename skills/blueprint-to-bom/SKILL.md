---
name: blueprint-to-bom
description: Verify scanned or native engineering drawing PDFs into ACL-sanitized draft Title Block and BOM tables using OpenDatum's dual-layer deterministic guard, adversarial review lenses, circuit breaker, and offline interactive HTML proofreading report. Use when the user asks to parse an engineering blueprint PDF, extract a BOM table from a drawing, check red-pen or covered PDF annotations, audit drawing changes before PLM import, or generate a blueprint proofreading report.
license: Apache-2.0
version: "0.1.0"
model-tier: primary
requires-approval: true
triggers:
  - parse engineering blueprint PDF
  - extract BOM table from drawing
  - verify blueprint annotations and callouts
  - generate blueprint proofreading HTML report
---

# Blueprint to BOM Verification

Orchestrate OpenDatum's read-only blueprint verification pipeline through the deterministic `opendatum` CLI. Never write business logic in scripts or directly mutate PLM BOM tables during blueprint extraction.

## Preconditions

1. Confirm the target PDF path exists locally.
2. Confirm whether the user wants live verification or an offline deterministic run (`--mock-demo`).
3. Choose an output path for the single-file offline HTML proofreading report when visual review is requested.

## Core Workflow

### Step 1: Run Read-Only Blueprint Verification

Execute the unified CLI with structured JSON output:

```bash
opendatum blueprint verify --pdf PATH_TO_BLUEPRINT.pdf --out-html PATH_TO_REPORT.html --json
```

For offline or air-gapped demonstration runs without external VLM credentials:

```bash
opendatum blueprint verify --pdf PATH_TO_BLUEPRINT.pdf --mock-demo --out-html PATH_TO_REPORT.html --json
```

Optional deterministic flags:
- `--db SQLALCHEMY_URL` to audit against a specific PLM database (strictly read-only).
- `--page INDEX` and `--dpi DPI` for multi-page or high-resolution drawings.
- `--scale-tier single_part|assembly|high_risk` to explicitly control active adversarial lenses.

### Step 2: Interpret the Structured Verdict

Inspect the returned JSON fields under `bundle`:
- `light` and `verdict`:
  - `green` / `PASS`: Draft passed deterministic guard and adversarial review. Present the draft and request explicit human approval before any downstream PLM write.
  - `yellow` / `CONTESTED`: Warnings, degraded isolation, or failed lens detected. Escalate to human review with the generated HTML report.
  - `red` / `REJECT`: Blocking violations (e.g., red-pen annotation conflict, invalid qty/unit, unchanged `blueprint_sha256` trap). Stop automated progression.
- `circuit_breaker_tripped` and `escalate_to_human`:
  - If `circuit_breaker_tripped` is `true`, automatic retries are exhausted after 2 consecutive `REJECT` verdicts. Escalate immediately to human engineering review.
- `final_report.issues`: Report every `BLOCKER` and `WARNING` deterministic guard rule (`RULE_OVERFLOW_STITCH`, `RULE_SEQUENCE_QTY_UNIT`, `RULE_ANNOTATION_CONFLICT`, `RULE_PLM_READONLY_AUDIT`).
- `final_verdict.lead_judgment`: Summarize accepted vs rejected findings with their 1-line Lead Judgment rationales.

### Step 3: Human Approval Gate

Because `requires-approval: true`, never trigger downstream BOM creation or revision updates automatically. Present:
1. Traffic-light verdict, circuit breaker status, and path to the offline HTML report.
2. ACL-sanitized `final_report.masked_title_block` and `final_report.masked_rows`.
3. Every accepted blocker/warning finding and recommended remediation.
4. Wait for explicit human approval before handing off to `bom-config-guard`.

## Anti-Hallucination & Safety Red Lines

- **Zero Direct DB Writes**: Never execute SQL or Python ORM mutations on PLM tables from this skill.
- **Strict ACL Ghost Compliance**: Never reveal, guess, or speculate about sub-components, descriptions, materials, or costs beneath `[RESTRICTED SUB-ASSEMBLY]`.
- **No Unverified Values**: Report only fields emitted by `opendatum blueprint verify --json`. Never invent part numbers, balloon `find_no` values, quantities, or units.
- **Respect the Circuit Breaker**: Never override a `REJECT` verdict, ignore a failed review lens, or retry beyond the deterministic circuit breaker limit.
- **Annotation Conflicts Are Hard Blockers**: When `RULE_ANNOTATION_CONFLICT` flags a covered or red-pen region, require human reconciliation and a clean controlled drawing revision.

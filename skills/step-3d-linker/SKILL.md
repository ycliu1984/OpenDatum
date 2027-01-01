---
name: step-3d-linker
description: Parse ASCII STEP AP203/AP214 CAD assemblies, link 3D occurrences to EBOM part numbers with exact and normalized matching, detect orphan 3D nodes and missing 3D BOM parts, propagate ECN impact and ACL restriction flags, and generate a self-contained single-file 3D ECN Impact Viewer HTML report via OpenDatum's deterministic CAD pipeline. Use when the user asks to link a STEP CAD assembly to a BOM, audit 3D-to-EBOM discrepancies, highlight ECN-impacted 3D parts, or export an interactive 3D ECN viewer.
license: Apache-2.0
version: "0.1.0"
model-tier: reasoning
requires-approval: false
triggers:
  - link STEP CAD assembly to EBOM part numbers
  - detect orphan 3D nodes and missing 3D BOM parts
  - render 3D ECN impact viewer HTML from STEP file
  - audit CAD-to-BOM alignment with ACL ghosting
---

# STEP 3D Linker

Run deterministic STEP-to-EBOM linking and optional single-file 3D ECN Impact Viewer generation by delegating to `opendatum.cad` through the thin wrapper script `scripts/run_step_linker.py`. Because this skill is strictly read-only with respect to PLM state, `requires-approval` is `false`.

## Core Workflow

### Step 1: Execute the Deterministic STEP Linker Wrapper

Run the skill wrapper with the target ASCII `.step` file, EBOM part numbers, and optional ECN/ACL flag lists and HTML output path:

```bash
python skills/step-3d-linker/scripts/run_step_linker.py \
  --step PATH_TO_ASSEMBLY.step \
  --bom-parts "ASM-EXO-100,ASM-EXO-HIP,ASM-EXO-KNEE,PRT-STR-CARBON" \
  --impacted "PRT-STR-CARBON" \
  --restricted "ASM-CTRL-BOX" \
  --out-html PATH_TO_VIEWER.html
```

Supported arguments:
- `--step` (required): Path to an ASCII STEP AP203/AP214 file.
- `--bom-parts` (required): Comma-separated EBOM part numbers (or path to a newline-delimited `.txt` / `.json` list / `.csv` BOM edges file).
- `--impacted` (optional): Comma-separated ECN-impacted part numbers to highlight with pulsing red emissive shading.
- `--restricted` (optional): Comma-separated ACL-restricted part numbers to render as translucent wireframe ghosts.
- `--out-html` (optional): Output path for the self-contained single-file 3D ECN Impact Viewer HTML report (with embedded base64 `.glb` and automatic offline HTML5 Canvas isometric fallback).

### Step 2: Report Deterministic Findings

Summarize the structured JSON stdout from `run_step_linker.py` verbatim:
1. **Link Summary**: `total_cad_nodes`, `exact_matches`, `normalized_matches`, `orphan_3d_nodes`, and `missing_3d_bom_parts`.
2. **Discrepancies**: List every CAD node ID in `orphan_3d_nodes` and every EBOM part number in `missing_3d_bom_parts`.
3. **ECN & ACL Propagation**: Report `ecn_impacted_nodes` and `acl_restricted_nodes` counts.
4. **Viewer Artifact**: If `--out-html` was provided, return `html_path` to the user.

## Safety & Accuracy Red Lines

- **Deterministic Pipeline Only**: Never parse STEP files or match part numbers by hand in prose; always delegate to `scripts/run_step_linker.py` (`opendatum.cad`).
- **Strict ACL Ghosting**: Preserve `[RESTRICTED SUB-ASSEMBLY]` placeholders for `acl_restricted` parts; never speculate about restricted geometry, sub-components, or metadata.
- **No External CAD SDK Coupling**: Rely on `get_default_converter()` so environments without OpenCascade (`cascadio`/`OCP`) cleanly fall back to `FallbackStepConverter`.

# OpenDatum — Agent Development Constitution

OpenDatum is an AI-native engineering intelligence platform (PLM/BOM, multimodal blueprint parsing, GraphRAG, and deterministic verification).
Follow the **70/30 Rule**: 70% modern AI systems engineering (deterministic caching, multi-agent orchestration, verification, benchmarks), 30% industrial PLM domain rigor.

## 1. Repository Boundaries
- `packages/core/blueprint/`: Deterministic PDF/image preprocessing (PyMuPDF/OpenCV), VLM extraction adapters, and blueprint verification pipelines.
- `packages/core/bom/`: PLM configuration state machine, revision ledger, Where-Used graph, and ECN impact analysis.
- `packages/core/cache/`: Content-addressed (SHA-256) inference cache keyed by `(content_hash, prompt_version, model_id, params_hash)`.
- `skills/`: Thin, tool-agnostic `SKILL.md` packages (no heavy business logic inside skills; call `packages/core` CLI/APIs).
- `apps/`: Web UI, interactive single-file HTML report generators, and API entrypoints.
- `examples/` & `tests/`: Public sanitized robotics datasets and golden evaluation suites.

## 2. Hard Architectural Invariants
- **Database Dual-Engine**: Use SQLAlchemy 2.0 + Alembic. Default to zero-config local SQLite; keep schema strictly PostgreSQL-compatible. **Never bind to Supabase SDK or vendor-specific auth/storage.**
- **PLM State Machine**: Enforce `In-Work -> Frozen -> 1:1 PIN Pinned -> Tree Released`. Block revision bumps if attached blueprint SHA-256 fingerprint is unchanged. Protect shared parts (`where_used_count > 1`). Render restricted nodes as ACL ghost placeholders to prevent LLM hallucination.
- **Deterministic First, LLM Second**: Validate schemas, required fields, BOM DAG acyclicity, sequence continuity, and file hashes in deterministic Python *before* invoking any LLM.
- **Content-Addressed Caching**: Every LLM/VLM call must pass through `packages/core/cache` so identical inputs replay deterministically at zero token cost.
- **Structural Fixes Over Prompt Patching**: When an agent repeatedly fails a check, add a deterministic validator, schema constraint, or test fixture—do not bloat prompts with long warnings.

## 3. Blueprint Verification & Model Routing Contract
- **Verdict Schema**: All adversarial reviews must output structured JSON/Markdown containing `intent`, `verdict` (`PASS | CONTESTED | REJECT`), severity-ranked `findings` (with node/coordinate reference, lens, violated rule, actionable fix), and `lead_judgment` (per-finding `accept | reject` + 1-line rationale).
  - `PASS` -> Green (proceed) | `CONTESTED` -> Yellow (human review) | `REJECT` -> Red (block & retry).
- **Lenses by Scope**: Small blueprint -> `Extraction Skeptic`; Multi-sheet/Assembly -> `+ PLM Config Guard`; Cross-system ECN -> `+ Hallucination Guard`. Each lens output must be checked as non-empty; never silently skip a failed lens.
- **Circuit Breaker**: Stop automatic retries after **2 consecutive `REJECT` verdicts** and escalate to human review. Pass only accepted findings into retry via `extra_prompt` (**max 1,000 characters**).
- **3-Tier Model Routing**:
  1. Mechanical normalization / formatting -> Fast/lightweight tier.
  2. Blueprint extraction / BOM synthesis -> Primary multimodal/coding tier.
  3. Adversarial review & Lead Judgment -> High-reasoning tier.
- **Cross-Provider Policy**: Prefer cross-provider review when >= 2 providers are configured. In single-key BYOK or air-gapped local setups, degrade gracefully to a fresh isolated context with an adversarial system prompt.

## 4. Skill Authoring Rules (Enforced by `scripts/validate_skills.py`)
- **3-Layer Progressive Disclosure**:
  1. YAML Frontmatter (`name`, `description`, plus whitelisted OpenDatum fields): Put *all* trigger conditions ("when to use") in `description` (<= 1,024 chars, forbid `<` and `>`).
  2. `SKILL.md` Body: Strictly **<= 500 lines**. Imperative tone, core workflow only.
  3. Subdirectories: `references/` (max 1 level deep, no duplication with `SKILL.md`), `scripts/` (deterministic helpers), `assets/` (templates).
- **No Noise Files**: Never place `README.md`, `CHANGELOG.md`, or human onboarding guides inside `skills/<skill-name>/`.
- **Idempotent Onboarding (`INSTALL.md`)**: Any agent-facing install step must define an explicit `Skip if:` condition, verify partial installs, use tool-agnostic natural language, and pin raw URLs to release tags.

## 5. Supply-Chain, Environment & Hygiene
- **Clean-Room & Dependency Compliance**: Clean-room development only. **Strictly exclude Chinese-origin open-source libraries, models, and packages** (e.g., PaddleOCR, DeepSeek, Qwen, ModelScope, etc.). Use standard Apache-2.0/MIT/BSD libraries (PyMuPDF, OpenCV, ONNX Runtime, SQLAlchemy, Pydantic, Google OR-Tools).
- **Cross-Platform & Encoding**: Maintain Windows 11 / WSL2 / Docker compatibility. PowerShell 7 scripts (`.ps1`) must use **UTF-8 with BOM**; Python, Markdown, JSON, and YAML files must use **UTF-8 without BOM** and LF line endings.
- **Tests Before Claims**: Never mark a task complete without running `pytest` and `scripts/validate_skills.py` and reporting exact results.

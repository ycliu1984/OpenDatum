#!/usr/bin/env python3
"""Static validation gate for OpenDatum SKILL.md packages.

Enforces the Skill Authoring Rules defined in AGENTS.md:
- UTF-8 without BOM and valid YAML frontmatter
- Strict frontmatter key whitelist (including OpenDatum custom fields)
- Kebab-case name matching parent directory
- Description length <= 1024 and no '<' or '>' prompt-boundary characters
- Body <= 500 lines and non-empty
- No human-facing noise files (README.md, CHANGELOG.md, etc.) inside skill dirs
- Single-level references/ directory and no broken local resource links
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    print(
        "ERROR: PyYAML is required. Install dev dependencies via: pip install -e \".[dev]\"",
        file=sys.stderr,
    )
    sys.exit(2)

MAX_NAME_LEN = 64
MAX_DESC_LEN = 1024
MAX_COMPAT_LEN = 500
MAX_BODY_LINES = 500

KEBAB_CASE_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)\)")

ALLOWED_FRONTMATTER_KEYS = frozenset(
    {
        # Standard cross-agent fields
        "name",
        "description",
        "license",
        "compatibility",
        "allowed-tools",
        "metadata",
        # OpenDatum custom fields (kept strictly in sync with AGENTS.md)
        "version",
        "tier",
        "requires-approval",
        "model-tier",
        "triggers",
    }
)

ALLOWED_MODEL_TIERS = frozenset({"mechanical", "primary", "reasoning"})

FORBIDDEN_NOISE_FILES = frozenset(
    {
        "readme.md",
        "changelog.md",
        "installation_guide.md",
        "quick_reference.md",
        "install.md",
        "contributing.md",
    }
)

LOCAL_RESOURCE_PREFIXES = ("references/", "scripts/", "assets/")


@dataclass
class SkillValidationResult:
    skill: str
    path: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


def _validate_frontmatter(
    meta: dict[str, Any],
    skill_dir: Path,
    errors: list[str],
) -> None:
    unknown_keys = sorted(set(meta.keys()) - ALLOWED_FRONTMATTER_KEYS)
    if unknown_keys:
        errors.append(f"Unsupported frontmatter key(s): {', '.join(unknown_keys)}")

    # name
    name = meta.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("Missing or invalid required frontmatter field: 'name' (must be string).")
    else:
        if len(name) > MAX_NAME_LEN:
            errors.append(f"'name' exceeds {MAX_NAME_LEN} chars (got {len(name)}).")
        if not KEBAB_CASE_RE.match(name):
            errors.append(f"'name' must be kebab-case (got '{name}').")
        if name != skill_dir.name:
            errors.append(
                f"'name' ('{name}') must match skill directory name ('{skill_dir.name}')."
            )

    # description
    desc = meta.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append(
            "Missing or invalid required frontmatter field: 'description' "
            "(must be non-empty string)."
        )
    else:
        if len(desc) > MAX_DESC_LEN:
            errors.append(f"'description' exceeds {MAX_DESC_LEN} chars (got {len(desc)}).")
        if "<" in desc or ">" in desc:
            errors.append("'description' must not contain '<' or '>' characters.")

    # compatibility (optional)
    if "compatibility" in meta:
        compat = meta["compatibility"]
        if not isinstance(compat, str):
            errors.append("'compatibility' must be a string.")
        elif len(compat) > MAX_COMPAT_LEN:
            errors.append(f"'compatibility' exceeds {MAX_COMPAT_LEN} chars (got {len(compat)}).")

    # model-tier (optional OpenDatum field)
    if "model-tier" in meta:
        model_tier = meta["model-tier"]
        if not isinstance(model_tier, str) or model_tier not in ALLOWED_MODEL_TIERS:
            allowed = ", ".join(sorted(ALLOWED_MODEL_TIERS))
            errors.append(f"'model-tier' must be one of [{allowed}] (got {model_tier!r}).")

    # requires-approval (optional OpenDatum field)
    if "requires-approval" in meta and not isinstance(meta["requires-approval"], bool):
        errors.append("'requires-approval' must be a boolean.")

    # triggers (optional OpenDatum field)
    if "triggers" in meta:
        triggers = meta["triggers"]
        if not isinstance(triggers, list) or not all(
            isinstance(item, str) and item.strip() for item in triggers
        ):
            errors.append("'triggers' must be a list of non-empty strings.")


def _validate_links_and_structure(
    skill_dir: Path,
    body: str,
    errors: list[str],
    warnings: list[str],
) -> None:
    resolved_root = skill_dir.resolve()

    # Check forbidden noise files anywhere inside skill directory
    for item in skill_dir.rglob("*"):
        if "__pycache__" in item.parts:
            continue
        if item.is_file() and item.name.lower() in FORBIDDEN_NOISE_FILES:
            rel = item.relative_to(skill_dir).as_posix()
            errors.append(f"Forbidden human-facing noise file found inside skill: '{rel}'.")

    # Check references/ is strictly 1 level deep
    refs_dir = skill_dir / "references"
    if refs_dir.is_dir():
        for child in refs_dir.iterdir():
            if child.is_dir():
                errors.append(
                    f"Nested directory not allowed in references/: 'references/{child.name}/'."
                )
            elif child.is_file() and child.suffix.lower() == ".md":
                raw_ref = child.read_bytes()
                if raw_ref.startswith(b"\xef\xbb\xbf"):
                    errors.append(f"Reference file uses UTF-8 BOM: 'references/{child.name}'.")
                ref_lines = raw_ref.decode("utf-8", errors="replace").splitlines()
                if len(ref_lines) > 100 and not any(
                    line.lstrip().startswith("## ") for line in ref_lines[:40]
                ):
                    warnings.append(
                        f"'references/{child.name}' has {len(ref_lines)} lines (>100); "
                        "consider adding a table of contents or section headers near the top."
                    )

    # Check Markdown links pointing to local skill resources
    for raw_target in MD_LINK_RE.findall(body):
        if raw_target.startswith(("http://", "https://", "mailto:")):
            continue
        clean_target = raw_target.removeprefix("./")
        if not clean_target.startswith(LOCAL_RESOURCE_PREFIXES):
            continue
        target_path = (skill_dir / clean_target).resolve()
        try:
            target_path.relative_to(resolved_root)
        except ValueError:
            errors.append(f"Link escapes skill directory boundary: '{raw_target}'.")
            continue
        if not target_path.exists():
            errors.append(f"Broken local resource link in SKILL.md: '{raw_target}'.")


def validate_skill_dir(skill_dir: Path) -> SkillValidationResult:
    result = SkillValidationResult(skill=skill_dir.name, path=skill_dir.as_posix())
    skill_md = skill_dir / "SKILL.md"

    if not skill_md.is_file():
        result.errors.append("Missing required file: SKILL.md")
        return result

    raw_bytes = skill_md.read_bytes()
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        result.errors.append("SKILL.md must be UTF-8 without BOM.")

    if b"\r\n" in raw_bytes:
        result.warnings.append("SKILL.md uses CRLF line endings; prefer LF.")

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        result.errors.append(f"SKILL.md is not valid UTF-8: {exc}")
        return result

    match = FRONTMATTER_RE.match(text)
    if not match:
        result.errors.append("SKILL.md must start with valid '---' YAML frontmatter block.")
        return result

    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        result.errors.append(f"Invalid YAML frontmatter: {exc}")
        return result

    if not isinstance(meta, dict):
        result.errors.append("YAML frontmatter must deserialize to a mapping/dict.")
        return result

    _validate_frontmatter(meta, skill_dir, result.errors)

    body = text[match.end() :]
    if not body.strip():
        result.errors.append("SKILL.md body must not be empty.")
    else:
        body_lines = body.splitlines()
        if len(body_lines) > MAX_BODY_LINES:
            result.errors.append(
                f"SKILL.md body has {len(body_lines)} lines (max {MAX_BODY_LINES})."
            )

    _validate_links_and_structure(skill_dir, body, result.errors, result.warnings)
    return result


def discover_skill_dirs(targets: list[str], repo_root: Path) -> list[Path]:
    if targets:
        return [Path(t).resolve() for t in targets]
    skills_root = repo_root / "skills"
    if not skills_root.is_dir():
        return []
    return sorted(
        p for p in skills_root.iterdir() if p.is_dir() and not p.name.startswith((".", "__"))
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate OpenDatum SKILL.md packages.")
    parser.add_argument(
        "targets",
        nargs="*",
        help="Optional specific skill directories to validate (defaults to skills/*).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit validation report as JSON.",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    skill_dirs = discover_skill_dirs(args.targets, repo_root)

    if not skill_dirs:
        msg = "No skill directories found to validate."
        if args.as_json:
            print(json.dumps({"ok": True, "message": msg, "results": []}, indent=2))
        else:
            print(f"[INFO] {msg}")
        return 0

    results = [validate_skill_dir(d) for d in skill_dirs]
    all_ok = all(r.ok for r in results)

    if args.as_json:
        payload = {
            "ok": all_ok,
            "checked": len(results),
            "passed": sum(1 for r in results if r.ok),
            "failed": sum(1 for r in results if not r.ok),
            "results": [asdict(r) for r in results],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for r in results:
            status = "PASS" if r.ok else "FAIL"
            print(f"[{status}] {r.skill}")
            for err in r.errors:
                print(f"  ERROR: {err}")
            for warn in r.warnings:
                print(f"  WARN : {warn}")
        passed = sum(1 for r in results if r.ok)
        print(f"\nSummary: {passed}/{len(results)} skills passed.")

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
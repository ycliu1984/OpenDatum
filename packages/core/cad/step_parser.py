"""Deterministic pure-Python ASCII STEP (ISO 10303-21 AP203/AP214) assembly parser."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from .schema import AssemblyTree, CADNode

_ENTITY_HEADER_RE = re.compile(r"^\s*#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*$", re.DOTALL)
_REF_RE = re.compile(r"^#(\d+)$")


@dataclass(frozen=True, slots=True)
class _StepEntity:
    entity_id: int
    entity_type: str
    args: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ProductRecord:
    entity_id: int
    part_number: str
    name: str


@dataclass(frozen=True, slots=True)
class _NauoRecord:
    entity_id: int
    name: str
    parent_ref: int
    child_ref: int


def _strip_comments(text: str) -> str:
    """Remove STEP /* ... */ block comments while preserving single-quoted strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_string = False
            i += 1
        else:
            if ch == "'":
                in_string = True
                out.append(ch)
                i += 1
            elif ch == "/" and i + 1 < n and text[i + 1] == "*":
                end = text.find("*/", i + 2)
                if end == -1:
                    break
                out.append(" ")
                i = end + 2
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def _extract_data_section(text: str) -> str:
    """Return the DATA; ... ENDSEC; payload if present, else the full text."""
    upper = text.upper()
    data_idx = upper.find("DATA;")
    if data_idx == -1:
        return text
    start = data_idx + len("DATA;")
    end_idx = upper.find("ENDSEC;", start)
    if end_idx == -1:
        return text[start:]
    return text[start:end_idx]


def _split_statements(data_text: str) -> list[str]:
    """Split STEP DATA section into semicolon-terminated statements outside strings."""
    statements: list[str] = []
    buf: list[str] = []
    in_string = False
    i = 0
    n = len(data_text)

    while i < n:
        ch = data_text[i]
        if in_string:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and data_text[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_string = False
            i += 1
        else:
            if ch == "'":
                in_string = True
                buf.append(ch)
            elif ch == ";":
                stmt = "".join(buf).strip()
                if stmt:
                    statements.append(stmt)
                buf.clear()
            else:
                buf.append(ch)
            i += 1
    return statements


def _split_top_level_args(arg_str: str) -> tuple[str, ...]:
    """Split comma-separated STEP entity arguments respecting strings and parentheses."""
    args: list[str] = []
    buf: list[str] = []
    depth = 0
    in_string = False
    i = 0
    n = len(arg_str)

    while i < n:
        ch = arg_str[i]
        if in_string:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and arg_str[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_string = False
            i += 1
        else:
            if ch == "'":
                in_string = True
                buf.append(ch)
            elif ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif ch == "," and depth == 0:
                args.append("".join(buf).strip())
                buf.clear()
            else:
                buf.append(ch)
            i += 1

    trailing = "".join(buf).strip()
    if trailing or args:
        args.append(trailing)
    return tuple(args)


def _unquote_step_string(token: str) -> str:
    """Decode a STEP string literal (handling '' escapes) or return '' for $/*."""
    tok = token.strip()
    if tok in ("", "$", "*"):
        return ""
    if len(tok) >= 2 and tok[0] == "'" and tok[-1] == "'":
        return tok[1:-1].replace("''", "'")
    return tok


def _parse_ref(token: str) -> int | None:
    """Parse a STEP entity reference token like '#42' into 42."""
    match = _REF_RE.match(token.strip())
    return int(match.group(1)) if match else None


def _parse_entities(text: str) -> dict[int, _StepEntity]:
    """Parse all `#id = TYPE(...);` entities from STEP ASCII content."""
    clean = _strip_comments(text)
    data_payload = _extract_data_section(clean)
    entities: dict[int, _StepEntity] = {}

    for stmt in _split_statements(data_payload):
        match = _ENTITY_HEADER_RE.match(stmt)
        if not match:
            continue
        entity_id = int(match.group(1))
        entity_type = match.group(2).upper()
        args = _split_top_level_args(match.group(3))
        entities[entity_id] = _StepEntity(
            entity_id=entity_id,
            entity_type=entity_type,
            args=args,
        )
    return entities


def _resolve_product_id(
    ref_id: int,
    products: dict[int, _ProductRecord],
    pd_to_pdf: dict[int, int],
    pdf_to_product: dict[int, int],
) -> int | None:
    """Resolve a PRODUCT_DEFINITION, PRODUCT_DEFINITION_FORMATION, or PRODUCT ID to a PRODUCT ID."""
    if ref_id in products:
        return ref_id
    if ref_id in pdf_to_product:
        prod_id = pdf_to_product[ref_id]
        return prod_id if prod_id in products else None
    if ref_id in pd_to_pdf:
        pdf_id = pd_to_pdf[ref_id]
        if pdf_id in products:
            return pdf_id
        prod_id = pdf_to_product.get(pdf_id)
        if prod_id is not None and prod_id in products:
            return prod_id
    return None


def parse_step_text(text: str) -> AssemblyTree:
    """Parse ASCII STEP AP203/AP214 content into a deterministic AssemblyTree.

    Extracts PRODUCT and NEXT_ASSEMBLY_USAGE_OCCURRENCE entities by STEP ID,
    resolving intermediate PRODUCT_DEFINITION and PRODUCT_DEFINITION_FORMATION
    links when present (and also supporting direct PRODUCT references).
    """
    entities = _parse_entities(text)

    products: dict[int, _ProductRecord] = {}
    pd_to_pdf: dict[int, int] = {}
    pdf_to_product: dict[int, int] = {}
    nauos: list[_NauoRecord] = []

    for entity_id in sorted(entities):
        ent = entities[entity_id]
        etype = ent.entity_type

        if etype == "PRODUCT" and len(ent.args) >= 2:
            raw_id = _unquote_step_string(ent.args[0])
            raw_name = _unquote_step_string(ent.args[1])
            part_number = raw_id or raw_name or f"PRODUCT_{entity_id}"
            name = raw_name or raw_id or part_number
            products[entity_id] = _ProductRecord(
                entity_id=entity_id,
                part_number=part_number,
                name=name,
            )
        elif etype in (
            "PRODUCT_DEFINITION_FORMATION",
            "PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE",
        ) and len(ent.args) >= 3:
            prod_ref = _parse_ref(ent.args[2])
            if prod_ref is not None:
                pdf_to_product[entity_id] = prod_ref
        elif etype == "PRODUCT_DEFINITION" and len(ent.args) >= 3:
            pdf_ref = _parse_ref(ent.args[2])
            if pdf_ref is not None:
                pd_to_pdf[entity_id] = pdf_ref
        elif etype == "NEXT_ASSEMBLY_USAGE_OCCURRENCE" and len(ent.args) >= 5:
            nauo_name = _unquote_step_string(ent.args[1])
            relating_ref = _parse_ref(ent.args[3])
            related_ref = _parse_ref(ent.args[4])
            if relating_ref is not None and related_ref is not None:
                nauos.append(
                    _NauoRecord(
                        entity_id=entity_id,
                        name=nauo_name,
                        parent_ref=relating_ref,
                        child_ref=related_ref,
                    )
                )

    if not products:
        return AssemblyTree(root_id=None, nodes=[])

    # Build adjacency from parent PRODUCT entity ID -> ordered list of (NAUO, child PRODUCT entity ID)
    children_by_product: dict[int, list[tuple[_NauoRecord, int]]] = {}
    parent_product_ids: set[int] = set()
    child_product_ids: set[int] = set()

    for nauo in sorted(nauos, key=lambda item: item.entity_id):
        parent_prod_id = _resolve_product_id(
            nauo.parent_ref, products, pd_to_pdf, pdf_to_product
        )
        child_prod_id = _resolve_product_id(
            nauo.child_ref, products, pd_to_pdf, pdf_to_product
        )
        if parent_prod_id is None or child_prod_id is None:
            continue
        children_by_product.setdefault(parent_prod_id, []).append((nauo, child_prod_id))
        parent_product_ids.add(parent_prod_id)
        child_product_ids.add(child_prod_id)

    # Determine root product(s): prefer products that are parents and never children.
    assembly_roots = sorted(parent_product_ids - child_product_ids)
    standalone_products = sorted(
        pid for pid in products if pid not in parent_product_ids and pid not in child_product_ids
    )

    if assembly_roots:
        root_product_ids = assembly_roots + standalone_products
    elif standalone_products:
        root_product_ids = standalone_products
    else:
        # Fallback if a cyclic assembly has no strict root: pick lowest PRODUCT ID.
        root_product_ids = [min(products)]

    primary_root_id = f"#{root_product_ids[0]}"
    nodes: list[CADNode] = []
    used_node_ids: set[str] = set()

    def _allocate_node_id(base_id: str, parent_node_id: str | None) -> str:
        if base_id not in used_node_ids:
            used_node_ids.add(base_id)
            return base_id
        candidate = f"{parent_node_id}/{base_id}" if parent_node_id else base_id
        suffix = 2
        while candidate in used_node_ids:
            candidate = f"{parent_node_id}/{base_id}#{suffix}" if parent_node_id else f"{base_id}#{suffix}"
            suffix += 1
        used_node_ids.add(candidate)
        return candidate

    def _walk(
        product_id: int,
        node_id: str,
        node_name: str,
        parent_node_id: str | None,
        ancestry: frozenset[int],
    ) -> None:
        product = products[product_id]
        nodes.append(
            CADNode(
                node_id=node_id,
                name=node_name,
                part_number=product.part_number,
                parent_id=parent_node_id,
            )
        )
        next_ancestry = ancestry | {product_id}
        for nauo, child_prod_id in children_by_product.get(product_id, ()):
            if child_prod_id in next_ancestry:
                # Cycle protection for malformed STEP files.
                continue
            child_product = products[child_prod_id]
            child_node_id = _allocate_node_id(f"#{nauo.entity_id}", node_id)
            child_name = nauo.name or child_product.name
            _walk(
                product_id=child_prod_id,
                node_id=child_node_id,
                node_name=child_name,
                parent_node_id=node_id,
                ancestry=next_ancestry,
            )

    for root_pid in root_product_ids:
        root_prod = products[root_pid]
        root_node_id = _allocate_node_id(f"#{root_pid}", None)
        _walk(
            product_id=root_pid,
            node_id=root_node_id,
            node_name=root_prod.name,
            parent_node_id=None,
            ancestry=frozenset(),
        )

    return AssemblyTree(root_id=primary_root_id, nodes=nodes)


def parse_step_file(path: str | Path) -> AssemblyTree:
    """Read an ASCII STEP file from disk and parse it into an AssemblyTree."""
    step_path = Path(path)
    content = step_path.read_text(encoding="utf-8", errors="replace")
    return parse_step_text(content)

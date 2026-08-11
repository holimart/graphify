"""Conservative deterministic extraction for Lean 4 source files."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from graphify.extractors.base import _make_id


_LEAN_IDENT = r"(?:[^\W\d][\w']*|«[^«»\r\n]+»)"
_LEAN_MODULE = rf"{_LEAN_IDENT}(?:\.{_LEAN_IDENT})*"
_LEAN_IMPORT_BODY = re.compile(rf"{_LEAN_MODULE}(?:[ \t]+{_LEAN_MODULE})*")


def _strip_lean_comments(source: str) -> tuple[list[str], bool]:
    """Remove nested comments while preserving line numbers and string contents."""
    stripped_lines: list[str] = []
    block_depth = 0
    in_string = False
    escaped = False

    for line in source.splitlines():
        output: list[str] = []
        i = 0
        while i < len(line):
            if block_depth:
                if line.startswith("/-", i):
                    block_depth += 1
                    output.extend("  ")
                    i += 2
                elif line.startswith("-/", i):
                    block_depth -= 1
                    output.extend("  ")
                    i += 2
                else:
                    output.append(" ")
                    i += 1
                continue

            if in_string:
                output.append(line[i])
                if escaped:
                    escaped = False
                elif line[i] == "\\":
                    escaped = True
                elif line[i] == '"':
                    in_string = False
                i += 1
                continue

            if line.startswith("--", i):
                output.extend(" " * (len(line) - i))
                break
            if line.startswith("/-", i):
                block_depth = 1
                output.extend("  ")
                i += 2
                continue
            if line[i] == '"':
                in_string = True
                escaped = False
                output.append(line[i])
                i += 1
                continue
            if line[i] == "«":
                end = line.find("»", i + 1)
                if end == -1:
                    output.extend(line[i:])
                    break
                output.extend(line[i:end + 1])
                i = end + 1
                continue
            output.append(line[i])
            i += 1
        stripped_lines.append("".join(output))

    return stripped_lines, block_depth == 0


def extract_lean(path: Path) -> dict:
    """Extract a Lean file node and complete single-line import edges."""
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"nodes": [], "edges": [], "error": str(exc)}

    str_path = str(path)
    file_nid = _make_id(str_path)
    nodes = [{
        "id": file_nid,
        "label": path.name,
        "file_type": "code",
        "source_file": str_path,
        "source_location": "L1",
    }]
    edges: list[dict] = []
    seen_ids = {file_nid}
    lines, comments_closed = _strip_lean_comments(source)
    if not comments_closed:
        return {"nodes": nodes, "edges": edges}

    for line_number, line in enumerate(lines, start=1):
        match = re.fullmatch(r"[ \t]*(?:public[ \t]+)?import[ \t]+(.+?)[ \t]*", line)
        if match is None:
            continue
        body = match.group(1)
        if _LEAN_IMPORT_BODY.fullmatch(body) is None:
            continue

        for module_name in re.findall(_LEAN_MODULE, body):
            if module_name.startswith("«") and module_name.endswith("»"):
                module_name = module_name[1:-1]
            module_nid = "lean_module_" + hashlib.sha256(
                module_name.encode("utf-8")
            ).hexdigest()[:20]
            if module_nid not in seen_ids:
                seen_ids.add(module_nid)
                nodes.append({
                    "id": module_nid,
                    "label": module_name,
                    "file_type": "code",
                    "source_file": str_path,
                    "source_location": f"L{line_number}",
                })
            edges.append({
                "source": file_nid,
                "target": module_nid,
                "relation": "imports",
                "confidence": "EXTRACTED",
                "confidence_score": 1.0,
                "source_file": str_path,
                "source_location": f"L{line_number}",
                "weight": 1.0,
            })

    return {"nodes": nodes, "edges": edges}

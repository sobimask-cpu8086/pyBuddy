"""Detect drift between hand-maintained tool docs and the toolset code.

The generated catalog (docs/tool-catalog.generated.md) can never drift, but
the hand-written docs can:

- docs/tool-reference.md keeps an explicit "Core tools" bullet list and a
  stated core tool count.
- docs/mcp-tools-reference-zh.md keeps a per-tool table whose second column
  names the owning toolset (``core``, a concrete toolset name, or the
  generic ``toolset-required`` for any non-core toolset).

``find_toolset_doc_drift`` compares both against ``DEFAULT_TOOL_NAMES`` and
``TOOLSET_MEMBERS`` from ``tool_safety`` and returns human-readable findings.
An empty list means the docs match the code. Run as a module:

    python -m McuBuddy.tool_doc_drift [docs_root]

Exit code is 1 when drift is found, so it works in CI as well.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from .tool_safety import DEFAULT_TOOL_NAMES, TOOLSET_MEMBERS

_TOOLSET_NAMES = frozenset(TOOLSET_MEMBERS) - {"default"}
_ZH_ROW_RE = re.compile(r"^\|\s*`([a-z][a-z0-9_]*)`\s*\|\s*`([a-z_-]+)`")
_BULLET_RE = re.compile(r"^-\s*`([a-z][a-z0-9_]*)`")
_CORE_COUNT_RE = re.compile(r"(\d+)-tool `default` toolset")


def _toolset_by_name() -> dict[str, str]:
    """Owning toolset for every non-core tool.

    ``default`` is not a real toolset (core membership is expressed by
    ``DEFAULT_TOOL_NAMES``); some core tools also appear in domain toolsets
    (e.g. the svd trio in ``probe``), so domain membership is recorded first
    and core status wins over it in the row checks.
    """
    by_name: dict[str, str] = {}
    for toolset, tool_names in TOOLSET_MEMBERS.items():
        if toolset == "default":
            continue
        for tool_name in tool_names:
            if tool_name in DEFAULT_TOOL_NAMES:
                continue
            if previous := by_name.get(tool_name):
                raise RuntimeError(
                    f"Tool '{tool_name}' belongs to multiple toolsets: "
                    f"{previous}, {toolset}."
                )
            by_name[tool_name] = toolset
    return by_name


def _check_core_list(text: str) -> list[str]:
    findings: list[str] = []
    match = _CORE_COUNT_RE.search(text)
    if match and int(match.group(1)) != len(DEFAULT_TOOL_NAMES):
        findings.append(
            f"tool-reference.md: stated core tool count {match.group(1)} "
            f"!= actual {len(DEFAULT_TOOL_NAMES)}"
        )

    lines = text.splitlines()
    try:
        start = next(
            index for index, line in enumerate(lines) if line.startswith("Core tools:")
        )
    except StopIteration:
        return [*findings, "tool-reference.md: 'Core tools:' section not found"]
    documented: set[str] = set()
    for line in lines[start + 1:]:
        if bullet := _BULLET_RE.match(line):
            documented.add(bullet.group(1))
        elif not line.strip() and not documented:
            continue
        else:
            break
    actual = set(DEFAULT_TOOL_NAMES)
    missing = sorted(actual - documented)
    extra = sorted(documented - actual)
    if missing:
        findings.append(f"tool-reference.md core list: missing {missing}")
    if extra:
        findings.append(f"tool-reference.md core list: not core {extra}")
    return findings


def _check_zh_reference(text: str, toolset_by_name: dict[str, str]) -> list[str]:
    findings: list[str] = []
    seen: dict[str, int] = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        row = _ZH_ROW_RE.match(line)
        if not row:
            continue
        tool_name, cell = row.group(1), row.group(2)
        seen[tool_name] = seen.get(tool_name, 0) + 1
        actual_toolset = toolset_by_name.get(tool_name)
        if actual_toolset is None and tool_name not in DEFAULT_TOOL_NAMES:
            findings.append(
                f"mcp-tools-reference-zh.md:{line_number}: unknown tool '{tool_name}'"
            )
            continue
        is_core = tool_name in DEFAULT_TOOL_NAMES
        if cell == "core" and not is_core:
            findings.append(
                f"mcp-tools-reference-zh.md:{line_number}: '{tool_name}' marked core "
                f"but belongs to '{actual_toolset}'"
            )
        elif cell == "toolset-required" and is_core:
            findings.append(
                f"mcp-tools-reference-zh.md:{line_number}: '{tool_name}' marked "
                "toolset-required but is core"
            )
        elif cell in _TOOLSET_NAMES and cell != actual_toolset:
            findings.append(
                f"mcp-tools-reference-zh.md:{line_number}: '{tool_name}' marked "
                f"'{cell}' but belongs to '{actual_toolset}'"
            )
        elif cell not in _TOOLSET_NAMES and cell not in {"core", "toolset-required"}:
            findings.append(
                f"mcp-tools-reference-zh.md:{line_number}: unknown toolset label '{cell}'"
            )

    missing = sorted((set(toolset_by_name) | set(DEFAULT_TOOL_NAMES)) - set(seen))
    if missing:
        findings.append(f"mcp-tools-reference-zh.md: no row for {missing}")
    duplicated = sorted(name for name, count in seen.items() if count > 1)
    if duplicated:
        findings.append(f"mcp-tools-reference-zh.md: duplicate rows for {duplicated}")
    return findings


def find_toolset_doc_drift(docs_root: Path) -> list[str]:
    """Return all hand-doc/toolset mismatches; empty list means consistent."""
    toolset_by_name = _toolset_by_name()
    findings: list[str] = []

    reference = docs_root / "tool-reference.md"
    try:
        _findings = _check_core_list(reference.read_text(encoding="utf-8"))
    except OSError as exc:
        _findings = [f"tool-reference.md: unreadable ({exc})"]
    findings.extend(_findings)

    zh_reference = docs_root / "mcp-tools-reference-zh.md"
    try:
        _findings = _check_zh_reference(zh_reference.read_text(encoding="utf-8"), toolset_by_name)
    except OSError as exc:
        _findings = [f"mcp-tools-reference-zh.md: unreadable ({exc})"]
    findings.extend(_findings)
    return findings


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    docs_root = Path(args[0]) if args else Path(__file__).resolve().parents[2] / "docs"
    findings = find_toolset_doc_drift(docs_root)
    if findings:
        print(f"Toolset doc drift ({len(findings)} finding(s)):")
        for finding in findings:
            print(f"  - {finding}")
        return 1
    print("No toolset doc drift.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

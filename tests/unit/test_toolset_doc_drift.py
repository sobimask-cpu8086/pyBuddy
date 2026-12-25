from __future__ import annotations

from pathlib import Path

from McuBuddy.tool_doc_drift import find_toolset_doc_drift

ROOT = Path(__file__).parents[2]
DOCS = ROOT / "docs"


def test_current_docs_match_toolsets() -> None:
    assert find_toolset_doc_drift(DOCS) == []


def test_checker_reports_misplaced_toolset_label(tmp_path) -> None:
    zh_text = (DOCS / "mcp-tools-reference-zh.md").read_text(encoding="utf-8")
    drifted = zh_text.replace(
        "| `get_runtime_config` | `core` |", "| `get_runtime_config` | `probe` |", 1
    )
    assert drifted != zh_text
    (tmp_path / "mcp-tools-reference-zh.md").write_text(drifted, encoding="utf-8")
    (tmp_path / "tool-reference.md").write_text(
        (DOCS / "tool-reference.md").read_text(encoding="utf-8"), encoding="utf-8"
    )

    findings = find_toolset_doc_drift(tmp_path)

    assert any(
        "get_runtime_config" in finding and "'probe'" in finding for finding in findings
    )


def test_checker_reports_stale_core_list(tmp_path) -> None:
    reference_text = (DOCS / "tool-reference.md").read_text(encoding="utf-8")
    drifted = reference_text.replace(
        "- `svd_load`\n", "- `svd_load`\n- `probe_halt`\n", 1
    )
    assert drifted != reference_text
    (tmp_path / "tool-reference.md").write_text(drifted, encoding="utf-8")
    (tmp_path / "mcp-tools-reference-zh.md").write_text(
        (DOCS / "mcp-tools-reference-zh.md").read_text(encoding="utf-8"), encoding="utf-8"
    )

    findings = find_toolset_doc_drift(tmp_path)

    assert any("core list: not core" in finding for finding in findings)

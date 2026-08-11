from pathlib import Path

from graphify.detect import FileType, classify_file
from graphify.extract import collect_files, extract, extract_lean


FIXTURE = Path(__file__).parent / "fixtures" / "sample.lean"


def _imports(result: dict) -> list[dict]:
    return [edge for edge in result["edges"] if edge["relation"] == "imports"]


def test_lean_is_detected_and_collected(tmp_path):
    lean_file = tmp_path / "Main.lean"
    lean_file.write_text("import Init\n")

    assert classify_file(lean_file) == FileType.CODE
    assert collect_files(tmp_path) == [lean_file]


def test_extract_dispatches_lean():
    result = extract([FIXTURE])

    assert any(node["label"] == "sample.lean" for node in result["nodes"])
    assert {node["label"] for node in result["nodes"]} >= {
        "Mathlib.Data.Nat.Basic",
        "Mathlib.Tactic",
        "Lake.Util.«NativeLib»",
    }


def test_lean_extracts_public_multiple_and_commented_imports():
    result = extract_lean(FIXTURE)
    labels_by_id = {node["id"]: node["label"] for node in result["nodes"]}
    imported = [labels_by_id[edge["target"]] for edge in _imports(result)]

    assert imported == [
        "Mathlib.Data.Nat.Basic",
        "Mathlib.Tactic",
        "Lake.Util.«NativeLib»",
        "Visible.AfterBlock",
        "Visible.Second",
    ]
    assert all(edge["confidence"] == "EXTRACTED" for edge in _imports(result))


def test_lean_rejects_malformed_and_multiline_imports(tmp_path):
    path = tmp_path / "Malformed.lean"
    path.write_text(
        "import Good.Module, Fabricated.Module\n"
        "import\n"
        "  Multiline.Module\n"
        "import Unclosed.«Name\n"
        "import Also.Good\n"
    )

    result = extract_lean(path)
    labels_by_id = {node["id"]: node["label"] for node in result["nodes"]}
    imported = [labels_by_id[edge["target"]] for edge in _imports(result)]

    assert imported == ["Also.Good"]


def test_lean_unclosed_block_comment_fails_closed(tmp_path):
    path = tmp_path / "Unclosed.lean"
    path.write_text("import Should.NotAppear\n/- unterminated\n")

    assert _imports(extract_lean(path)) == []


def test_lean_comment_tokens_inside_strings_do_not_erase_imports(tmp_path):
    path = tmp_path / "Strings.lean"
    path.write_text('import Real.Dependency\ndef marker := "/-"\n')

    result = extract_lean(path)
    labels_by_id = {node["id"]: node["label"] for node in result["nodes"]}

    assert [labels_by_id[edge["target"]] for edge in _imports(result)] == [
        "Real.Dependency"
    ]


def test_lean_distinct_module_names_have_distinct_node_ids(tmp_path):
    path = tmp_path / "Distinct.lean"
    path.write_text("import A.B A_B\n")

    result = extract_lean(path)
    labels_by_id = {node["id"]: node["label"] for node in result["nodes"]}
    imported = [labels_by_id[edge["target"]] for edge in _imports(result)]

    assert imported == ["A.B", "A_B"]
    assert len({edge["target"] for edge in _imports(result)}) == 2

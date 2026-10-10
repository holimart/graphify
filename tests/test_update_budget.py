"""Budgeted, incremental `graphify update` (ph-graphify-update-budget).

Pins: a wall-clock budget stops extraction and writes a PARTIAL graph
(``partial: true`` + ``unvisited_roots``, CLI exit 3); an unchanged tree's second
run re-extracts zero files; ``--changed-only`` refuses to fall back to a full
re-extract when no baseline exists; skipped files stay queued until extracted.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from graphify.watch import _rebuild_code as _rebuild


def _rebuild_code(corpus: Path, **kwargs) -> bool:
    """The CLI's call shape: incremental unless told otherwise."""
    return _rebuild(corpus, **{"incremental": True, **kwargs})


def _make_corpus(root: Path, roots: int = 3) -> Path:
    corpus = root / "corpus"
    for i in range(roots):
        d = corpus / f"pkg{i}"
        d.mkdir(parents=True)
        (d / f"mod{i}.py").write_text(f"def f{i}():\n    return {i}\n", encoding="utf-8")
    return corpus


def _graph(corpus: Path) -> dict:
    return json.loads((corpus / "graphify-out" / "graph.json").read_text(encoding="utf-8"))


# In-process tests use budget 0 (deadline already passed, deterministic): a 0.01 s
# window is flaky once graphify's imports are warm. The CLI test below keeps 0.01 s
# because a cold subprocess spends longer than that importing before extraction.
def test_budget_exhaustion_writes_partial_graph(tmp_path):
    corpus = _make_corpus(tmp_path)
    status: dict = {}
    ok = _rebuild_code(corpus, acquire_lock=False, budget_seconds=0, status=status)
    assert ok is True
    assert status["partial"] is True
    assert status["unvisited_roots"], "a budget-stopped run must list the roots it did not visit"
    graph = _graph(corpus)
    assert graph.get("partial") is True
    assert graph.get("unvisited_roots"), "partial marker must carry the unvisited roots"


def test_budget_cli_exits_3_on_partial(tmp_path):
    corpus = _make_corpus(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-m", "graphify", "update", str(corpus), "--budget-seconds", "0.01"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 3, proc.stdout + proc.stderr


def test_unbudgeted_run_is_complete(tmp_path):
    corpus = _make_corpus(tmp_path)
    status: dict = {}
    assert _rebuild_code(corpus, acquire_lock=False, status=status) is True
    assert status["partial"] is False
    assert "partial" not in _graph(corpus) or _graph(corpus)["partial"] is False


def test_unchanged_second_run_touches_zero_files(tmp_path):
    corpus = _make_corpus(tmp_path)
    assert _rebuild_code(corpus, acquire_lock=False) is True
    status: dict = {}
    assert _rebuild_code(corpus, acquire_lock=False, status=status) is True
    assert status["touched"] == [], status


def test_one_changed_file_is_the_only_touched_file(tmp_path):
    corpus = _make_corpus(tmp_path)
    assert _rebuild_code(corpus, acquire_lock=False) is True
    target = corpus / "pkg1" / "mod1.py"
    target.write_text("def f1():\n    return 42\n\ndef g1():\n    return 0\n", encoding="utf-8")
    status: dict = {}
    assert _rebuild_code(corpus, acquire_lock=False, status=status) is True
    assert status["touched"] == ["pkg1/mod1.py"], status
    labels = {n["label"] for n in _graph(corpus)["nodes"]}
    assert "g1()" in labels


def test_changed_only_without_baseline_refuses(tmp_path):
    corpus = _make_corpus(tmp_path)
    status: dict = {}
    assert _rebuild_code(corpus, acquire_lock=False, changed_only=True, status=status) is False
    assert not (corpus / "graphify-out" / "graph.json").exists()


def test_partial_run_is_completed_by_next_unbudgeted_run(tmp_path):
    corpus = _make_corpus(tmp_path)
    status: dict = {}
    assert _rebuild_code(corpus, acquire_lock=False, budget_seconds=0, status=status) is True
    assert status["partial"] is True
    status2: dict = {}
    assert _rebuild_code(corpus, acquire_lock=False, status=status2) is True
    assert status2["partial"] is False
    assert _graph(corpus).get("partial") in (None, False)
    labels = {n["label"] for n in _graph(corpus)["nodes"]}
    for i in range(3):
        assert f"f{i}()" in labels, labels


def _visit_only_first_group(monkeypatch):
    """Make the deadline pass right after the first top-level directory."""
    from graphify import watch

    real = watch._extract_within_budget

    def one_group(targets, deadline, root, extract_group):
        calls = []

        def counted(group):
            calls.append(group)
            monkeypatch.setattr(watch.time, "monotonic", lambda: float("inf"))
            return extract_group(group)

        monkeypatch.setattr(watch.time, "monotonic", lambda: 0.0)
        try:
            return real(targets, deadline, root, counted)
        finally:
            monkeypatch.undo()

    monkeypatch.setattr(watch, "_extract_within_budget", one_group)


@pytest.mark.parametrize("no_cluster", [False, True])
def test_next_run_extracts_only_what_the_budget_skipped(tmp_path, monkeypatch, no_cluster):
    corpus = _make_corpus(tmp_path)
    _visit_only_first_group(monkeypatch)
    status: dict = {}
    assert _rebuild_code(corpus, budget_seconds=60, status=status, no_cluster=no_cluster)
    assert status["touched"] == ["pkg0/mod0.py"]
    graph = _graph(corpus)
    assert (graph["partial"], graph["unvisited_roots"]) == (True, ["pkg1", "pkg2"])

    status = {}
    assert _rebuild_code(corpus, status=status, no_cluster=no_cluster)
    assert status["touched"] == ["pkg1/mod1.py", "pkg2/mod2.py"]
    graph = _graph(corpus)
    assert "partial" not in graph and "unvisited_roots" not in graph
    assert {"f0()", "f1()", "f2()"} <= {n["label"] for n in graph["nodes"]}


def test_budget_stop_keeps_the_previous_state_of_unvisited_files(tmp_path):
    corpus = _make_corpus(tmp_path)
    assert _rebuild_code(corpus)
    (corpus / "pkg1" / "mod1.py").write_text("def renamed():\n    return 1\n", encoding="utf-8")
    assert _rebuild_code(corpus, budget_seconds=0)
    graph = _graph(corpus)
    assert graph["unvisited_roots"] == ["pkg1"]
    assert {"f0()", "f1()", "f2()"} <= {n["label"] for n in graph["nodes"]}

    assert _rebuild_code(corpus)
    labels = {n["label"] for n in _graph(corpus)["nodes"]}
    assert "renamed()" in labels and "f1()" not in labels


def test_explicit_change_list_does_not_clear_the_marker(tmp_path):
    """A commit hook names its own files; the skipped ones are still missing."""
    corpus = _make_corpus(tmp_path)
    assert _rebuild_code(corpus, budget_seconds=0)
    assert _rebuild_code(corpus, changed_paths=[corpus / "pkg0" / "mod0.py"])
    assert _graph(corpus)["unvisited_roots"] == ["pkg1", "pkg2"]


def test_marker_goes_when_the_unvisited_files_are_deleted(tmp_path):
    corpus = _make_corpus(tmp_path)
    assert _rebuild_code(corpus)
    late = corpus / "late"
    late.mkdir()
    (late / "new.py").write_text("def new():\n    return 0\n", encoding="utf-8")
    assert _rebuild_code(corpus, budget_seconds=0)
    assert _graph(corpus)["unvisited_roots"] == ["late"]
    (late / "new.py").unlink()
    assert _rebuild_code(corpus)
    assert "partial" not in _graph(corpus)


@pytest.mark.parametrize("value", ["", "soon", "-1", "nan"])
def test_cli_rejects_a_bad_budget(tmp_path, value):
    proc = subprocess.run(
        [sys.executable, "-m", "graphify", "update", str(tmp_path), f"--budget-seconds={value}"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2, proc.stdout + proc.stderr

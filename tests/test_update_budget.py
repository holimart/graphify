"""Budgeted, incremental `graphify update` (ph-graphify-update-budget).

Pins: a wall-clock budget stops extraction and writes a PARTIAL graph
(``partial: true`` + ``unvisited_roots``, CLI exit 3); an unchanged tree's second
run re-extracts zero files (stat sidecar); ``--changed-only`` refuses to fall
back to a full re-extract when no baseline exists.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from graphify.watch import _rebuild_code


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

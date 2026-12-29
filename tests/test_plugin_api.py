"""Tests for the Workspace Tree Navigator dashboard plugin_api.

Named test_plugin_api.py so the review-factory focused gate resolves
it for prismatic/shipped_plugins/.../dashboard/plugin_api.py changes
(test_<stem>.py). Covers the 2026-12-12 UI-walk bounds: capped roots,
bounded tree recursion, and the preview/download allowlist.
"""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path

import pytest

PLUGIN_API = (
    Path(__file__).resolve().parents[1]
    / "prismatic"
    / "shipped_plugins"
    / "hermes-plugin-workspace-tree-navigator"
    / "dashboard"
    / "plugin_api.py"
)


@pytest.fixture(scope="module")
def plugin():
    spec = importlib.util.spec_from_file_location("workspace_tree_plugin_api", PLUGIN_API)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_roots_are_capped(plugin):
    roots = plugin.get_workspace_roots()
    assert 0 < len(roots) <= plugin.MAX_WORKSPACE_ROOTS
    # Configured roots always survive the cap.
    for label in plugin.WORKSPACE_ROOTS:
        assert label in roots


def test_health_and_tree_are_sync_handlers(plugin):
    # Sync defs run in FastAPI's threadpool; async defs wedged the
    # dashboard event loop on filesystem walks (2026-12-12).
    assert not inspect.iscoroutinefunction(plugin.health)
    assert not inspect.iscoroutinefunction(plugin.get_tree)
    assert plugin.health()["ok"] is True


def test_allowlist_scope(plugin):
    assert plugin._is_allowed_path(Path("/home/ubuntu/work/some-project/file.py"))
    assert not plugin._is_allowed_path(Path("/etc/passwd"))
    assert not plugin._is_allowed_path(Path("/home/ubuntu/.hermes/config.yaml"))


def test_tree_depth_and_fanout_bounds(plugin, tmp_path):
    deep = tmp_path
    for i in range(plugin.MAX_TREE_DEPTH + 3):
        deep = deep / f"level{i}"
        deep.mkdir()
        (deep / "file.txt").write_text("x")
    for i in range(plugin.MAX_CHILDREN_PER_DIR + 5):
        (tmp_path / f"child{i:04d}.txt").write_text("x")

    tree = plugin._resolve_tree(str(tmp_path))
    assert len(tree["children"]) <= plugin.MAX_CHILDREN_PER_DIR
    assert tree["truncated"] is True

    node = plugin._resolve_tree(str(tmp_path / "level0"))
    depth = 0
    while node["children"]:
        dirs = [c for c in node["children"] if c["type"] == "directory"]
        if not dirs:
            break
        node = dirs[0]
        depth += 1
    assert depth <= plugin.MAX_TREE_DEPTH


def test_tree_skips_symlinked_dirs_and_ignored(plugin, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.txt").write_text("x")
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    (tmp_path / "node_modules").mkdir()
    (tmp_path / ".hidden").mkdir()

    names = {c["name"] for c in plugin._resolve_tree(str(tmp_path))["children"]}
    assert "real" in names
    assert "link" not in names
    assert "node_modules" not in names
    assert ".hidden" not in names

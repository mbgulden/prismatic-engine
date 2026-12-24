"""K05 core tests: prismatic/file_access.py (pure logic)."""

from __future__ import annotations

import hashlib

import pytest

from prismatic.attribution import Attribution, AttributionError
from prismatic.file_access import (
    REASON_MAX_CHARS,
    FileAccessError,
    build_file_access_event,
    coverage_gaps,
    file_access_enabled,
    hash_content,
    normalize_repo_path,
    post_tool_call,
    pre_tool_call,
    sanitize_reason,
)

ATTR = Attribution(task_id="t_1", run_id="run-1", profile="kai")
TOKEN = "ghp_" + "A" * 36


def build(**overrides):
    kwargs = dict(
        tool_name="write_file",
        path="prismatic/example.py",
        reason="t_1 implement step",
        attribution=ATTR,
        enabled=True,
    )
    kwargs.update(overrides)
    return build_file_access_event(**kwargs)


class TestOpMap:
    @pytest.mark.parametrize(
        ("tool", "op"),
        [
            ("read_file", "read"),
            ("write_file", "write"),
            ("patch", "patch"),
            ("delete", "delete"),
        ],
    )
    def test_tool_to_op(self, tool, op):
        assert build(tool_name=tool)["op"] == op

    def test_unknown_tool_rejected_not_guessed(self):
        with pytest.raises(FileAccessError):
            build(tool_name="shell")

    def test_unknown_op_rejected(self):
        with pytest.raises(FileAccessError):
            build(tool_name=None, op="chmod")

    def test_conflicting_op_rejected(self):
        with pytest.raises(FileAccessError):
            build(op="read")


class TestPaths:
    def test_relative_path_kept_and_hashed(self):
        event = build()
        assert event["path"] == "prismatic/example.py"
        assert (
            event["path_sha256"] == hashlib.sha256(b"prismatic/example.py").hexdigest()
        )

    def test_absolute_without_root_rejected(self):
        with pytest.raises(FileAccessError):
            build(path="/home/ubuntu/repo/prismatic/example.py")

    def test_absolute_inside_root_relativized_never_emitted(self, tmp_path):
        target = tmp_path / "prismatic" / "example.py"
        event = build(path=str(target), repo_root=str(tmp_path))
        assert event["path"] == "prismatic/example.py"
        assert not event["path"].startswith("/")

    def test_absolute_outside_root_rejected(self, tmp_path):
        with pytest.raises(FileAccessError):
            normalize_repo_path("/etc/passwd", repo_root=str(tmp_path))

    def test_dotdot_escape_rejected(self):
        with pytest.raises(FileAccessError):
            normalize_repo_path("../outside.py")


class TestReason:
    def test_reason_capped_at_300(self):
        clean, redactions = sanitize_reason("x " * 400)
        assert len(clean) == REASON_MAX_CHARS
        assert redactions == 0

    def test_token_shaped_reason_redacted_with_count(self):
        clean, redactions = sanitize_reason(f"push with {TOKEN} now")
        assert TOKEN not in clean
        assert redactions == 1

    def test_token_shaped_reason_rejected_in_strict_mode(self):
        with pytest.raises(FileAccessError):
            sanitize_reason(f"push with {TOKEN}", strict=True)

    def test_strict_requires_reason(self):
        with pytest.raises(FileAccessError):
            build(reason="", strict=True)

    def test_event_reason_never_carries_token(self):
        event = build(reason=f"deploy {TOKEN}")
        assert TOKEN not in event["reason"]
        assert event["reason_redactions"] == 1


class TestEvent:
    def test_flag_off_is_inert(self, monkeypatch):
        monkeypatch.delenv("PRISMATIC_FILE_ACCESS_EVENTS", raising=False)
        assert file_access_enabled() is False
        assert build(enabled=None) is None

    def test_flag_on_via_env(self, monkeypatch):
        monkeypatch.setenv("PRISMATIC_FILE_ACCESS_EVENTS", "1")
        assert build(enabled=None) is not None

    def test_attribution_triple_carried(self):
        event = build()
        assert (event["task_id"], event["run_id"], event["profile"]) == (
            "t_1",
            "run-1",
            "kai",
        )

    def test_strict_rejects_placeholder_attribution(self):
        with pytest.raises(AttributionError):
            build(attribution=Attribution(), strict=True)

    def test_event_hash_deterministic(self):
        assert build()["event_hash"] == build()["event_hash"]

    def test_bad_hash_rejected(self):
        with pytest.raises(FileAccessError):
            build(post_hash="not-a-hash")

    def test_pre_post_hooks(self):
        pre = pre_tool_call(
            tool_name="write_file",
            path="a.py",
            reason="r",
            attribution=ATTR,
            enabled=True,
            post_hash=hash_content("x"),
        )
        assert pre["post_hash"] is None
        post = post_tool_call(
            tool_name="write_file",
            path="a.py",
            reason="r",
            attribution=ATTR,
            enabled=True,
            post_hash=hash_content("x"),
        )
        assert post["post_hash"] == hash_content("x")


class TestCoverageGaps:
    def test_shell_redirect_write_is_unmatched(self):
        audited = hash_content("written via write_file")
        shell = hash_content("written via shell redirect")
        result = coverage_gaps(
            [{"deliverable_hash": audited}, {"deliverable_hash": shell}],
            stored_post_hashes=[audited],
        )
        assert result["total"] == 2
        assert result["matched"] == 1
        assert result["unmatched"] == 1
        assert result["unmatched_hashes"] == [shell]

    def test_all_matched_no_gaps(self):
        digest = hash_content("x")
        result = coverage_gaps([digest], [digest])
        assert result["unmatched"] == 0

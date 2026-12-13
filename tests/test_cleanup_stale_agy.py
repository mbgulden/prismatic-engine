"""Regression tests for cleanup_stale_agy exact-name matching.

Root cause (Dec 10, 2026): cleanup_stale_agy() matched the substring
"agy" anywhere in a `ps` line, so box-backup rsync -- whose arguments
contained --exclude 'agy_warm_cache/' -- was SIGTERMed every time it
passed 5 minutes of age.  Matching must be on the executable/process
name exactly, never on arguments.
"""

import signal
import subprocess
from unittest.mock import MagicMock, patch

from prismatic.dispatcher import cleanup_stale_agy


def _run_cleanup(ps_output: str, max_age_minutes: int = 5):
    """Run cleanup_stale_agy against canned ps output; return (killed, kill_calls)."""
    fake_result = MagicMock()
    fake_result.stdout = ps_output
    with (
        patch.object(subprocess, "run", return_value=fake_result) as mock_run,
        patch("prismatic.dispatcher.os.kill") as mock_kill,
    ):
        killed = cleanup_stale_agy(max_age_minutes=max_age_minutes)
    # The ps invocation must request comm so exact-name matching is possible.
    assert mock_run.call_args.args[0] == [
        "ps",
        "-eo",
        "pid,etime,comm,args",
        "--no-headers",
    ]
    return killed, mock_kill.call_args_list


def test_old_process_with_agy_only_in_argument_is_not_killed():
    # The exact box-backup rsync shape that was being killed.
    ps = (
        "  4242    30:00 rsync           rsync -a --exclude agy_warm_cache/ "
        "/home/ubuntu/ /mnt/nas/backup/\n"
    )
    killed, calls = _run_cleanup(ps)
    assert killed == 0
    assert calls == []


def test_old_genuine_agy_executable_is_killed():
    ps = "  5151    30:00 agy             /home/ubuntu/.local/bin/agy --print task\n"
    killed, calls = _run_cleanup(ps)
    assert killed == 1
    assert calls[0].args == (5151, signal.SIGTERM)


def test_old_agy_matched_by_argv0_basename_when_comm_differs():
    # Script-style launch: comm may show the interpreter, argv[0] is agy.
    ps = "  6161    30:00 python3         /home/ubuntu/.local/bin/agy --print task\n"
    killed, calls = _run_cleanup(ps)
    assert killed == 1
    assert calls[0].args == (6161, signal.SIGTERM)


def test_young_agy_under_threshold_is_not_killed():
    ps = "  7171    04:59 agy             /home/ubuntu/.local/bin/agy --print task\n"
    killed, calls = _run_cleanup(ps, max_age_minutes=5)
    assert killed == 0
    assert calls == []


def test_age_threshold_boundary_is_preserved():
    # Exactly at the threshold: not killed (strictly-greater rule).
    ps_at = "  8181    05:00 agy             agy --print task\n"
    killed, calls = _run_cleanup(ps_at, max_age_minutes=5)
    assert killed == 0
    assert calls == []
    # One second past: killed.
    ps_over = "  8181    05:01 agy             agy --print task\n"
    killed, calls = _run_cleanup(ps_over, max_age_minutes=5)
    assert killed == 1
    assert calls[0].args == (8181, signal.SIGTERM)


def test_lookalike_names_are_not_killed():
    ps = (
        "  9191    30:00 agy-helper      /usr/local/bin/agy-helper run\n"
        "  9292    30:00 strategy        strategy --agy-mode on\n"
        "  9393    30:00 magy            magy serve\n"
    )
    killed, calls = _run_cleanup(ps)
    assert killed == 0
    assert calls == []


def test_mixed_table_kills_only_stale_agy():
    ps = (
        "  4242    30:00 rsync           rsync -a --exclude agy_warm_cache/ src/ dst/\n"
        "  5151    30:00 agy             /home/ubuntu/.local/bin/agy --print a\n"
        "  7171    01:00 agy             /home/ubuntu/.local/bin/agy --print b\n"
        "  9191    45:00 agy-helper      agy-helper run\n"
    )
    killed, calls = _run_cleanup(ps)
    assert killed == 1
    assert [c.args[0] for c in calls] == [5151]

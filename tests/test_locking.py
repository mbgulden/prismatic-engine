"""Home-default portability: defaults follow ~, never a hardcoded user.

Regression for the ubuntu-latest move (decision 2A): PRISMATIC_HOME and the
Linear budget state dir defaulted to /home/ubuntu, which is permission-denied
on GitHub-hosted runners and wrong for the ghrunner service user.
"""

import os

from prismatic.core import locking
from prismatic.linear.budget import _default_state_dir


def test_prismatic_home_defaults_to_expanduser(monkeypatch):
    monkeypatch.delenv("PRISMATIC_HOME", raising=False)
    assert locking.PRISMATIC_HOME == os.environ.get(
        "PRISMATIC_HOME", os.path.expanduser("~")
    )
    assert "/home/ubuntu" not in locking.PRISMATIC_HOME or os.path.expanduser(
        "~"
    ) == "/home/ubuntu"


def test_budget_state_dir_defaults_under_home(monkeypatch):
    monkeypatch.delenv("PRISMATIC_STATE_DIR", raising=False)
    assert _default_state_dir() == os.path.expanduser(
        "~/work/prismatic-engine/prismatic_state"
    )


def test_budget_state_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("PRISMATIC_STATE_DIR", str(tmp_path))
    assert _default_state_dir() == str(tmp_path)

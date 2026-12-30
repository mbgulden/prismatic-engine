"""Pytest conftest for tests at the repository root.

RF-M3 (see GRO-4504) intentionally removed the auto-wrap pattern that
previously installed a test-only wrapper on ``ReviewQueue.enqueue_completed_work``
at conftest-load time. Tests that need to enqueue completed work now use
``enqueue_with_defaults`` from ``prismatic.review_factory.testing`` explicitly.

Why this conftest still exists
------------------------------
The file is preserved so that:

1. The gateway autouse authentication fixture below has a place to live.
2. Any future root-level pytest fixture declarations have a place to live.

Gateway autouse authentication fixture
--------------------------------------
The ``authenticated_gateway_test_client`` autouse fixture (originally added in
commit ``44ffe1c`` and stabilized across ``306b064`` / ``93de7b5``) supplies
control credentials to legacy gateway HTTP tests that do not opt in to
explicit credential setup. Without it, the ``control_authorization_middleware``
returns 401 for any non-read, non-webhook request and a large set of gateway
integration tests fail for an infrastructure reason unrelated to the test
itself.

RF-V1 hygiene commit (``tests: restore gateway auth autouse fixture for V3 HEAD``)
restores this fixture after it was inadvertently dropped by commit ``994b592``
(RF-R1/R2/R3) when the file was rewritten to install the RF enqueue wrapper.
The two fixtures are orthogonal: the auth fixture supplies *gateway* test
credentials; the RF-M3 helpers supply *review-factory* test bundles.

Historical context (RF-R2, prior to RF-M3)
------------------------------------------
Before RF-M3, this conftest installed a wrapper at module-load time
that filled in ``result_packet_path`` and ``result_packet_sha256``
defaults for any test that called
``ReviewQueue.enqueue_completed_work`` without supplying them. That
auto-wrap was brittle (see commit ``5e334c1``: install-once sentinel
fix) and is now removed.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import os as _os
import tempfile as _tempfile
# Hermetic git: the self-hosted runner's global git config sets
# core.hooksPath to a production guard that blocks pushes to main, which
# breaks tests that push to a local bare origin (test_janitor_gc). Point
# git at an empty global config for the whole test session; tests that
# need identity set it repo-locally.
_os.environ.setdefault(
    "GIT_CONFIG_GLOBAL",
    _os.path.join(_tempfile.mkdtemp(prefix="pe-test-gitconfig-"), "gitconfig"),
)
_os.environ.setdefault("GIT_CONFIG_NOSYSTEM", "1")

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) in sys.path:
    sys.path.remove(str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT))


# Deploy-receiver tests import pe.deploy.receiver at module scope, which builds
# the receiver app (and its pipeline) at import time. The pipeline refuses to
# guess a deploy source from CWD, so give the test session a benign default
# pointing at this checkout. Tests that exercise real deploys pass an explicit
# source_repo anyway; tests that prove the fail-fast unset behavior delete the
# var with monkeypatch first.
os.environ.setdefault("PRISMATIC_DEPLOY_SOURCE_REPO", str(REPO_ROOT))

loaded = sys.modules.get("prismatic")
if loaded is not None:
    module_file = getattr(loaded, "__file__", "") or ""
    if module_file and not module_file.startswith(str(REPO_ROOT)):
        for name in list(sys.modules):
            if name == "prismatic" or name.startswith("prismatic."):
                sys.modules.pop(name, None)


_CONTROL_TEST_TOKEN = "prisma...oken"
_ORIGINAL_TESTCLIENT_REQUEST = TestClient.request


@pytest.fixture(autouse=True)
def authenticated_gateway_test_client(request, tmp_path, monkeypatch):
    """Give legacy gateway tests explicit control credentials.

    The control-auth module's own adversarial tests opt out so they can prove
    missing/invalid credential behavior. Production code has no testing bypass.
    """

    if request.path.name == "test_dashboard_control_auth.py":
        return

    credentials = tmp_path / "control-auth-test.json"
    credentials.write_text(
        json.dumps(
            {
                "version": 1,
                "credentials": [
                    {
                        "actor": "pytest-gateway-client",
                        "token_sha256": hashlib.sha256(
                            _CONTROL_TEST_TOKEN.encode("utf-8")
                        ).hexdigest(),
                        "roles": ["operator", "approver", "executor"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    credentials.chmod(0o600)
    monkeypatch.setenv("PRISMATIC_CONTROL_AUTH_FILE", str(credentials))

    def authenticated_request(client, method, url, *args, **kwargs):
        headers = dict(kwargs.pop("headers", {}) or {})
        app_state = getattr(getattr(client, "app", None), "state", None)
        if bool(getattr(app_state, "prismatic_control_authorization_installed", False)):
            headers.setdefault("Authorization", f"Bearer {_CONTROL_TEST_TOKEN}")
        return _ORIGINAL_TESTCLIENT_REQUEST(
            client, method, url, *args, headers=headers, **kwargs
        )

    monkeypatch.setattr(TestClient, "request", authenticated_request)


@pytest.fixture(autouse=True)
def _tmp_alert_log_for_all_tests(tmp_path, monkeypatch):
    """Scope the deploy alert log to tmp for every test.

    Regression guard (Sep 22, 2026): ``test_process_deploy_pipeline`` drove
    the real ``emit_deploy_alert`` with no log override and wrote 14
    synthetic entries into ``~/.prismatic/alerts.log`` on the box. No test
    may write to the production alert log.

    ``default_alert_log_path()`` reads ``PRISMATIC_ALERT_LOG`` at call time,
    so pointing it at a per-test tmp file covers every emit path --
    including end-to-end pipeline tests that never pass ``log_path=``.
    Tests that assert on entries use their own tmp path or an explicit
    ``log_path=``; both compose with this fixture because their later
    ``monkeypatch.setenv`` wins and is undone independently.
    """
    monkeypatch.setenv("PRISMATIC_ALERT_LOG", str(tmp_path / "alerts.log"))


@pytest.fixture(autouse=True)
def _tmp_agy_completed_work_state(tmp_path, monkeypatch):
    """Scope AGY completed-work state to tmp for every test.

    Parallel-interference root cause (Dec 13, 2026 signal run, -n8 loadfile):
    ``tests/api/test_dispatch_gateway.py`` sets ``PRISMATIC_STATE_DIR`` to the
    shared persistent ``/tmp/prismatic-api-test-state`` at import time, and
    xdist collection imports it in every worker. AGY tests that pass an
    explicit DB path but no ``evidence_dir`` then defaulted their evidence
    root (and, for ingest-by-default callers, their DB) into that one shared
    directory. Deterministic completed-work ids collide across workers and
    across runs there: the directory held thousands of stale empty bundle
    dirs, so ``retain_completed_work_evidence`` saw ``bundle_dir.exists()``
    and read a manifest that was not there (35 failures across
    test_agy_completed_work / test_agy_merge_backlog / test_agy_pending_hold
    / test_agy_limited_overnight_runner; all pass standalone serial, where
    the dispatch-gateway module is never collected).

    ``default_db_path()`` / ``default_evidence_dir()`` /
    ``default_executor_runs_state_path()`` read these env vars at call time,
    so per-test tmp values isolate every default-path caller, including
    subprocess CLI tests that inherit ``os.environ``. Tests that set their
    own values with monkeypatch compose: their later setenv wins.
    """
    monkeypatch.setenv(
        "PRISMATIC_AGY_COMPLETED_WORK_DB", str(tmp_path / "agy_completed_work.db")
    )
    monkeypatch.setenv(
        "PRISMATIC_AGY_COMPLETED_WORK_EVIDENCE_DIR",
        str(tmp_path / "agy-completed-work-evidence"),
    )
    monkeypatch.setenv(
        "PRISMATIC_AGY_EXECUTOR_RUNS_STATE", str(tmp_path / "agy_executor_runs.json")
    )
    monkeypatch.setenv("PRISMATIC_AUDIT_DIR", str(tmp_path / "audit"))


# ---------------------------------------------------------------------------
# WS2 true-green signal: --quarantine-mode={signal,extended}
#
# ``signal`` (default): deselect the tests listed in tests/quarantine.yaml.
# This is the blocking set — it must be 100% green.
# ``extended``: run everything, including quarantined tests (informational).
# ---------------------------------------------------------------------------


def pytest_addoption(parser):
    parser.addoption(
        "--quarantine-mode",
        action="store",
        default="signal",
        choices=("signal", "extended"),
        help=(
            "WS2 true-green signal: 'signal' (default) deselects tests listed "
            "in tests/quarantine.yaml; 'extended' runs the full suite."
        ),
    )


def _load_quarantined_ids():
    try:
        import yaml
    except ImportError:
        return set()
    manifest = Path(__file__).resolve().parent / "quarantine.yaml"
    if not manifest.exists():
        return set()
    data = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
    return {e["id"] for e in data.get("entries", []) if e.get("id")}


def pytest_collection_modifyitems(session, config, items):
    if config.getoption("quarantine_mode", default="signal") != "signal":
        return
    quarantined = _load_quarantined_ids()
    if not quarantined:
        return
    deselected = [i for i in items if i.nodeid in quarantined]
    if deselected:
        items[:] = [i for i in items if i not in deselected]
        config.hook.pytest_deselected(items=deselected)


# ---------------------------------------------------------------------------
# Hermetic credit tracker: no test may scan the host filesystem or read a
# real credit ledger (t_5e3db56d diagnosis, t_e5557242 fix).
#
# dispatch_once constructs AIUltraCreditTracker unmocked, recursively scans
# the real host /tmp via parse_media_artifacts, and — once the scanned media
# exhausts the credit allocation — sleeps 5s per agent in the launch loop
# (68 agents; single test measured 361.60s), which cancelled the signal
# suite at the 30-minute CI timeout. Stub the seam session-wide:
# dispatcher imports the class function-locally
# (``from .credit_tracker import AIUltraCreditTracker``), so patching the
# source-module attribute is the seam. Tests that explicitly test the
# tracker itself (tests/test_credit_tracker*.py) are exempt.
# ---------------------------------------------------------------------------


class _StubAIUltraCreditTracker:
    """No-op stand-in: scans nothing, never warns, never throttles."""

    def __init__(self, *args, **kwargs):
        pass

    def parse_media_artifacts(self, *args, **kwargs):
        return []

    def evaluate_exhaustion_warning(self, *args, **kwargs):
        return None


@pytest.fixture(autouse=True)
def _stub_ai_ultra_credit_tracker(request, monkeypatch):
    if request.node.fspath.basename.startswith("test_credit_tracker"):
        return
    monkeypatch.setattr(
        "prismatic.credit_tracker.AIUltraCreditTracker",
        _StubAIUltraCreditTracker,
    )

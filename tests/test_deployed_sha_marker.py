"""DEPLOYED_SHA marker: written on deploy, never breaks one.

Contract fence (gardener 2026-W52, t_0d875e5b)
---------------------------------------------
The marker writer is deliberately duplicated across the deployment
boundary: the deploy receiver (``pe.deploy.receiver.write_deployed_sha_file``,
pinned stable venv) and the gateway (``prismatic.gateway.release_info.write_deployed_sha_marker``,
redeployed every merge) each carry their own copy. Do NOT dedupe the copies
across that boundary — this file fences them instead: both writers must pass
the same parametrized contract cases, so a one-copy change to the env var,
default path, or write semantics fails CI on that same change.

The five asymmetric legacy tests (receiver-only atomic/empty/missing-parent,
gateway-only writes/no-sha) are kept as named guards; the parametrized
contract below subsumes their behaviors.
"""

import pytest
from pe.deploy.receiver import write_deployed_sha_file
from prismatic.gateway.release_info import write_deployed_sha_marker

SHA = "fb4711802ac06c3e7f6f7a8108bb3d10abaac225"


@pytest.fixture(params=["receiver", "gateway"], ids=lambda name: name)
def writer(request, monkeypatch):
    """Both writers over one contract: the parametrized cases below run for
    each id. 'receiver' is the deploy-receiver copy (pinned stable venv),
    'gateway' the gateway copy (redeployed every merge)."""
    if request.param == "receiver":
        return write_deployed_sha_file
    monkeypatch.delenv("PRISMATIC_RELEASE_SHA", raising=False)
    return write_deployed_sha_marker


def test_contract_atomic_write_newline_no_tmp(tmp_path, monkeypatch, writer):
    """Contract 1: atomic replace — sha written with trailing newline, no .tmp left."""
    target = tmp_path / "DEPLOYED_SHA"
    target.write_text("56f031dc\n")
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert writer(SHA) is True
    assert target.read_text() == SHA + "\n"
    assert not (tmp_path / "DEPLOYED.tmp").exists()


def test_contract_empty_sha_writes_nothing(tmp_path, monkeypatch, writer):
    """Contract 2: empty sha -> False, nothing written."""
    target = tmp_path / "DEPLOYED_SHA"
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert writer("") is False
    assert not target.exists()


def test_contract_missing_parent_writes_nothing(tmp_path, monkeypatch, writer):
    """Contract 3: missing parent directory -> False, nothing written."""
    target = tmp_path / "nope" / "DEPLOYED_SHA"
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert writer("abc123") is False
    assert not target.exists()
    assert not (tmp_path / "nope").exists()


def test_contract_env_override_honored(tmp_path, monkeypatch, writer):
    """Contract 4: PRISMATIC_DEPLOYED_SHA_FILE override is the only path used."""
    target = tmp_path / "custom" / "SHA_MARKER"
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert writer(SHA) is False  # parent missing -> best-effort False
    target.parent.mkdir()
    assert writer(SHA) is True
    assert target.read_text() == SHA + "\n"


def test_contract_default_path_equivalence(tmp_path, monkeypatch, writer):
    """Contract 5: env unset + HOME=tmp with prismatic-engine/ present ->
    each writer writes $HOME/prismatic-engine/DEPLOYED_SHA."""
    home = tmp_path / "home"
    (home / "prismatic-engine").mkdir(parents=True)
    monkeypatch.delenv("PRISMATIC_DEPLOYED_SHA_FILE", raising=False)
    monkeypatch.setenv("HOME", str(home))
    assert writer(SHA) is True
    marker = home / "prismatic-engine" / "DEPLOYED_SHA"
    assert marker.read_text() == SHA + "\n"


def test_contract_oserror_returns_false(tmp_path, monkeypatch, writer):
    """Contract 6: OSError while writing -> False, no raise.

    The .tmp sibling is blocked by a directory, so write_text raises
    IsADirectoryError (an OSError) inside the writer's try block.
    """
    target = tmp_path / "DEPLOYED_SHA"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_sibling = target.with_suffix(".tmp")
    tmp_sibling.mkdir()
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert writer(SHA) is False
    assert not target.exists()


# ---------------------------------------------------------------------------
# Legacy asymmetric guards (kept from the pre-fence suite; behaviors
# subsumed by the contract above, preserved as named regression guards).
# ---------------------------------------------------------------------------


def test_writes_sha_atomically(tmp_path, monkeypatch):
    target = tmp_path / "DEPLOYED_SHA"
    target.write_text("56f031dc\n")
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert write_deployed_sha_file("fb4711802ac06c3e7f6f7a8108bb3d10abaac225") is True
    assert target.read_text() == "fb4711802ac06c3e7f6f7a8108bb3d10abaac225\n"
    assert not (tmp_path / "DEPLOYED.tmp").exists()


def test_empty_sha_writes_nothing(tmp_path, monkeypatch):
    target = tmp_path / "DEPLOYED_SHA"
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert write_deployed_sha_file("") is False
    assert not target.exists()


def test_missing_parent_is_best_effort(tmp_path, monkeypatch):
    target = tmp_path / "nope" / "DEPLOYED_SHA"
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert write_deployed_sha_file("abc123") is False
    assert not target.exists()


def test_gateway_marker_writes_running_sha(tmp_path, monkeypatch):
    target = tmp_path / "DEPLOYED_SHA"
    target.write_text("bbcf9467\n")
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    assert write_deployed_sha_marker("00256c1bbb71babe9aba21f174adac317ef62714") is True
    assert target.read_text() == "00256c1bbb71babe9aba21f174adac317ef62714\n"


def test_gateway_marker_no_sha_no_write(tmp_path, monkeypatch):
    target = tmp_path / "DEPLOYED_SHA"
    monkeypatch.setenv("PRISMATIC_DEPLOYED_SHA_FILE", str(target))
    monkeypatch.delenv("PRISMATIC_RELEASE_SHA", raising=False)
    assert write_deployed_sha_marker("") is False
    assert not target.exists()

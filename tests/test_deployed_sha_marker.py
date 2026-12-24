"""DEPLOYED_SHA marker: written on deploy, never breaks one."""

from pe.deploy.receiver import write_deployed_sha_file
from prismatic.gateway.release_info import write_deployed_sha_marker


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

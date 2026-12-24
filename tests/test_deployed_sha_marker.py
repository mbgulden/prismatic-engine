"""DEPLOYED_SHA marker: written on deploy, never breaks one."""

from pe.deploy.receiver import write_deployed_sha_file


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

#!/usr/bin/env python3
"""Secret-scan checker: pattern/path/line only, never prints matched values.

Scans git-tracked text files for hardcoded credential patterns and forbidden
tracked filenames. Exit 1 on any hit. `--self-test` proves the known-bad
fixture is caught (dummy values are built at runtime, never committed).
A line may carry an explicit `secret-scan: allow` marker for a reviewed
dummy fixture; that marker is auditable in review.
"""
import re
import io
import subprocess
import tarfile
import zipfile
import sys
import tempfile
from pathlib import Path

PATTERNS = {
    "telegram-bot-token": re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b"),
    "pem-private-key": re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"
    ),
    "github-token": re.compile(
        r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b"
        r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
    ),
    "google-api-key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "jwt-long": re.compile(
        r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\b"
    ),
}
ASSIGN = re.compile(
    r"""(?i)^\s*(?:export\s+)?["']?([A-Za-z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|_PASS|API_KEY|_KEY|PRIVATE_KEY)[A-Za-z0-9_]*)["']?\s*[:=]\s*["']?([^\s"'#]{8,})"""
)
ASSIGN_SUFFIXES = {".yaml", ".yml", ".toml", ".ini", ".ps1", ".sh", ".clean"}
PLACEHOLDER = re.compile(
    r"(?i)example|placeholder|changeme|replace|your[-_]|<[^>]+>|\$\{|^\*+$|^x+$|redacted|dummy|fake"
)
SKIP_DIRS = {".git", ".venv_dev", "node_modules", "__pycache__"}
SELF = "scripts/check_no_secrets.py"


def forbidden_name(rel: str) -> bool:
    name = Path(rel).name
    if name.startswith(".env") and not re.search(
        r"\.(example|template|sample)$", name
    ):
        return True
    if re.search(r"private-key|\.private\.pem$|\.p12$|\.pfx$", name):
        return True
    if name in {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}:
        return True
    if name in {"secrets.yaml", "secrets.yml"}:
        return True
    return False


def scan_text(rel: str, text: str) -> list[str]:
    hits = []
    if forbidden_name(rel):
        hits.append(f"{rel}:0 forbidden-tracked-filename")
    assign_scope = (
        Path(rel).suffix in ASSIGN_SUFFIXES or Path(rel).name.startswith(".env")
    )
    for i, line in enumerate(text.splitlines(), 1):
        if "secret-scan: allow" in line:
            continue
        for kind, rx in PATTERNS.items():
            if rx.search(line):
                hits.append(f"{rel}:{i} {kind}")
        if assign_scope:
            m = ASSIGN.match(line)
            if m:
                var, val = m.group(1), m.group(2)
                if re.search(r"(?i)(_env|_ref|secretname|keyref)$", var):
                    continue
                if PLACEHOLDER.search(val) or val.startswith(("$", "{")):
                    continue
                hits.append(f"{rel}:{i} hardcoded-assignment {var}")
    return hits


ARCHIVE_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".zip")


def scan_archive(rel: str, data: bytes) -> list[str]:
    """Scan archive member names + credential patterns (counts only)."""
    hits = []
    members: list[tuple[str, bytes]] = []
    try:
        if rel.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                for info in zf.infolist():
                    if info.file_size <= 5_000_000:
                        members.append((info.filename, zf.read(info)))
        else:
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                for m in tf.getmembers():
                    if m.isfile() and m.size <= 5_000_000:
                        f = tf.extractfile(m)
                        if f:
                            members.append((m.name, f.read()))
    except Exception:
        return [f"{rel}:0 unreadable-archive"]
    for name, blob in members:
        if forbidden_name(name):
            hits.append(f"{rel}!{name}:0 forbidden-tracked-filename")
        try:
            text = blob.decode()
        except UnicodeDecodeError:
            continue
        hits.extend(
            f"{rel}!{h}" for h in scan_text(name, text)
            if "forbidden-tracked" not in h
        )
    return hits


def scan_repo(root: Path) -> list[str]:
    files = subprocess.check_output(
        ["git", "-C", str(root), "ls-files"], text=True
    ).splitlines()
    hits: list[str] = []
    for rel in files:
        if rel == SELF or any(part in SKIP_DIRS for part in Path(rel).parts):
            continue
        p = root / rel
        try:
            if not p.is_file():
                continue
            if rel.endswith(ARCHIVE_SUFFIXES):
                if p.stat().st_size <= 100_000_000:
                    hits.extend(scan_archive(rel, p.read_bytes()))
                continue
            if p.stat().st_size > 2_000_000:
                continue
            text = p.read_text()
        except OSError:
            continue
        except UnicodeDecodeError:
            continue
        hits.extend(scan_text(rel, text))
    return hits


def self_test() -> int:
    # Known-bad fixture, assembled at runtime so no dummy secret is committed.
    bad_tg = "123456789" + ":" + "A" * 35
    bad_pem = "-----BEGIN " + "RSA PRIVATE KEY-----"
    cases = {
        "bad.py": f'token = "{bad_tg}"\n',
        "bad.pem.txt": bad_pem + "\n",
        ".env.clean": "EXAMPLE_API_KEY=" + "z" * 32 + "\n",
        "k3s/secrets.yaml": "stringData:\n  TUNNEL_TOKEN: " + "q" * 40 + "\n",
    }
    failures = [rel for rel, txt in cases.items() if not scan_text(rel, txt)]
    clean = scan_text(
        ".env.example", "# EXAMPLE_API_KEY=\nEXAMPLE_TOKEN_ENV=MY_TOKEN\n"
    )
    if failures or clean:
        print(f"self-test FAIL missed={failures} clean_hits={clean}")
        return 1
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        payload = ("EXAMPLE_API_KEY=" + "z" * 32 + "\n").encode()
        info = tarfile.TarInfo(".env.clean")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    if not scan_archive("source.tar", buf.getvalue()):
        print("self-test FAIL missed=archive")
        return 1
    print("self-test PASS known-bad=5/5 caught clean=0 hits")
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    hits = scan_repo(root)
    for hit in hits:
        print(hit)
    print(f"secret-scan: {len(hits)} hit(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())

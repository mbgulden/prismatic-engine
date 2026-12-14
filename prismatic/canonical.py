"""Canonical JSON for anything hashed or signed (plan section 1).

One canonicalizer: sorted keys, ``,``/``:`` separators, UTF-8, and
floats rejected outright (NaN/Infinity included) so a signed payload
can never depend on float rendering.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _validate(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (bool, int, str)):
        return
    if isinstance(value, float):
        raise ValueError(f"float not allowed in canonical payload at {path}")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"non-string key at {path}: {key!r}")
            _validate(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate(item, f"{path}[{index}]")
        return
    raise ValueError(f"unsupported type at {path}: {type(value).__name__}")


def canonical_json(value: Any) -> str:
    """Return the canonical JSON rendering of ``value``."""
    _validate(value)
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_bytes(value: Any) -> bytes:
    return canonical_json(value).encode("utf-8")


def payload_hash(value: Any) -> str:
    """sha256 hex of the canonical rendering."""
    return hashlib.sha256(canonical_bytes(value)).hexdigest()

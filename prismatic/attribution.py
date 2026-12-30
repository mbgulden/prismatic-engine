"""One attribution triple everywhere: task_id, run_id, profile.

Strict mode rejects placeholder values (``""``, ``SYSTEM``, ``unknown``
in any casing, K01 repair R2) for task-scoped events. Genuinely
system-scoped events say so explicitly with ``scope="system"`` and a
named subsystem instead of hiding in the SYSTEM junk drawer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

PLACEHOLDERS = frozenset({"", "system", "unknown", "none", "null"})

# Env names the worker environment is expected to carry, in priority order.
ENV_KEYS = {
    "task_id": ("PRISMATIC_TASK_ID", "HERMES_TASK_ID"),
    "run_id": ("PRISMATIC_RUN_ID", "HERMES_RUN_ID"),
    "profile": ("PRISMATIC_PROFILE", "HERMES_PROFILE"),
}


class AttributionError(ValueError):
    """Raised when strict attribution validation fails."""


def is_placeholder(value: object) -> bool:
    return not isinstance(value, str) or value.strip().casefold() in PLACEHOLDERS


@dataclass(frozen=True)
class Attribution:
    task_id: str = ""
    run_id: str = ""
    profile: str = ""
    scope: str = "task"
    subsystem: str = ""

    def validate(self, *, strict: bool = True) -> "Attribution":
        if not strict:
            return self
        if self.scope == "system":
            if is_placeholder(self.subsystem):
                raise AttributionError("system-scoped event requires a named subsystem")
            return self
        if self.scope != "task":
            raise AttributionError(f"unknown attribution scope: {self.scope!r}")
        bad = [
            name
            for name in ("task_id", "run_id", "profile")
            if is_placeholder(getattr(self, name))
        ]
        if bad:
            raise AttributionError(
                "task-scoped event missing real attribution: " + ", ".join(bad)
            )
        return self

    @property
    def is_attributed(self) -> bool:
        try:
            self.validate(strict=True)
        except AttributionError:
            return False
        return True

    def as_dict(self) -> dict[str, str]:
        return {
            "task_id": self.task_id,
            "run_id": self.run_id,
            "profile": self.profile,
            "scope": self.scope,
            "subsystem": self.subsystem,
        }

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Attribution":
        """Read the triple from the worker environment. Never defaults
        to SYSTEM and never remaps one profile to another (the
        orchestrator->fred remap was the 82% mislabel mechanism)."""
        source = os.environ if env is None else env
        values: dict[str, str] = {}
        for field, keys in ENV_KEYS.items():
            values[field] = next(
                (source[key].strip() for key in keys if source.get(key, "").strip()),
                "",
            )
        return cls(**values)

"""
Prismatic Engine — agent orchestration hub powered by Linear labels.
=====================================================================

Turn Linear labels into a pipeline orchestrator. Assign a label like
``pipeline::dev-agency`` to an issue and watch agents march through
the pipeline in sequence — each agent picks up, executes, and hands
off via label transitions.

Core subsystems:
  - **dispatcher**  — event loop that polls Linear, routes work, launches agents
  - **router**      — label-based pipeline detection and context formatting
  - **signals**     — transport layer for agent nudges (file, HTTP, Redis)
"""

from __future__ import annotations

__version__ = "0.2.0"
__all__ = ["__version__", "decide", "load_foreman_policy", "main"]

from .dispatcher import main


def __getattr__(name: str):
    # Bounded-foreman gate API (Chunk 7), lazily exported so importing
    # the package never pays for the gate until a caller asks for it.
    if name in ("decide", "load_foreman_policy"):
        from . import foreman_gate

        return {
            "decide": foreman_gate.decide,
            "load_foreman_policy": foreman_gate.load_policy,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

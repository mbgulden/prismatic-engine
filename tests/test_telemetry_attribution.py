from prismatic.telemetry_signal import build_signal, signal_event_from_env

ENV = {
    "PRISMATIC_TASK_ID": "t_5",
    "PRISMATIC_RUN_ID": "99",
    "PRISMATIC_PROFILE": "orchestrator",
}


def test_env_triple_lands_on_signal():
    signal = build_signal("telemetry", "tool_call", seq=3, env=ENV)
    assert signal["unattributed"] is False
    assert signal["attribution"]["task_id"] == "t_5"
    assert signal["attribution"]["run_id"] == "99"
    assert signal["attribution"]["profile"] == "orchestrator"


def test_missing_env_explicit_unattributed_never_system():
    signal = build_signal("telemetry", "tool_call", env={})
    assert signal["unattributed"] is True
    assert signal["attribution"] is None
    assert "SYSTEM" not in str(signal)


def test_event_from_env_carries_triple():
    event = signal_event_from_env("telemetry", "tool_call", env=ENV)
    assert event.attribution.is_attributed
    assert event.dedupe_key

import pytest

from prismatic.attribution import Attribution, AttributionError, is_placeholder


@pytest.mark.parametrize(
    "bad", ["", "SYSTEM", "system", " System ", "unknown", "UNKNOWN", None]
)
def test_placeholder_detection_casefold(bad):
    assert is_placeholder(bad)


def test_strict_rejects_placeholder_triple():
    with pytest.raises(AttributionError):
        Attribution(task_id="SYSTEM", run_id="", profile="unknown").validate()
    with pytest.raises(AttributionError):
        Attribution(task_id="t_1", run_id="42", profile="").validate()


def test_real_triple_passes():
    attr = Attribution(task_id="t_1", run_id="42", profile="kai")
    assert attr.validate() is attr
    assert attr.is_attributed


def test_system_scope_requires_named_subsystem():
    Attribution(scope="system", subsystem="review_factory").validate()
    with pytest.raises(AttributionError):
        Attribution(scope="system", subsystem="SYSTEM").validate()
    with pytest.raises(AttributionError):
        Attribution(scope="system").validate()


def test_from_env_no_remap_no_system_default():
    attr = Attribution.from_env(
        {
            "PRISMATIC_TASK_ID": "t_9",
            "PRISMATIC_RUN_ID": "7",
            "PRISMATIC_PROFILE": "orchestrator",
        }
    )
    assert attr.profile == "orchestrator"  # never remapped to fred
    empty = Attribution.from_env({})
    assert empty.task_id == "" and not empty.is_attributed

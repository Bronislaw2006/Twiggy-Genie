
import pytest

from app.evaluation.run_single_intent import _classify_evaluation_error


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (
            RuntimeError("429 RESOURCE_EXHAUSTED"),
            "quota_exhausted",
        ),
        (
            RuntimeError("503 UNAVAILABLE"),
            "service_unavailable",
        ),
        (
            RuntimeError("Something went wrong"),
            "evaluation_error",
        ),
    ],
)
def test_classify_evaluation_error(error, expected_status):
    result = _classify_evaluation_error(error)

    assert result["status"] == expected_status
    assert isinstance(result["message"], str)
    assert result["message"]

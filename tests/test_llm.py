from triage_ai.config import Settings
from triage_ai.llm import heuristic_classify


def test_heuristic_high_on_outage_language():
    out = heuristic_classify("API is down and returning 500s")
    assert out["severity"] == "high"


def test_heuristic_low_on_cosmetic():
    out = heuristic_classify("button padding is off by 2px")
    assert out["severity"] == "low"


def test_heuristic_high_on_error_rate():
    out = heuristic_classify("users reporting slow checkout", {"error_rate": 0.4})
    assert out["severity"] == "high"

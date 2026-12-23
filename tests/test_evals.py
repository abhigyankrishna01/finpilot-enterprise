"""A small evaluation in CI, so a rule change that lets bad invoices through fails the build."""

from finpilot.evals.run import run_cases, score
from finpilot.evals.scenarios import SCENARIOS, generate


def test_generator_is_repeatable_and_covers_every_scenario():
    first, second = generate(100, 1), generate(100, 1)
    assert [c.text for c in first] == [c.text for c in second]
    assert {c.scenario for c in first} == set(SCENARIOS)


def test_accuracy_does_not_regress():
    report = score(run_cases(generate(100, 11)))
    assert report["failed_runs"] == 0
    assert report["finding_recall"] >= 0.97
    assert report["route_accuracy"] >= 0.95
    assert report["defective_posted_without_review"] <= 1

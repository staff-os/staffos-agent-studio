"""pass@k, pass^k and the paired comparison, from upstream's per-row results."""

from __future__ import annotations

from staffos.quality import assertions, scoring

JUDGED_PASS: dict[str, object] = {"passed": True, "condition_results": [{"passed": True}]}
JUDGED_FAIL: dict[str, object] = {"passed": False, "condition_results": [{"passed": False}]}
#: What upstream writes for every row when the evaluation has no judgment conditions.
NOT_JUDGED: dict[str, object] = {"passed": False, "condition_results": []}


def _row(index: int, judgment: dict | None = None, *, error: str | None = None, completed: bool = True, calls=None):
    return scoring.AttemptRow(
        item_index=index,
        completed=completed,
        error=error,
        judgment=judgment,
        overall_score=None,
        tool_calls=calls,
    )


def _summary(rows, *, repeats=3, cases=None, rules=()):
    cases = cases or {1: "q1"}
    index_map = {}
    expanded = 0
    for case in cases:
        for attempt in range(1, repeats + 1):
            expanded += 1
            index_map[expanded] = (case, attempt)
    return scoring.summarize(index_map=index_map, case_labels=cases, repeats=repeats, rows=rows, rules=list(rules))


class TestScoreAttempt:
    def test_an_error_fails_whatever_the_judgment_says(self):
        assert scoring.score_attempt(_row(1, JUDGED_PASS, error="timeout"), [])["outcome"] == "failed"

    def test_judgment_without_conditions_decides_nothing(self):
        assert scoring.score_attempt(_row(1, NOT_JUDGED), [])["outcome"] == "undetermined"

    def test_judgment_and_assertions_must_all_hold(self):
        rules = assertions.parse([{"type": "must_call", "tool": "search"}])
        assert scoring.score_attempt(_row(1, JUDGED_PASS, calls=[{"name": "search"}]), rules)["outcome"] == "passed"
        assert scoring.score_attempt(_row(1, JUDGED_PASS, calls=[]), rules)["outcome"] == "failed"

    def test_assertions_alone_can_decide(self):
        rules = assertions.parse([{"type": "max_tool_calls", "value": 1}])
        scored = scoring.score_attempt(_row(1, NOT_JUDGED, calls=[{"name": "a"}]), rules)
        assert scored["outcome"] == "passed"
        assert scored["tool_call_count"] == 1

    def test_unfinished_is_pending(self):
        assert scoring.score_attempt(_row(1, None, completed=False), [])["outcome"] == "pending"


class TestSummarize:
    def test_stable_flaky_and_failing_cases(self):
        cases = {1: "stable", 2: "flaky", 3: "fail"}
        rows = [
            _row(1, JUDGED_PASS), _row(2, JUDGED_PASS), _row(3, JUDGED_PASS),
            _row(4, JUDGED_PASS), _row(5, JUDGED_FAIL), _row(6, JUDGED_PASS),
            _row(7, JUDGED_FAIL), _row(8, JUDGED_FAIL), _row(9, None, error="boom"),
        ]  # fmt: skip
        summary = _summary(rows, cases=cases)

        assert [case["status"] for case in summary["cases"]] == ["stable_pass", "flaky", "fail"]
        assert [case["passed_attempts"] for case in summary["cases"]] == [3, 2, 0]
        assert (summary["pass_at_k"], summary["pass_hat_k"], summary["failed_all"]) == (2, 1, 1)
        assert (summary["attempts_passed"], summary["attempts_decided"]) == (5, 9)
        assert summary["small_sample"] is True

    def test_a_case_with_attempts_missing_is_pending(self):
        summary = _summary([_row(1, JUDGED_PASS), _row(2, JUDGED_PASS)])
        assert summary["cases"][0]["status"] == "pending"
        assert summary["pass_hat_k"] == 0

    def test_rows_outside_the_map_are_ignored(self):
        summary = _summary([_row(1, JUDGED_PASS), _row(2, JUDGED_PASS), _row(3, JUDGED_PASS), _row(99, JUDGED_FAIL)])
        assert summary["cases"][0]["status"] == "stable_pass"

    def test_large_sample(self):
        cases = {index: f"q{index}" for index in range(1, scoring.SMALL_SAMPLE_CASES + 1)}
        summary = _summary([], repeats=1, cases=cases)
        assert summary["small_sample"] is False
        assert summary["pending"] == scoring.SMALL_SAMPLE_CASES


def _case(index, label, status, passed=0):
    return {"case_index": index, "label": label, "status": status, "passed_attempts": passed}


class TestCompare:
    BASE = {
        "case_count": 4, "pass_at_k": 3, "pass_hat_k": 2, "repeats": 3,
        "cases": [
            _case(1, "a", "stable_pass", 3),
            _case(2, "b", "flaky", 1),
            _case(3, "c", "stable_pass", 3),
            _case(4, "d", "pending"),
        ],
    }  # fmt: skip
    HEAD = {
        "case_count": 4, "pass_at_k": 3, "pass_hat_k": 2, "repeats": 3,
        "cases": [
            _case(1, "a", "flaky", 2),
            _case(2, "b", "stable_pass", 3),
            _case(3, "c", "stable_pass", 3),
            _case(5, "e", "fail"),
        ],
    }  # fmt: skip

    def test_same_totals_still_show_what_moved(self):
        result = scoring.compare(self.BASE, self.HEAD, same_dataset=True)

        assert [entry["key"] for entry in result["regressions"]] == [1]
        assert [entry["key"] for entry in result["improvements"]] == [2]
        assert result["unchanged"] == 1
        assert (result["paired"], result["only_in_base"], result["only_in_head"]) == (3, 1, 1)
        assert result["regressions"][0]["base_passed_attempts"] == 3
        assert result["regressions"][0]["head_passed_attempts"] == 2

    def test_unsettled_cases_are_not_guessed_at(self):
        head = {**self.HEAD, "cases": [*self.HEAD["cases"], _case(4, "d", "stable_pass", 3)]}
        result = scoring.compare(self.BASE, head, same_dataset=True)
        assert [entry["key"] for entry in result["unsettled"]] == [4]

    def test_different_datasets_pair_by_label(self):
        head = {**self.HEAD, "cases": [_case(10, "a", "fail"), _case(11, "z", "stable_pass", 3)]}
        result = scoring.compare(self.BASE, head, same_dataset=False)
        assert [entry["key"] for entry in result["regressions"]] == ["a"]
        assert result["paired"] == 1

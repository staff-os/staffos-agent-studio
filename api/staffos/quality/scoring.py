"""From upstream's per-row results to pass@k, pass^k and a paired version comparison.

An Agent is not deterministic: the same case can pass on one attempt and fail on the next. One
pass rate hides which of those an Agent is, so a repeated run reports two numbers per case:

* **pass@k** -- at least one of k attempts passed: what the Agent *can* do;
* **pass^k** -- all k attempts passed: what it does *reliably*. Release decisions read this one.

Comparing two versions by their totals hides the interesting part -- five cases better and five
worse adds up to "no change". So two groups are paired case by case and the report lists the
cases that went from reliably passing to not (regressions) and back (improvements).

What "passed" means for one attempt:

* the attempt errored -> failed;
* otherwise the upstream judgment (the evaluation's judgment conditions, when configured) and every
  process assertion must hold;
* with neither configured there is nothing to decide by, and the attempt is ``undetermined``.

Below ``SMALL_SAMPLE_CASES`` cases a percentage says more than the data does, so the report marks
the sample as small and the console shows counts only.

Pure functions; the caller loads rows and stores the result.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from operator import itemgetter
from typing import Any

from staffos.quality import assertions as assertion_rules

SMALL_SAMPLE_CASES = 30


@dataclass(frozen=True)
class AttemptRow:
    """One upstream ``evaluation_run_items`` row, reduced to what scoring reads."""

    item_index: int
    completed: bool
    error: str | None
    judgment: Mapping[str, Any] | None
    overall_score: float | None
    tool_calls: Sequence[Mapping[str, Any]] | None


def _judged(judgment: Mapping[str, Any] | None) -> bool | None:
    """The judgment's verdict, or None when no judgment condition was configured.

    Upstream writes a judgment for every row -- ``passed: false`` with no conditions when the
    evaluation has none -- so the verdict only means something when it has conditions behind it.
    """
    if not judgment or not judgment.get("condition_results"):
        return None
    return bool(judgment.get("passed"))


def score_attempt(row: AttemptRow, rules: Sequence[Any]) -> dict[str, Any]:
    checks = assertion_rules.check(rules, row.tool_calls) if rules else []
    judged = _judged(row.judgment)
    if not row.completed:
        outcome = "pending"
    elif row.error:
        outcome = "failed"
    else:
        verdicts: list[bool] = []
        if judged is not None:
            verdicts.append(judged)
        verdicts.extend(bool(check["passed"]) for check in checks)
        outcome = ("passed" if all(verdicts) else "failed") if verdicts else "undetermined"
    return {
        "item_index": row.item_index,
        "outcome": outcome,
        "error": row.error,
        "judgment_passed": judged,
        "overall_score": row.overall_score,
        "tool_call_count": None if row.tool_calls is None else len(row.tool_calls),
        "assertions": checks,
    }


def summarize(
    *,
    index_map: Mapping[int, tuple[int, int]],
    case_labels: Mapping[int, str],
    repeats: int,
    rows: Sequence[AttemptRow],
    rules: Sequence[Any],
) -> dict[str, Any]:
    """Group attempts by case and count pass@k / pass^k. Rows missing from ``index_map`` are ignored."""
    attempts_by_case: dict[int, list[dict[str, Any]]] = {case: [] for case in case_labels}
    for row in rows:
        located = index_map.get(row.item_index)
        if located is not None:
            case_index, attempt = located
            scored = score_attempt(row, rules)
            scored["attempt"] = attempt
            attempts_by_case.setdefault(case_index, []).append(scored)

    cases: list[dict[str, Any]] = []
    totals = {"pass_at_k": 0, "pass_hat_k": 0, "pending": 0, "undetermined": 0, "failed_all": 0}
    attempts_decided = 0
    attempts_passed = 0
    scores: list[float] = []
    for case_index in sorted(attempts_by_case):
        attempts = sorted(attempts_by_case[case_index], key=itemgetter("attempt"))
        outcomes = [item["outcome"] for item in attempts]
        for item in attempts:
            if item["outcome"] in {"passed", "failed"}:
                attempts_decided += 1
                attempts_passed += item["outcome"] == "passed"
            if item["overall_score"] is not None:
                scores.append(float(item["overall_score"]))
        if len(attempts) < repeats or "pending" in outcomes:
            status = "pending"
        elif "undetermined" in outcomes:
            status = "undetermined"
        elif all(outcome == "passed" for outcome in outcomes):
            status = "stable_pass"
        elif any(outcome == "passed" for outcome in outcomes):
            status = "flaky"
        else:
            status = "fail"
        totals["pass_at_k"] += status in {"stable_pass", "flaky"}
        totals["pass_hat_k"] += status == "stable_pass"
        totals["pending"] += status == "pending"
        totals["undetermined"] += status == "undetermined"
        totals["failed_all"] += status == "fail"
        cases.append(
            {
                "case_index": case_index,
                "label": case_labels.get(case_index, ""),
                "status": status,
                "passed_attempts": sum(outcome == "passed" for outcome in outcomes),
                "attempts": attempts,
            }
        )

    return {
        "repeats": repeats,
        "case_count": len(cases),
        "small_sample": len(cases) < SMALL_SAMPLE_CASES,
        **totals,
        "attempts_decided": attempts_decided,
        "attempts_passed": attempts_passed,
        "mean_overall_score": round(sum(scores) / len(scores), 4) if scores else None,
        "cases": cases,
    }


def compare(base: Mapping[str, Any], head: Mapping[str, Any], *, same_dataset: bool) -> dict[str, Any]:
    """Pair two summaries case by case: by case index on the same dataset, by label otherwise.

    A case counts as passing when it passed every attempt (pass^k). Cases still pending or
    undetermined on either side are listed apart rather than guessed at.
    """

    def keyed(summary: Mapping[str, Any]) -> dict[Any, Mapping[str, Any]]:
        key = "case_index" if same_dataset else "label"
        return {case[key]: case for case in summary.get("cases", [])}

    base_cases = keyed(base)
    head_cases = keyed(head)
    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []
    unsettled: list[dict[str, Any]] = []
    unchanged = 0
    for key in sorted(base_cases.keys() & head_cases.keys(), key=str):
        before = base_cases[key]
        after = head_cases[key]
        entry = {
            "key": key,
            "label": after.get("label") or before.get("label"),
            "base_status": before["status"],
            "head_status": after["status"],
            "base_passed_attempts": before["passed_attempts"],
            "head_passed_attempts": after["passed_attempts"],
        }
        if {before["status"], after["status"]} & {"pending", "undetermined"}:
            unsettled.append(entry)
        elif before["status"] == "stable_pass" and after["status"] != "stable_pass":
            regressions.append(entry)
        elif before["status"] != "stable_pass" and after["status"] == "stable_pass":
            improvements.append(entry)
        else:
            unchanged += 1
    return {
        "same_dataset": same_dataset,
        "paired": len(base_cases.keys() & head_cases.keys()),
        "only_in_base": len(base_cases.keys() - head_cases.keys()),
        "only_in_head": len(head_cases.keys() - base_cases.keys()),
        "regressions": regressions,
        "improvements": improvements,
        "unsettled": unsettled,
        "unchanged": unchanged,
        "base": {key: base.get(key) for key in ("case_count", "pass_at_k", "pass_hat_k", "repeats")},
        "head": {key: head.get(key) for key in ("case_count", "pass_at_k", "pass_hat_k", "repeats")},
    }

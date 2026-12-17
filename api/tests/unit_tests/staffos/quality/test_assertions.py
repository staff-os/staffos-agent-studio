"""Process assertions: yes-or-no checks over the tool calls upstream records for an attempt."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from staffos.quality import assertions

CALLS = [
    {"name": "search_orders", "tool_ref": "plugin/orders/search"},
    {"name": "search_orders", "tool_ref": "plugin/orders/search"},
    {"name": "send_mail"},
]


def _rules(*raw: dict) -> list:
    return assertions.parse(list(raw))


class TestCheck:
    def test_each_kind_passing(self):
        results = assertions.check(
            _rules(
                {"type": "must_call", "tool": "search_orders"},
                {"type": "must_call", "tool": "plugin/orders/search"},
                {"type": "must_not_call", "tool": "delete_order"},
                {"type": "max_tool_calls", "value": 3},
            ),
            CALLS,
        )
        assert [result["passed"] for result in results] == [True, True, True, True]
        assert [result["target"] for result in results] == [
            "search_orders",
            "plugin/orders/search",
            "delete_order",
            "3",
        ]

    def test_each_kind_failing_says_why(self):
        results = assertions.check(
            _rules(
                {"type": "must_call", "tool": "refund"},
                {"type": "must_not_call", "tool": "send_mail"},
                {"type": "max_tool_calls", "value": 2},
            ),
            CALLS,
        )
        assert [(result["passed"], result["detail"]) for result in results] == [
            (False, "not_called"),
            (False, "called"),
            (False, "3 calls"),
        ]

    def test_without_a_record_nothing_can_be_shown_to_hold(self):
        results = assertions.check(_rules({"type": "must_not_call", "tool": "x"}), None)
        assert results == [{"type": "must_not_call", "target": "x", "passed": False, "detail": "no_tool_record"}]

    def test_an_empty_record_is_a_record(self):
        results = assertions.check(_rules({"type": "max_tool_calls", "value": 0}), [])
        assert results[0]["passed"] is True


class TestParse:
    def test_none_is_no_rules(self):
        assert assertions.parse(None) == []

    @pytest.mark.parametrize(
        "raw",
        [
            [{"type": "must_call"}],
            [{"type": "must_call", "tool": ""}],
            [{"type": "max_tool_calls", "value": -1}],
            [{"type": "regex", "pattern": ".*"}],
        ],
    )
    def test_malformed_rules_are_refused(self, raw):
        with pytest.raises(ValidationError):
            assertions.parse(raw)

    def test_too_many_rules(self):
        with pytest.raises(ValueError, match="At most"):
            assertions.parse([{"type": "must_call", "tool": f"t{i}"} for i in range(assertions.MAX_ASSERTIONS + 1)])

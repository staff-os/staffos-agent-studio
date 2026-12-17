"""Expanding a dataset into k copies of every case, and remembering where each copy came from."""

from __future__ import annotations

import csv
import io

import pytest

from staffos.quality import datasets


def _read(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8"))))


class TestCasesToRows:
    def test_only_the_columns_some_case_uses(self):
        rows = datasets.cases_to_rows([datasets.CaseRow(query="a"), datasets.CaseRow(query="b")])
        assert rows == [["index", "query"], [1, "a"], [2, "b"]]

    def test_criteria_as_a_json_array(self):
        rows = datasets.cases_to_rows(
            [
                datasets.CaseRow(query="a", expected_output="x", success_criteria=["提到订单号"]),
                datasets.CaseRow(query="b"),
            ]
        )
        assert rows[0] == ["index", "query", "expected_output", "success_criteria"]
        assert rows[1] == [1, "a", "x", '["提到订单号"]']
        assert rows[2] == [2, "b", "", ""]

    def test_an_empty_case_set_is_refused(self):
        with pytest.raises(datasets.DatasetError):
            datasets.cases_to_rows([])


class TestExpand:
    ROWS = [["index", "query", "expected_output"], [7, "q7", "a7"], [9, "q9", "a9"]]

    def test_every_case_k_times_indexed_in_order(self):
        expanded = datasets.expand(self.ROWS, repeats=3, max_rows=500, stem="cases")

        assert expanded.filename == "cases-x3.csv"
        assert expanded.case_count == 2
        assert _read(expanded.content) == [
            ["index", "query", "expected_output"],
            ["1", "q7", "a7"],
            ["2", "q7", "a7"],
            ["3", "q7", "a7"],
            ["4", "q9", "a9"],
            ["5", "q9", "a9"],
            ["6", "q9", "a9"],
        ]
        assert expanded.index_map == {1: (7, 1), 2: (7, 2), 3: (7, 3), 4: (9, 1), 5: (9, 2), 6: (9, 3)}
        assert expanded.case_labels == {7: "q7", 9: "q9"}

    def test_the_digest_follows_the_cases_not_the_repeats(self):
        three = datasets.expand(self.ROWS, repeats=3, max_rows=500, stem="cases")
        five = datasets.expand(self.ROWS, repeats=5, max_rows=500, stem="cases")
        changed = datasets.expand([*self.ROWS[:2], [9, "q9", "different"]], repeats=3, max_rows=500, stem="cases")
        assert three.digest == five.digest
        assert three.digest != changed.digest

    def test_blank_rows_are_skipped_and_short_rows_padded(self):
        expanded = datasets.expand(
            [["index", "query", "expected_output"], ["", "", ""], [1, "q"]], repeats=1, max_rows=10, stem="s"
        )
        assert _read(expanded.content) == [["index", "query", "expected_output"], ["1", "q", ""]]

    @pytest.mark.parametrize(
        ("rows", "repeats", "max_rows"),
        [
            ([["id", "query"], [1, "q"]], 1, 10),  # first column is not index
            ([["index", "query"], [1, "a"], [1, "b"]], 1, 10),  # duplicated index
            ([["index", "query"]], 1, 10),  # no case
            ([["index", "query"], [1, "a"], [2, "b"]], 3, 5),  # 6 rows over the limit
            ([["index", "query"], [1, "a"]], 0, 10),  # repeats out of range
            ([["index", "query"], [1, "a"]], datasets.MAX_REPEATS + 1, 100),
        ],
    )
    def test_refusals(self, rows, repeats, max_rows):
        with pytest.raises(datasets.DatasetError):
            datasets.expand(rows, repeats=repeats, max_rows=max_rows, stem="s")


class TestReadRows:
    def test_csv_with_a_byte_order_mark(self):
        assert datasets.read_rows("\ufeffindex,query\n1,问\n".encode(), "x.CSV") == [["index", "query"], ["1", "问"]]

    def test_other_formats_are_refused(self):
        with pytest.raises(datasets.DatasetError):
            datasets.read_rows(b"{}", "x.json")

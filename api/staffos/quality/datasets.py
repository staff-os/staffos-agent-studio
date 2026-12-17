"""Evaluation dataset files: built from a case set, and expanded so one run tries every case k times.

Upstream's Evaluation runs one dataset file once. Repeating a case is the cheapest way to see
whether an Agent is *reliably* right rather than right once, and the cheapest way to repeat it is
to let upstream do the work: write every case ``repeats`` times into one file and start one run.
That keeps a repeated evaluation to one of the tenant's ``EVALUATION_MAX_CONCURRENT_RUNS`` slots,
inherits upstream's checkpoints and heartbeat recovery as they are, and needs no change to
upstream's evaluation code. The price is ``EVALUATION_MAX_DATASET_ROWS``, which now bounds cases
times repeats.

Rows are copied cell for cell, so whatever reference columns the file carries
(``expected_output``, ``success_criteria``, ``expected_tool_calls``, node-scoped variants) keep
meaning what upstream reads them to mean. Only the ``index`` column is rewritten: upstream rejects
duplicate indices, so expanded rows are numbered 1..n and the group keeps the way back.

Pure functions; nothing here touches the database or storage.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

MAX_REPEATS = 10


class DatasetError(ValueError):
    """The dataset cannot be expanded; the message is safe to show."""


@dataclass(frozen=True)
class ExpandedDataset:
    content: bytes
    filename: str
    digest: str
    case_count: int
    #: expanded index -> (case index, attempt), attempt counted from 1
    index_map: dict[int, tuple[int, int]]
    #: case index -> label shown in reports (the first input value, normally the query)
    case_labels: dict[int, str]


@dataclass(frozen=True)
class CaseRow:
    query: str
    expected_output: str | None = None
    success_criteria: Sequence[str] = ()


def cases_to_rows(cases: Sequence[CaseRow]) -> list[list[Any]]:
    """Write a case set as the header plus one row per case, in upstream's Agent dataset schema."""
    if not cases:
        raise DatasetError("The case set is empty.")
    has_expected = any(case.expected_output for case in cases)
    has_criteria = any(case.success_criteria for case in cases)
    header: list[Any] = ["index", "query"]
    if has_expected:
        header.append("expected_output")
    if has_criteria:
        header.append("success_criteria")
    rows: list[list[Any]] = [header]
    for position, case in enumerate(cases, start=1):
        row: list[Any] = [position, case.query]
        if has_expected:
            row.append(case.expected_output or "")
        if has_criteria:
            # A JSON array is one of the cell forms upstream's success_criteria parser accepts.
            row.append(json.dumps(list(case.success_criteria), ensure_ascii=False) if case.success_criteria else "")
        rows.append(row)
    return rows


def read_rows(content: bytes, filename: str) -> list[list[Any]]:
    """Read a CSV or XLSX dataset into rows of cell values, header first."""
    lowered = filename.lower()
    if lowered.endswith(".csv"):
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DatasetError("CSV datasets must be UTF-8 encoded.") from exc
        return [list(row) for row in csv.reader(io.StringIO(decoded))]
    if lowered.endswith(".xlsx"):
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(content), read_only=True)
        sheet = workbook.active
        if sheet is None:
            raise DatasetError("The XLSX file has no active worksheet.")
        return [list(row) for row in sheet.iter_rows(values_only=True)]
    raise DatasetError("Datasets must be CSV or XLSX files.")


def _is_blank(row: Sequence[Any]) -> bool:
    return all(value is None or str(value).strip() == "" for value in row)


def _cell(value: Any) -> str:
    return "" if value is None else str(value)


def expand(rows: Sequence[Sequence[Any]], *, repeats: int, max_rows: int, stem: str) -> ExpandedDataset:
    """Copy every case ``repeats`` times into one CSV and remember where each copy came from.

    Case indices follow upstream's own reading of the ``index`` column -- its integer value, or the
    row's position when it is not one -- so a report can name a case the way the file does.
    """
    if not 1 <= repeats <= MAX_REPEATS:
        raise DatasetError(f"Repeats must be between 1 and {MAX_REPEATS}.")
    if len(rows) < 2:
        raise DatasetError("The dataset needs a header row and at least one case.")
    header = [_cell(value).strip() for value in rows[0]]
    if not header or header[0].lower() != "index":
        raise DatasetError("The first column of the dataset must be 'index'.")

    cases: list[tuple[int, list[str]]] = []
    seen: set[int] = set()
    numbered = ((position, row) for position, row in enumerate(rows[1:], start=1) if not _is_blank(row))
    for position, row in numbered:
        cells = [_cell(value) for value in row[: len(header)]]
        cells += [""] * (len(header) - len(cells))
        try:
            case_index = int(cells[0])
        except ValueError:
            case_index = position
        if case_index in seen:
            raise DatasetError(f"Dataset index '{case_index}' is duplicated.")
        seen.add(case_index)
        cases.append((case_index, cells))
    if not cases:
        raise DatasetError("The dataset needs a header row and at least one case.")
    if len(cases) * repeats > max_rows:
        raise DatasetError(
            f"{len(cases)} cases x {repeats} repeats is {len(cases) * repeats} rows; "
            f"an evaluation run takes at most {max_rows}."
        )

    digest = hashlib.sha256()
    digest.update(json.dumps(header, ensure_ascii=False).encode())
    for case_index, cells in cases:
        digest.update(json.dumps([case_index, cells[1:]], ensure_ascii=False).encode())

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    index_map: dict[int, tuple[int, int]] = {}
    expanded_index = 0
    for case_index, cells in cases:
        for attempt in range(1, repeats + 1):
            expanded_index += 1
            index_map[expanded_index] = (case_index, attempt)
            writer.writerow([expanded_index, *cells[1:]])

    labels = {case_index: (cells[1] if len(cells) > 1 else "")[:200] for case_index, cells in cases}
    return ExpandedDataset(
        content=buffer.getvalue().encode("utf-8"),
        filename=f"{stem}-x{repeats}.csv",
        digest=digest.hexdigest(),
        case_count=len(cases),
        index_map=index_map,
        case_labels=labels,
    )

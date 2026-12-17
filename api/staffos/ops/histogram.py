"""Fixed-bucket latency histograms, so percentiles survive being summed across hours.

The edges are seconds and roughly logarithmic: a chat reply lives in the first few buckets, a
scheduled agent workflow -- which routinely runs for tens of minutes -- in the last few. Eighteen
buckets -- seventeen edges plus everything above two hours. Changing the edges changes the meaning
of every stored row, so a change here needs a full backfill; that is why they are a constant and
not a setting.

A percentile read from a histogram is exact to the bucket and interpolated inside it, which is
the precision an operations page needs: telling 6 s from 12 s, not 6.1 s from 6.3 s.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Sequence

EDGES: tuple[float, ...] = (0.5, 1, 2, 3, 5, 8, 13, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200)
SIZE = len(EDGES) + 1


def empty() -> list[int]:
    return [0] * SIZE


def bucket_of(seconds: float) -> int:
    """Index of the bucket ``seconds`` falls in. An edge belongs to the bucket it closes."""
    return bisect_left(EDGES, max(seconds, 0.0))


def add(hist: list[int], seconds: float) -> None:
    hist[bucket_of(seconds)] += 1


def merge(hists: Iterable[Sequence[int] | None]) -> list[int]:
    total = empty()
    for hist in hists:
        if not hist:
            continue
        # A stored row is never longer than SIZE, but a shorter one (written before an edge was
        # added) still merges into the buckets it does have.
        for index, count in enumerate(hist[:SIZE]):
            total[index] += int(count or 0)
    return total


def percentile(hist: Sequence[int], q: float) -> float | None:
    """The ``q`` quantile (0-1) of the histogram, or ``None`` when it is empty.

    Linear inside the bucket the rank lands in. The open-ended last bucket has no upper edge to
    interpolate towards, so anything there reads as the last edge -- "slower than two hours".
    """
    count = sum(hist)
    if count <= 0:
        return None

    rank = q * count
    seen = 0
    for index, n in enumerate(hist):
        if n <= 0:
            continue
        if seen + n >= rank:
            if index >= len(EDGES):
                return float(EDGES[-1])
            low = 0.0 if index == 0 else float(EDGES[index - 1])
            high = float(EDGES[index])
            return low + (high - low) * ((rank - seen) / n)
        seen += n
    return float(EDGES[-1])

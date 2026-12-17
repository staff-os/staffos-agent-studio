from staffos.ops import histogram


def test_an_edge_belongs_to_the_bucket_it_closes():
    assert histogram.bucket_of(0.0) == 0
    assert histogram.bucket_of(0.5) == 0
    assert histogram.bucket_of(0.51) == 1
    assert histogram.bucket_of(7200) == len(histogram.EDGES) - 1
    assert histogram.bucket_of(7201) == len(histogram.EDGES)


def test_negative_latency_counts_as_zero():
    assert histogram.bucket_of(-3) == 0


def test_percentile_of_an_empty_histogram_is_none():
    assert histogram.percentile(histogram.empty(), 0.95) is None


def test_percentile_interpolates_inside_the_bucket():
    hist = histogram.empty()
    for _ in range(10):
        histogram.add(hist, 4.0)  # bucket (3, 5]
    # Rank 9.5 of 10 lands 95% of the way through the bucket.
    assert histogram.percentile(hist, 0.95) == 3 + 2 * 0.95


def test_percentile_picks_the_bucket_the_rank_lands_in():
    hist = histogram.empty()
    for _ in range(90):
        histogram.add(hist, 0.2)
    for _ in range(10):
        histogram.add(hist, 25)
    p95 = histogram.percentile(hist, 0.95)
    assert p95 is not None
    assert 20 < p95 <= 30


def test_long_runs_are_not_capped_at_minutes():
    # Scheduled agent workflows run for 15-90 minutes; their P95 must say so.
    hist = histogram.empty()
    for seconds in (900, 1500, 2400, 4000, 5000):
        histogram.add(hist, seconds)
    p95 = histogram.percentile(hist, 0.95)
    assert p95 is not None
    assert 3600 < p95 <= 7200


def test_open_ended_bucket_reads_as_the_last_edge():
    hist = histogram.empty()
    histogram.add(hist, 10_000)
    assert histogram.percentile(hist, 0.5) == histogram.EDGES[-1]


def test_merge_skips_missing_and_tolerates_short_rows():
    merged = histogram.merge([None, [1, 2], histogram.empty(), [0, 1, 0]])
    assert merged[:3] == [1, 3, 0]
    assert len(merged) == histogram.SIZE

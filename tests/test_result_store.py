"""Export Outputs wait in memory for a while, within a size budget, then go."""

from datetime import timedelta

from export_service.adapters.runtime.result_store import InMemoryResultStore
from export_service.domain.jobs import OutputKind

XLSX, JSON = OutputKind.XLSX, OutputKind.JSON


def store(clock, max_bytes=100, minutes=30):
    return InMemoryResultStore(clock, ttl=timedelta(minutes=minutes), max_bytes=max_bytes)


def test_an_output_can_be_fetched_until_it_expires(clock):
    results = store(clock)
    assert results.put(1, XLSX, b"workbook")

    clock.advance(timedelta(minutes=29, seconds=59))
    assert results.get(1, XLSX).data == b"workbook"
    assert results.get(1, JSON) is None

    clock.advance(timedelta(seconds=1))
    assert results.get(1, XLSX) is None


def test_the_oldest_outputs_make_room_for_new_ones(clock):
    results = store(clock, max_bytes=100)
    results.put(1, XLSX, b"a" * 40)
    clock.advance(timedelta(seconds=1))
    results.put(2, XLSX, b"b" * 40)
    clock.advance(timedelta(seconds=1))

    assert results.put(3, JSON, b"c" * 40)

    assert results.get(1, XLSX) is None
    assert results.get(2, XLSX).data == b"b" * 40
    assert results.get(3, JSON).data == b"c" * 40


def test_an_output_bigger_than_the_whole_budget_is_not_kept(clock):
    results = store(clock, max_bytes=100)
    results.put(1, XLSX, b"a" * 40)

    assert not results.put(2, XLSX, b"b" * 101)

    assert results.get(2, XLSX) is None
    assert results.get(1, XLSX).data == b"a" * 40


def test_expired_outputs_free_their_space(clock):
    results = store(clock, max_bytes=100)
    results.put(1, XLSX, b"a" * 60)
    clock.advance(timedelta(minutes=31))
    results.put(2, XLSX, b"b" * 60)
    clock.advance(timedelta(minutes=1))

    assert results.put(3, XLSX, b"c" * 40)
    assert results.get(2, XLSX).data == b"b" * 60

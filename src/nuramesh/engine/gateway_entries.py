"""Whether a gateway call's `model.called` is already on its run's stream (#2333, ND2445).

The late record (`models._record_late`) reads the stream's history first, holding no write lock
(`scan_entry`), then inside its exclusive unit only what was appended since (`entry_in_unit`), so
check and write are one unit and the call is recorded once. The ledger is append-only and a
stream's entries commit in seq order.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

from nuramesh.core.ledger import EventType, LedgerEvent
from nuramesh.stores.base import Store, UnitOfWork

_PAGE = 1000


def has_entry(events: Iterable[LedgerEvent], reservation_id: str) -> bool:
    """Whether a `model.called` of the call (by reservation id) is among `events`."""
    return any(
        e.type == EventType.MODEL_CALLED.value
        and str(e.payload.get("reservation", "")) == reservation_id
        for e in events
    )


def _find(
    read: Callable[[int], Sequence[LedgerEvent]],
    reservation_id: str,
    outcomes: tuple[str, ...] | None,
    after: int,
) -> tuple[LedgerEvent | None, int]:
    """The call's first `model.called` among the pages `read(seq)` gives after `after` (with one
    of `outcomes`, when given), and the last seq read."""
    while True:
        page = read(after)
        for event in page:
            if has_entry((event,), reservation_id) and (
                outcomes is None or event.payload.get("outcome") in outcomes
            ):
                return event, event.seq
        if page:
            after = page[-1].seq
        if len(page) < _PAGE:
            return None, after


def scan_entry(
    store: Store, stream: str, reservation_id: str, outcomes: tuple[str, ...] | None = None
) -> tuple[LedgerEvent | None, int]:
    """The read of the stream's history BEFORE the exclusive unit, holding no write lock: the
    call's `model.called` if committed, and the last seq read. The stream is append-only and its
    entries commit in seq order, so `entry_in_unit` need only read after that seq."""
    return _find(
        lambda after: list(store.read_stream(stream, after_seq=after, limit=_PAGE)),
        reservation_id,
        outcomes,
        0,
    )


def entry_in_unit(
    uow: UnitOfWork,
    stream: str,
    reservation_id: str,
    outcomes: tuple[str, ...] | None = None,
    after: int = 0,
) -> LedgerEvent | None:
    """The call's first `model.called` on `stream` after seq `after` (with one of `outcomes`,
    when given), read inside `uow`: in an exclusive unit nobody else can append it before this
    unit ends."""
    return _find(lambda seq: uow.events_after(stream, seq, _PAGE), reservation_id, outcomes, after)[
        0
    ]


__all__ = ["entry_in_unit", "has_entry", "scan_entry"]

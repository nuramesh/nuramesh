"""Reads the ledger for the cost views: which runs, which entries, which facts.

Nothing is stored and nothing is written: every number is computed from the ledger streams of
the organization's runs, up to `as_of`. A stream is read in pages of `PAGE` entries, filtered by
type and time in the store, and added up while it is read: no request is refused for its size and
no sum is ever truncated. The time a request takes grows with the entries it has to read.
"""

import heapq
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation

from nuramesh.core.costs import (
    UNKNOWN_ROLE,
    Placed,
    RunFacts,
    SpendCall,
    TaskMove,
    TaskState,
    call_cost_class,
    codepoints,
    is_late_answer,
    malformed_call,
    may_be_replaced,
    moved_to,
    place_calls,
    replaces_cut,
    reservation_of,
    task_states,
    unknown_settlement,
    unrecorded_call,
)
from nuramesh.core.ledger import CostBasis, EventType, LedgerEvent
from nuramesh.core.models import ModelCalledPayload
from nuramesh.core.token_view import RecordedRates, TokenCall, TokenUsage
from nuramesh.stores.base import BadTimeError, EntryFilter, Store

PAGE = 500
"""Ledger entries held at once while a stream is read."""


class CostReadError(Exception):
    """A cost request that can't be answered correctly: `status`, stable `code`, a message."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        self.status, self.code, self.detail = status, code, detail
        super().__init__(detail)


def _damaged(stream: str) -> CostReadError:
    """A cost view that cannot be answered because one of the organization's runs holds a stored
    time that is not real (the value is never repeated). Only that organization is affected."""
    return CostReadError(
        409,
        "damaged_run",
        f"run {stream.removeprefix('run:')} holds a stored time that is not real; "
        "the cost views cannot be answered until it is repaired",
    )


def _refuse_damaged_heads(store: Store, org_id: str) -> None:
    """A run whose head cannot be read is not in `heads()`: it must not be left out of the
    organization's numbers silently (ND238)."""
    for stream in store.damaged_heads():
        if stream.startswith("run:") and store.run_owner(stream) == org_id:
            raise _damaged(stream)


@dataclass(frozen=True)
class RunRef:
    """One run stream to read: only entries up to `upto` (its head when the request began)."""

    run: str
    stream: str
    upto: int


def _check_times(store: Store, stream: str) -> None:
    try:
        store.check_stream_times(stream)
    except BadTimeError:
        raise _damaged(stream) from None


def read_org_runs(
    store: Store,
    org_id: str,
    *,
    start: datetime | None,
    end: datetime | None,
    as_of: datetime,
) -> list[RunRef]:
    """The run streams of one organization that can matter for `[start, end)` and `as_of`.

    A stream matters when its first entry is by `as_of` and before `end`, and its last entry is
    at or after `start`: nothing outside that span can add to a period's numbers. A candidate
    with a stored time that is not real refuses the view here, before anything is added up.
    """
    _refuse_damaged_heads(store, org_id)
    heads = store.heads()
    chosen: list[RunRef] = []
    for stream in sorted(heads):
        if not stream.startswith("run:"):
            continue
        head = heads[stream]
        if start is not None and head.at < start:
            continue
        if store.run_owner(stream) != org_id:  # another organization's run: one raw row, no time
            continue
        try:
            first = next(iter(store.read_stream(stream, limit=1)), None)
        except BadTimeError:
            raise _damaged(stream) from None
        if first is None or first.type != EventType.RUN_STARTED.value:
            continue
        if first.at > as_of or (end is not None and first.at >= end):
            continue
        _check_times(store, stream)
        chosen.append(RunRef(stream[4:], stream, head.seq))
    return chosen


def read_entries(store: Store, ref: RunRef, wanted: EntryFilter) -> Iterator[LedgerEvent]:
    """Every entry of a run that matches `wanted`, a page at a time."""
    cursor = 0
    while True:
        try:
            page = store.read_entries(ref.stream, wanted, after_seq=cursor, limit=PAGE)
        except BadTimeError:
            raise _damaged(ref.stream) from None
        yield from page
        if len(page) < PAGE:
            return
        cursor = page[-1].seq


def _filter(ref: RunRef, as_of: datetime, *types: EventType) -> EntryFilter:
    return EntryFilter(types=tuple(t.value for t in types), upto_seq=ref.upto, as_of=as_of)


def run_moves(store: Store, ref: RunRef, as_of: datetime) -> list[TaskMove]:
    """Every task move of the run by `as_of`: a call's bucket and period depend on them."""
    wanted = _filter(ref, as_of, EventType.TASK_TRANSITIONED)
    return [m for e in read_entries(store, ref, wanted) for m in (task_move(e),) if m is not None]


def run_spend_entries(
    store: Store,
    ref: RunRef,
    as_of: datetime,
    *,
    since: datetime | None = None,
    before: datetime | None = None,
    tasks: Collection[str] = (),
) -> Iterator[LedgerEvent]:
    """`core.costs.spend_entries` of one run, read in pages: the entries standing for its model
    calls whose own time is in `[since, before)`, or whose task is in `tasks` (the store may
    return more; the caller places each call).

    Ordinary calls are handed on as they are read. A cut call with a reservation, a late answer
    and a settlement can only be judged against the whole run (a late answer, or a call entry, may
    lie outside the window or on a later page), so only their reservation ids (and the few late
    answers) are kept, the run's calls are read once more to settle them, and the survivors are
    read again and handed on."""

    def windowed(kind: EventType, basis: str | None = None) -> Iterator[LedgerEvent]:
        wanted = replace(
            _filter(ref, as_of, kind),
            basis=basis,
            since=since,
            before=before,
            tasks=tuple(sorted(tasks)),
        )
        return read_entries(store, ref, wanted)

    cut: set[str] = set()  # cut calls in the window
    held: dict[str, list[LedgerEvent]] = {}  # late answers in the window, by reservation
    for event in windowed(EventType.MODEL_CALLED):
        if is_late_answer(event):
            held.setdefault(reservation_of(event), []).append(event)
        elif may_be_replaced(event):
            cut.add(reservation_of(event))
        else:
            yield event
    settled: set[str] = set()  # settlements in the window
    charged: set[str] = set()  # of them, those of unknown cost
    for event in windowed(EventType.BUDGET_SETTLED):
        settled.add(reservation_of(event))
        if unknown_settlement(event):
            charged.add(reservation_of(event))
    if not (cut or held or settled):
        return
    wanted = cut | held.keys() | settled
    called: set[str] = set()
    answered: set[str] = set()
    first_late: dict[str, LedgerEvent] = {}
    first_cut: dict[str, LedgerEvent] = {}
    for event in read_entries(store, ref, _filter(ref, as_of, EventType.MODEL_CALLED)):
        rid = reservation_of(event)
        if rid not in wanted:
            continue
        called.add(rid)
        if replaces_cut(event):
            answered.add(rid)
            if is_late_answer(event):
                first_late.setdefault(rid, event)
        else:
            first_cut.setdefault(rid, event)
    # a late answer stands where its call was first on record: the cut entry, else the charge
    # (a late answer or a cut call outside the window is judged by its reservation alone)
    elsewhere = {rid for rid in first_late if rid not in first_cut}
    first_charge: dict[str, LedgerEvent] = {}
    if elsewhere:
        every = replace(
            _filter(ref, as_of, EventType.BUDGET_SETTLED), basis=CostBasis.UNKNOWN.value
        )
        for event in read_entries(store, ref, every):
            if reservation_of(event) in elsewhere:
                first_charge.setdefault(reservation_of(event), event)
    for rid, late in first_late.items():
        place = first_cut.get(rid) or first_charge.get(rid)
        if place is None:
            if rid in held:  # no call on record before it: it stands where it is
                yield from held[rid]
            continue
        if rid in held or rid in cut or rid in charged:
            yield moved_to(late, place)
        for extra in held.get(rid, ()):  # a second late answer is an ordinary call
            if extra.seq != late.seq:
                yield extra
    for rid, events in held.items():
        if rid not in first_late:  # cannot happen: a held entry is on the run's second read
            yield from events
    if cut - answered:
        for event in windowed(EventType.MODEL_CALLED):
            if may_be_replaced(event) and reservation_of(event) not in answered:
                yield event
    uncalled = settled - called
    if uncalled:
        details: dict[str, LedgerEvent] = {}
        for event in read_entries(store, ref, _filter(ref, as_of, EventType.BUDGET_RESERVED)):
            if reservation_of(event) in uncalled:
                details[reservation_of(event)] = event
        for event in windowed(EventType.BUDGET_SETTLED):
            rid = reservation_of(event)
            if rid in uncalled:
                yield unrecorded_call(event, details.get(rid))


def run_spend_calls(
    store: Store,
    ref: RunRef,
    as_of: datetime,
    *,
    since: datetime | None = None,
    before: datetime | None = None,
    tasks: Collection[str] = (),
) -> Iterator[SpendCall]:
    """The spend calls of `run_spend_entries`."""
    for event in run_spend_entries(store, ref, as_of, since=since, before=before, tasks=tasks):
        call = spend_call(event)
        if call is not None:
            yield call


@dataclass(frozen=True)
class RunPeriod:
    """What one run adds to `[start, end)`: the tasks done in it, and its calls placed in it
    (read as they are consumed)."""

    done: tuple[datetime, ...]
    placed: Iterator[Placed]


def iter_run_periods(
    store: Store, org_id: str, *, start: datetime, end: datetime, as_of: datetime
) -> Iterator[RunPeriod]:
    """The organization's runs one at a time, each as what it adds to `[start, end)`.

    A call belongs to the period of its task's done time when that task is done, else of its own
    time (spec 3.3): so the calls of a task done in the range are read whatever their time."""
    for ref in read_org_runs(store, org_id, start=start, end=end, as_of=as_of):
        states = task_states(run_moves(store, ref, as_of), as_of)
        done = {
            task: state.done_at
            for (_, task), state in states.items()
            if state.done_at is not None and start <= state.done_at < end
        }
        calls = run_spend_calls(store, ref, as_of, since=start, before=end, tasks=done)
        yield RunPeriod(tuple(done.values()), _placed_in(calls, states, start, end, as_of))


def _placed_in(
    calls: Iterable[SpendCall],
    states: Mapping[tuple[str, str], TaskState],
    start: datetime,
    end: datetime,
    as_of: datetime,
) -> Iterator[Placed]:
    for call in calls:
        for item in place_calls((call,), states, as_of):
            if start <= item.period_time < end:
                yield item


class _Pending:
    """An ended run waiting in the heap; the one that ended last (ties: larger id) comes out
    first. Only its reference is held: its entries are read when it comes out."""

    __slots__ = ("ended", "key", "ref")

    def __init__(self, ended: datetime, ref: RunRef) -> None:
        self.ended, self.ref, self.key = ended, ref, codepoints(ref.run)

    def __lt__(self, other: "_Pending") -> bool:
        return (self.ended, self.key) > (other.ended, other.key)


def _run_end(store: Store, ref: RunRef, as_of: datetime) -> LedgerEvent | None:
    """The run's last `run.ended` entry by `as_of`, or None (a run still going)."""
    ended = None
    for entry in read_entries(store, ref, _filter(ref, as_of, EventType.RUN_ENDED)):
        ended = entry
    return ended


def iter_runs_newest_first(store: Store, org_id: str, *, as_of: datetime) -> Iterator[RunFacts]:
    """The organization's ended runs, the one that ended last first (by `run.ended` time, ties
    by run id, the larger first), read lazily.

    Streams are taken in order of their newest entry. A run's `run.ended` time can never be later
    than its newest entry (nor than `as_of`), so a run is released only once its end time is
    later than that bound for every stream not looked at yet; an entry written after `run.ended`
    (a late settle or release) or an `as_of` in the past can therefore not change the order.

    Of a run still going only its end is looked for; its calls are never read.
    """
    _refuse_damaged_heads(store, org_id)
    heads = store.heads()
    streams = sorted((s for s in heads if s.startswith("run:")), key=lambda s: (heads[s].at, s))
    waiting: list[_Pending] = []
    while streams or waiting:
        # the latest a not-yet-read run could have ended
        bound = min(heads[streams[-1]].at, as_of) if streams else None
        if waiting and (bound is None or waiting[0].ended > bound):
            yield run_facts(store, heapq.heappop(waiting).ref, as_of)
            continue
        stream = streams.pop()
        if store.run_owner(stream) != org_id:  # another organization's run: one raw row, no time
            continue
        try:
            first = next(iter(store.read_stream(stream, limit=1)), None)
        except BadTimeError:
            raise _damaged(stream) from None
        if first is None or first.type != EventType.RUN_STARTED.value:
            continue
        if first.at > as_of:
            continue
        _check_times(store, stream)
        ref = RunRef(stream[4:], stream, heads[stream].seq)
        ended = _run_end(store, ref, as_of)
        if ended is not None:  # a run still going is no history
            heapq.heappush(waiting, _Pending(ended.at, ref))


def _text(value: object) -> str:
    return value if isinstance(value, str) else UNKNOWN_ROLE


def spend_call(event: LedgerEvent) -> SpendCall | None:
    """The spend a model call entry (`spend_entries`) stands for, or None if it is no spend.

    An entry that cannot be read (a payload that is not a model call, an amount in another
    currency) is an unknown call: it is counted, never skipped and never a refusal, so the view
    that holds it is incomplete."""
    basis = str(event.cost_basis) if event.cost_basis is not None else None
    run = event.run_id or event.stream.removeprefix("run:")
    if malformed_call(event):
        payload = event.payload
        endpoint = payload.get("endpoint_id")
        return SpendCall(
            stream=event.stream,
            seq=event.seq,
            run=run,
            task=event.task_id,
            at=event.at,
            agent=_text(payload.get("agent")),
            role=None,
            provider=_text(payload.get("provider")),
            endpoint_id=endpoint if isinstance(endpoint, str) else None,
            model=_text(payload.get("model")),
            cost=None,
            cost_basis=basis,
            unreadable=True,
        )
    payload_ = ModelCalledPayload.model_validate(dict(event.payload))
    kind = call_cost_class(event.payload, amount=event.cost is not None, basis=basis)
    if kind == "none":
        return None  # nothing was spent
    cost: Decimal | None = None
    if kind == "known" and event.cost is not None:
        cost = event.cost.amount
    return SpendCall(
        stream=event.stream,
        seq=event.seq,
        run=run,
        task=event.task_id,
        at=event.at,
        agent=payload_.agent,
        role=payload_.role,
        provider=payload_.provider,
        endpoint_id=payload_.endpoint_id,
        model=payload_.model,
        cost=cost,
        cost_basis=basis,
        provisional=basis == "provisional",
        price_version_at=payload_.price_version_at,
    )


def _count(value: object) -> int | None:
    """A token count from a payload: a non-negative integer, else None."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _usage_of(raw: object) -> TokenUsage | None:
    """The `usage` block of a `model.called` payload; None when absent, null or damaged (a call
    without usage: its tokens are unknown, never zero)."""
    if not isinstance(raw, Mapping):
        return None
    counts = [
        _count(raw.get(k))
        for k in ("input_tokens", "output_tokens", "cached_input_tokens", "cache_write_tokens")
    ]
    if any(c is None for c in counts):
        return None
    inp, out, cached, write = (c for c in counts if c is not None)
    return TokenUsage(input=inp, output=out, cached=cached, write=write)


def _rate(raw: Mapping[str, object], key: str) -> Decimal | None:
    value = raw.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        rate = Decimal(str(value))
    except InvalidOperation:
        return None
    return rate if rate.is_finite() and rate >= 0 else None


def token_call(event: LedgerEvent) -> TokenCall | None:
    """A spend call with its recorded usage and rates (R1.34 Part A), or None if it is no spend.
    The rates are the ones the call was charged at (`price` block); today's price book is never
    consulted."""
    call = spend_call(event)
    if call is None:
        return None
    price = event.payload.get("price")
    rates = (
        RecordedRates(
            input=_rate(price, "input_per_million"),
            cached_input=_rate(price, "cached_input_per_million"),
            cache_write=_rate(price, "cache_write_per_million"),
        )
        if isinstance(price, Mapping)
        else None
    )
    return TokenCall(call=call, usage=_usage_of(event.payload.get("usage")), rates=rates)


def run_token_calls(
    store: Store, ref: RunRef, *, start: datetime, end: datetime, as_of: datetime
) -> Iterator[TokenCall]:
    """The run's spend calls made in `[start, end)`, with usage and rates, a page at a time."""
    for event in run_spend_entries(store, ref, as_of, since=start, before=end):
        item = token_call(event)
        if item is not None and start <= item.call.at < end:
            yield item


def task_move(event: LedgerEvent) -> TaskMove | None:
    if event.task_id is None:
        return None
    to = event.payload.get("to")
    if not isinstance(to, str):
        return None
    assignee = event.payload.get("assignee")
    return TaskMove(
        run=event.run_id or event.stream.removeprefix("run:"),
        task=event.task_id,
        seq=event.seq,
        at=event.at,
        to=to,
        closed_attempt=event.payload.get("closed_attempt") is True,
        actor=event.actor,
        assignee=assignee if isinstance(assignee, str) else None,
    )


def run_facts(store: Store, ref: RunRef, as_of: datetime) -> RunFacts:
    """What a quote needs to know about one run."""
    moves = run_moves(store, ref, as_of)
    created = read_entries(store, ref, _filter(ref, as_of, EventType.TASK_CREATED))
    tasks = {m.task for m in moves} | {e.task_id for e in created if e.task_id is not None}
    last: dict[str, TaskMove] = {}
    for move in moves:
        last[move.task] = move  # moves are in seq order
    ended = _run_end(store, ref, as_of)
    return RunFacts(
        run=ref.run,
        ended_at=ended.at if ended else None,
        aborted=bool(ended and ended.payload.get("aborted") is True),
        task_assignees=tuple(last[t].assignee if t in last else None for t in sorted(tasks)),
        all_done=bool(tasks) and all(t in last and last[t].to == "done" for t in tasks),
        calls=tuple(run_spend_calls(store, ref, as_of)),
    )

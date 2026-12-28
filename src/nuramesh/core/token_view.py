"""The token and cache view (R1.34 Part A): pure arithmetic over
facts a reader took from the ledger.

It reads nothing and writes nothing. Money is `Decimal` and every sum is exact; a ratio is
rounded once, to 6 places, half away from zero (the absolute value rounded, then the sign put
back). A price is only ever the one **recorded on the call**: the view never reprices an old
call from today's price book. Unknown stays unknown: a call whose saving cannot be known is
counted in `unknown_saving_calls`, never as zero and never guessed.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Context, Decimal, Inexact
from fractions import Fraction

from nuramesh.core.costs import SpendCall, add_exact, effective_role, money_text
from nuramesh.core.models import format_model_ref

EXACT = Context(prec=1_000, traps=[Inexact])
"""Decimal arithmetic that raises rather than rounds: a sum here is exact or it is an error."""
_MILLION = Decimal(1_000_000)
ALL = "all"


@dataclass(frozen=True)
class TokenUsage:
    """The tokens of one call, as recorded (`input_tokens` excludes the cached ones)."""

    input: int
    output: int
    cached: int
    write: int


@dataclass(frozen=True)
class RecordedRates:
    """The per-million rates a call was charged at, from its own `price` block (None: absent)."""

    input: Decimal | None
    cached_input: Decimal | None
    cache_write: Decimal | None


@dataclass(frozen=True)
class TokenCall:
    """One spend call with the usage and the recorded rates (`usage` None: no usage block;
    `rates` None: no price block, as on a `settled_late` entry)."""

    call: SpendCall
    usage: TokenUsage | None
    rates: RecordedRates | None


def round6_away(value: Fraction | Decimal) -> str:
    """A ratio rounded once to 6 places, half away from zero: `-0.0000005` is `-0.000001`."""
    exact = Fraction(value)
    micros = (abs(exact) * 1_000_000 + Fraction(1, 2)).__floor__()
    whole, frac = divmod(micros, 1_000_000)
    sign = "-" if exact < 0 and micros != 0 else ""
    return f"{sign}{whole}.{frac:06d}"


def provider_key(call: SpendCall) -> str:
    """`provider`, or `provider/endpoint id`, as the provider router names it."""
    return call.provider if call.endpoint_id is None else f"{call.provider}/{call.endpoint_id}"


def group_of(call: SpendCall, roles: Mapping[str, str], group_by: str) -> str:
    if group_by == "role":
        return effective_role(call, roles)[0]
    if group_by == "provider":
        return provider_key(call)
    if group_by == "model":
        return format_model_ref(call.provider, call.endpoint_id, call.model)
    return ALL


def known_saving(item: TokenCall) -> tuple[Decimal, Decimal] | None:
    """`(saving, write premium)` of one call, or None when it cannot be known (spec section 3)."""
    usage = item.usage
    if usage is None:
        return None
    if usage.cached == 0 and usage.write == 0:
        return Decimal(0), Decimal(0)  # nothing to discount or charge extra, whatever the price
    rates = item.rates
    if item.call.cost is None or rates is None or rates.input is None:
        return None
    saving = Decimal(0)
    premium = Decimal(0)
    if usage.cached > 0:
        if rates.cached_input is None:
            return None
        saving = EXACT.divide(
            EXACT.multiply(Decimal(usage.cached), EXACT.subtract(rates.input, rates.cached_input)),
            _MILLION,
        )
    if usage.write > 0:
        if rates.cache_write is None:
            return None
        premium = EXACT.divide(
            EXACT.multiply(Decimal(usage.write), EXACT.subtract(rates.cache_write, rates.input)),
            _MILLION,
        )
    return saving, premium


@dataclass
class _Sums:
    """One row's running sums: fixed size, whatever the number of calls added."""

    calls: int = 0
    unknown_calls: int = 0
    known: Decimal = Decimal(0)
    with_usage: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached: int = 0
    write: int = 0
    unknown_saving: int = 0
    saving: Decimal = Decimal(0)
    premium: Decimal = Decimal(0)

    def add(self, item: TokenCall) -> None:
        self.calls += 1
        if item.call.cost is None:
            self.unknown_calls += 1
        else:
            self.known = add_exact(self.known, item.call.cost)
        usage = item.usage
        if usage is not None:
            self.with_usage += 1
            self.input_tokens += usage.input
            self.output_tokens += usage.output
            self.cached += usage.cached
            self.write += usage.write
        saved = known_saving(item)
        if saved is None:
            self.unknown_saving += 1
        else:
            self.saving = add_exact(self.saving, saved[0])
            self.premium = add_exact(self.premium, saved[1])

    def row(self) -> dict[str, object]:
        net = EXACT.subtract(self.saving, self.premium)
        prompt = self.input_tokens + self.cached + self.write
        hit_rate = None if prompt == 0 else round6_away(Fraction(self.cached, prompt))
        saving_complete = self.unknown_saving == 0
        denominator = EXACT.add(self.known, net)
        share = (
            round6_away(Fraction(net) / Fraction(denominator))
            if saving_complete and self.unknown_calls == 0 and denominator != 0
            else None
        )
        return {
            "calls": self.calls,
            "unknown_calls": self.unknown_calls,
            "known_total": money_text(self.known),
            "complete": self.unknown_calls == 0,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached,
            "cache_write_tokens": self.write,
            "calls_without_usage": self.calls - self.with_usage,
            "cache_hit_rate": hit_rate,
            "cache_saving": money_text(self.saving),
            "cache_write_premium": money_text(self.premium),
            "net_cache_saving": money_text(net),
            "unknown_saving_calls": self.unknown_saving,
            "saving_complete": saving_complete,
            "cache_saving_share": share,
        }


class TokenTally:
    """The token view built one call at a time: it holds the sums per group, never the calls."""

    def __init__(self, roles: Mapping[str, str], group_by: str) -> None:
        self._roles, self._group_by = roles, group_by
        self._groups: dict[str, _Sums] = defaultdict(_Sums)

    def add(self, item: TokenCall) -> None:
        self._groups[group_of(item.call, self._roles, self._group_by)].add(item)

    def rows(self) -> list[dict[str, object]]:
        return [{"group": key, **self._groups[key].row()} for key in sorted(self._groups)]


def token_rows(
    calls: Iterable[TokenCall], roles: Mapping[str, str], group_by: str
) -> list[dict[str, object]]:
    """One row per group (`all` for `none`), in code point order of the group; a group with no
    call has no row. Each row is `{"group": key, ...}` with the fields of spec section 3."""
    tally = TokenTally(roles, group_by)
    for item in calls:
        tally.add(item)
    return tally.rows()


__all__ = [
    "ALL",
    "RecordedRates",
    "TokenCall",
    "TokenTally",
    "TokenUsage",
    "known_saving",
    "round6_away",
    "token_rows",
]

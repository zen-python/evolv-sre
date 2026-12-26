"""What a call costs, from a maintained table rather than one I wrote by hand.

The hand table said $2.50/M in and $10.00/M out for `gpt-6-luna`. The real rate is
$0.10/$0.50: 25x and 20x too high. Every cap decision built on it was wrong in the
direction that refuses cheap runs.

So `genai-prices` (pydantic) owns the rates. It carries a dated snapshot and knows the
providers, so this module never invents a number. Where the operator's invoice disagrees
with it, the invoice wins, and the override says so and carries its date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

# Where the published rates live, for the entries that come from the library rather than
# from an invoice. An override carries its own note and deliberately no URL: an invoice
# is not a web page, and inventing a link would make the provenance look stronger.
GENAI_PRICES_URL = "https://github.com/pydantic/genai-prices"

# The hand table this project shipped before `afc2602`, kept only so a plan can show the
# same worst case under both prices. Two numbers for one estimate is a review prompt:
# if they differ by an order of magnitude, someone is about to be wrong about the cost.
LEGACY: dict[str, tuple[float, float, str]] = {
    "gpt-6-luna": (2.50, 10.00, "hand table, as of 2026-03-01, replaced by afc2602"),
}


def legacy_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    """What the same tokens cost under the pre-afc2602 table, or None when unlisted."""
    entry = LEGACY.get(model)
    if entry is None:
        return None
    inp, out, _ = entry
    return (prompt_tokens * inp + completion_tokens * out) / 1_000_000


# Where an invoice disagrees with the published table, the invoice wins: it is what was
# actually charged. Each entry carries the date it was read, so it can be re-checked.
OVERRIDES: dict[str, tuple[float, float, str]] = {
    "gpt-6-luna": (0.10, 0.50, "operator invoice"),
}
# When each override was read from an invoice. A price is a fact with a date.
OVERRIDE_AS_OF: dict[str, str] = {
    "gpt-6-luna": "2026-09-22",
}


@dataclass(frozen=True)
class Rate:
    """USD per million tokens, and where the number came from."""

    input_per_m: float
    output_per_m: float
    source: str
    as_of: str = ""
    url: str = ""

    def describe(self) -> str:
        date = f", as of {self.as_of}" if self.as_of else ""
        return f"${self.input_per_m:g}/M in, ${self.output_per_m:g}/M out ({self.source}{date})"


def library_rate_for(model: str) -> Rate | None:
    """The published rate from genai-prices, bypassing any local invoice override."""
    try:
        from genai_prices import Usage, calc_price

        price = calc_price(Usage(input_tokens=1_000_000, output_tokens=1_000_000), model_ref=model)
    except Exception:
        return None
    return Rate(
        float(price.input_price), float(price.output_price), "genai-prices", url=GENAI_PRICES_URL
    )


def cap_rate(model: str) -> Rate | None:
    """The rate the pre-call cap should price against.

    When the invoice override and genai-prices differ by more than 20%, bound the run
    with the higher of the two so a wrong override cannot buy an overrun. Normal
    accounting still uses the override, which is what invoices should match.
    """
    ours = OVERRIDES.get(model)
    if ours is None:
        return rate_for(model)
    theirs = library_rate_for(model)
    rate = rate_for(model)
    if rate is None:
        return None
    if theirs is not None and divergence_warning(model):
        return Rate(
            max(ours[0], theirs.input_per_m),
            max(ours[1], theirs.output_per_m),
            rate.source,
            rate.as_of,
            rate.url,
        )
    return rate


def divergence_warning(model: str) -> str:
    """A sentence when the override and the published rate differ by more than 20%."""
    override = OVERRIDES.get(model)
    library = library_rate_for(model)
    if override is None or library is None:
        return ""
    for label, ours, theirs in (
        ("input", override[0], library.input_per_m),
        ("output", override[1], library.output_per_m),
    ):
        base = max(theirs, 1e-9)
        if abs(ours - theirs) / base > 0.20:
            return (
                f"price warning: {label} override ${ours:g}/M differs from genai-prices "
                f"${theirs:g}/M by more than 20%; pre-call caps use the higher rate"
            )
    return ""


def is_stale_override(model: str, now: datetime | None = None, checked: str | None = None) -> bool:
    """A price older than 90 days must be acknowledged before a paid run.

    The operator's `--price-checked <date>` supersedes the invoice date: it is the date
    they compared the override with the provider's current price page. Nothing sets it
    automatically.
    """
    if model not in OVERRIDES:
        return False
    as_of = datetime.strptime(checked or OVERRIDE_AS_OF.get(model, "2026-09-22"), "%Y-%m-%d")
    as_of = as_of.replace(tzinfo=UTC)
    return ((now or datetime.now(UTC)) - as_of).days > 90


def rate_for(model: str) -> Rate | None:
    """The rate for a model, or None when nothing knows it."""
    if model in OVERRIDES:
        inp, out, note = OVERRIDES[model]
        return Rate(inp, out, note, "2026-09-22", "")
    try:
        from genai_prices import Usage, calc_price

        # One million of each is the rate per million, which is how a table is read.
        price = calc_price(Usage(input_tokens=1_000_000, output_tokens=1_000_000), model_ref=model)
    except Exception:
        return None
    return Rate(
        float(price.input_price), float(price.output_price), "genai-prices", url=GENAI_PRICES_URL
    )


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    """What one call cost, or None when the model has no known rate."""
    rate = rate_for(model)
    if rate is None:
        return None
    return (prompt_tokens * rate.input_per_m + completion_tokens * rate.output_per_m) / 1_000_000

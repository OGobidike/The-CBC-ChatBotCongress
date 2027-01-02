"""A rough cost for each speech, from Anthropic's list prices.

The token counts come from the API and are exact. The dollar figure is an estimate: prices
change, and a discount is not modelled. A speech that fell back to a model with no price
listed here gets no dollar figure. A speech's cost is read from the top-level counts of its
reply: when a request falls back, the API also lists each attempt apart, and the chamber does
not read that list. The judge does (see request_cost).
"""

import math
from dataclasses import dataclass
from typing import Any

# Read from https://platform.claude.com/docs/en/about-claude/pricing on this date.
PRICES_AS_OF = "2026-12-25"


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_write: float
    cache_read: float


PRICES = {
    "claude-fable-5-2": Price(input=8.00, output=40.00, cache_write=10.00, cache_read=0.20),
    "claude-opus-5-6": Price(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20),
    "claude-opus-5-5": Price(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20),
    "claude-sonnet-5-6": Price(input=2.00, output=10.00, cache_write=2.50, cache_read=0.10),
    "claude-sonnet-5-5": Price(input=2.00, output=10.00, cache_write=2.50, cache_read=0.10),
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_write=0.125, cache_read=0.01),
    # Models a request may fall back to (see chamber.FALLBACK_TARGETS). A cache write costs
    # 1.25 times the input price, and a read a tenth of it unless the docs give another.
    "claude-fable-5-1": Price(input=10.00, output=50.00, cache_write=12.50, cache_read=0.25),
    "claude-opus-5": Price(input=5.00, output=25.00, cache_write=6.25, cache_read=0.50),
    "claude-opus-4-8": Price(input=5.00, output=25.00, cache_write=6.25, cache_read=0.50),
    "claude-sonnet-5": Price(input=2.00, output=10.00, cache_write=2.50, cache_read=0.20),
}

# Claude Haiku 5.5 costs more once one prompt holds over 100,000 tokens, cached ones included.
# A lookup by the clerk reports the sum of all it read, search after search, so there the
# dearer price can be used too early: the estimate then errs on the high side. A speech of a
# hosted sitting is such a sum as well, of the two or three requests it took.
LONG_PROMPT = 100_000
LONG_PROMPT_PRICES = {
    "claude-haiku-5-5": Price(input=0.50, output=2.50, cache_write=0.625, cache_read=0.05),
}

# An hour of a session on Claude Managed Agents in which at least one agent was running.
RUNNING_HOUR = 0.08

# One web search, on any model. Opening a page costs nothing beyond the tokens it adds.
SEARCH_PRICE = 0.01


def _count(usage: dict[str, int], name: str) -> int:
    return usage.get(name) or 0


def dollars(amount: float) -> str:
    """A sum of money for the terminal: in cents where that is exact, else to four places."""
    return f"${amount:.2f}" if round(amount, 2) == amount else f"${amount:.4f}"


def limit_to_finish(spent: float, to_come: float) -> float:
    """A --max-cost that lets the rest run: what was spent, plus the most the rest can cost as
    estimated, rounded up to the cent."""
    return math.ceil(round((spent + to_come) * 100, 6)) / 100


def estimate_cost(model: str, usage: dict[str, int], *, summed: bool = False) -> float | None:
    """The estimated cost of one reply in US dollars, or None for an unlisted model. `summed`
    says that the usage is of many short requests together, none of them a long prompt."""
    price = PRICES.get(model)
    if price is None:
        return None
    fresh = _count(usage, "input_tokens")
    written = _count(usage, "cache_creation_input_tokens")
    read = _count(usage, "cache_read_input_tokens")
    if fresh + written + read > LONG_PROMPT and not summed:
        price = LONG_PROMPT_PRICES.get(model, price)
    tokens = (
        fresh * price.input
        + _count(usage, "output_tokens") * price.output
        + written * price.cache_write
        + read * price.cache_read
    ) / 1_000_000
    return tokens + _count(usage, "web_searches") * SEARCH_PRICE


def request_cost(entry: dict[str, Any], requested: str) -> tuple[float, bool]:
    """The estimated cost of one request the judge sent, and whether any part was unpriced.

    When the reply lists its attempts apart (usage.iterations, which a fallback fills), each
    attempt is priced at the model that ran it and the top-level counts are not added again:
    they repeat the last attempt. An attempt that names no model ran on the one asked for.
    """
    attempts = entry.get("iterations") or [entry]
    spent, unpriced = 0.0, False
    for attempt in attempts:
        price = estimate_cost(attempt.get("model") or requested, attempt["usage"])
        if price is None:
            unpriced = True
        else:
            spent += price
    return spent, unpriced


def sitting_cost(speeches: list[dict[str, Any]]) -> tuple[float, int]:
    """The estimated cost of the speeches so far, and how many of them could not be priced.

    Declined and empty speeches are counted too: their tokens were spent all the same.
    """
    costs = [estimate_cost(speech["model"], speech["usage"]) for speech in speeches]
    return sum(cost for cost in costs if cost is not None), costs.count(None)


def output_ceiling(model: str, max_tokens: int) -> float | None:
    """The most the output of one reply can cost in US dollars, or None for an unlisted model.

    Thinking is billed as output and counts toward max_tokens, so this covers it. What the
    model reads is extra and is not capped by max_tokens.
    """
    price = PRICES.get(model)
    return None if price is None else max_tokens * price.output / 1_000_000


def usage_line(model: str, usage: dict[str, int]) -> str:
    """One line for the terminal: the tokens of a speech and, where known, about what it cost."""
    # The API reports input in three parts. Together they are everything Claude read.
    fresh = _count(usage, "input_tokens")
    written = _count(usage, "cache_creation_input_tokens")
    read = _count(usage, "cache_read_input_tokens")
    cache_notes = []
    if read:
        cache_notes.append(f"{read:,} read from cache")
    if written:
        cache_notes.append(f"{written:,} written to cache")
    tokens_in = f"{fresh + written + read:,} tokens in"
    if cache_notes:
        tokens_in += f" ({', '.join(cache_notes)})"
    tokens_out = f"{_count(usage, 'output_tokens'):,} out"
    # Thinking is already inside the output count. Naming it explains a large one.
    thinking = _count(usage, "thinking_tokens")
    if thinking:
        tokens_out += f" ({thinking:,} of them thinking)"
    parts = [tokens_in, tokens_out]
    cost = estimate_cost(model, usage)
    if cost is not None:
        parts.append(f"about ${cost:.4f}")
    return f"[{model}: {', '.join(parts)}]"

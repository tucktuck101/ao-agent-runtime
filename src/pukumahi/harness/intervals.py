"""How often the person said to do something, read from their own words.

A Watch checks at an interval only the person can choose (spec story 39: the Agent asks rather
than guesses), so `create_watch` accepts an interval only if `stated_intervals` finds it in what
the person wrote. This reads English, not the `1h30m` syntax of `/watch` (`durations.py`), and
only as a frequency, so "the last 5 minutes" and "in 5 minutes" are not intervals.

What is read, case-insensitively:

- `every` / `each` with a duration or one unit: "every 5 minutes", "each 30s", "every 1h30m",
  "every 1 hour and 30 minutes", "every 1.5 hours", "every five minutes", "every
  twenty-five minutes", "every half hour", "every quarter of an hour", "every two and a half
  hours", "every hour and a half", "every minute", "every other day".
- `hourly`, `daily`, `weekly`.
- "once|twice|N times a|an|per|each|every" and a unit: "once an hour", "three times a day".
- "interval of ..." and "... interval(s)": "at an interval of 5 minutes", "a 5-minute interval".
- A short answer that is only a duration, for when the person replies to the question how often:
  "10 minutes", "10m", "an hour", "about 10 minutes", "ok, 10 minutes is fine". Only filler
  words (`_FILLER`) may surround it.

Units are seconds, minutes, hours, days and weeks (`s`, `sec`, `m`, `min`, `h`, `hr`, `d`,
`w` and their plurals); numbers are digits (decimals allowed) or the words one to ninety-nine.

Not read: months and years, clock times ("at 9", "weekdays"), "every few minutes" and other
vague amounts, and agreement without the amount ("yes" to a suggested interval). In those cases
the Agent asks again.
"""

from __future__ import annotations

import re

_UNIT_SECONDS = {
    "second": 1,
    "sec": 1,
    "s": 1,
    "minute": 60,
    "min": 60,
    "m": 60,
    "hour": 3600,
    "hr": 3600,
    "h": 3600,
    "day": 86_400,
    "d": 86_400,
    "week": 604_800,
    "w": 604_800,
}
_ONES = [
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_NUMBER_WORDS = {word: float(n) for n, word in enumerate(_ONES, start=1)}
for _i, _ten in enumerate(_TENS):
    _NUMBER_WORDS[_ten] = float(20 + 10 * _i)
    for _n, _one in enumerate(_ONES[:9], start=1):
        _NUMBER_WORDS[f"{_ten} {_one}"] = float(20 + 10 * _i + _n)

_NUMBER_WORD = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)).replace(" ", r"[-\s]")
_NUMBER = rf"(?:\d+(?:\.\d+)?|{_NUMBER_WORD})"
_WORD_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)"
_UNIT = rf"(?:{_WORD_UNIT}|[smhdw])"
_END = r"(?![a-z])"  # a unit ends here; digits may follow ("1h30m")
_COUNT = rf"{_NUMBER}[\s-]*{_UNIT}{_END}"
_ARTICLE = rf"an?\s+{_WORD_UNIT}{_END}"
_PART_NAMED = re.compile(
    rf"(?:(?P<number>{_NUMBER})[\s-]*(?P<unit>{_UNIT})|an?\s+(?P<word_unit>{_WORD_UNIT})){_END}",
    re.IGNORECASE,
)

# A duration, once per pattern (its group names must not repeat within one).
_DURATION = (
    rf"(?:(?:an?\s+)?(?P<fraction>half|quarter)[\s-]+(?:of\s+)?(?:an?\s+)?"
    rf"(?P<fraction_unit>{_WORD_UNIT}){_END}"
    rf"|(?P<n_and_half>{_NUMBER})\s+and\s+a\s+half\s+(?P<n_and_half_unit>{_WORD_UNIT}){_END}"
    rf"|(?:an?\s+)?(?P<and_half_unit>{_WORD_UNIT})\s+and\s+a\s+half{_END}"
    rf"|(?P<parts>(?:{_COUNT}|{_ARTICLE})(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*){_COUNT})*))"
)
_SINGLE_UNIT = r"(?P<single>second|sec|minute|min|hour|hr|day|week)" + _END

_EVERY = re.compile(
    rf"\b(?:every|each)\s+(?P<other>other\s+)?(?:{_DURATION}|{_SINGLE_UNIT})", re.IGNORECASE
)
_ADVERB = re.compile(r"\b(?P<adverb>hourly|daily|weekly)\b", re.IGNORECASE)
_TIMES = re.compile(
    rf"\b(?:(?P<once>once|twice)|(?P<times>{_NUMBER})\s+times?)\s+(?:an?|per|each|every)\s+"
    rf"(?P<unit>{_WORD_UNIT}){_END}",
    re.IGNORECASE,
)
_INTERVAL_OF = re.compile(rf"\bintervals?\s*(?:of|is|=|:|at)?\s*{_DURATION}", re.IGNORECASE)
_DURATION_INTERVAL = re.compile(rf"\b{_DURATION}[\s-]+intervals?\b", re.IGNORECASE)
_SHORT_ANSWER = re.compile(rf"\s*{_DURATION}\s*", re.IGNORECASE)

# Words that may surround a bare duration in an answer ("ok, about 10 minutes is fine").
_FILLER = re.compile(
    r"\b(?:every|each|about|around|roughly|approximately|maybe|say|just|please|thanks|thank|"
    r"you|ok|okay|sure|yes|yeah|fine|is|it|make|do|lets|let|go|with|then|so|i|id|like|would|"
    r"check|at|to)\b",
    re.IGNORECASE,
)
_ADVERBS = {"hourly": 3600.0, "daily": 86_400.0, "weekly": 604_800.0}
_ONCE_OR_TWICE = {"once": 1.0, "twice": 2.0}
_PUNCTUATION = re.compile(r"[,.!?;:'\"()]+(?=\s|$)|'s\b|(?<=\w)'(?=\w)")


def stated_intervals(text: str) -> set[float]:
    """The intervals, in seconds, that `text` gives as how often to do something. Empty if it
    gives none."""
    found: set[float] = set()
    for pattern in (_EVERY, _INTERVAL_OF, _DURATION_INTERVAL):
        for match in pattern.finditer(text):
            seconds = _seconds(match)
            if match.groupdict().get("other"):
                seconds *= 2
            found.add(seconds)
    for match in _ADVERB.finditer(text):
        found.add(_ADVERBS[match["adverb"].lower()])
    for match in _TIMES.finditer(text):
        times = _ONCE_OR_TWICE[match["once"].lower()] if match["once"] else _number(match["times"])
        found.add(_unit_seconds(match["unit"]) / times if times else 0)
    short = _SHORT_ANSWER.fullmatch(_FILLER.sub(" ", _PUNCTUATION.sub("", text)).strip())
    if short is not None:
        found.add(_seconds(short))
    return {seconds for seconds in found if seconds > 0}


def _number(text: str) -> float:
    text = text.lower()
    if text[0].isdigit():
        return float(text)
    return _NUMBER_WORDS[re.sub(r"[-\s]+", " ", text)]


def _unit_seconds(unit: str) -> float:
    unit = unit.lower()
    if unit in _UNIT_SECONDS:
        return float(_UNIT_SECONDS[unit])
    return float(_UNIT_SECONDS[unit.rstrip("s")])


def _seconds(match: re.Match[str]) -> float:
    """Seconds in the duration `match` found (or in its single unit)."""
    groups = match.groupdict()
    if groups.get("single"):
        return _unit_seconds(groups["single"])
    if groups["fraction"]:
        fraction = 0.5 if groups["fraction"].lower() == "half" else 0.25
        return fraction * _unit_seconds(groups["fraction_unit"])
    if groups["n_and_half"]:
        return (_number(groups["n_and_half"]) + 0.5) * _unit_seconds(groups["n_and_half_unit"])
    if groups["and_half_unit"]:
        return 1.5 * _unit_seconds(groups["and_half_unit"])
    total = 0.0
    for part in _PART_NAMED.finditer(groups["parts"]):
        if part["word_unit"]:
            total += _unit_seconds(part["word_unit"])
        else:
            total += _number(part["number"]) * _unit_seconds(part["unit"])
    return total

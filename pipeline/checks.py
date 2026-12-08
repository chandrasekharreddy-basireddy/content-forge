"""Checks that do not need a model.

The critic is a model and can be talked out of its own rubric, so the numbers
in a draft are looked up in the source here, in code. A number that is not in
the source caps the score at 2 whatever the model said. It checks numbers
only: a fabricated statistic is the failure that actually damages study
material, and a number is checkable without judgement.
"""

import re

# A number as it appears in prose, with an optional magnitude suffix:
# 174.55, 2,245, 14%, 78K, 2.90M, 3 lakh.
NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?(k|m|b|crore|lakh|l)?\b", re.IGNORECASE)

SUFFIX = {
    "k": 1_000,
    "m": 1_000_000,
    "b": 1_000_000_000,
    "l": 100_000,
    "lakh": 100_000,
    "crore": 10_000_000,
}


def numbers_in(text: str) -> set[str]:
    """Every number in a piece of text, normalised so 2,245 and 2245 match."""
    return {item[0] for item in _scan(text)}


def _scan(text: str) -> list[tuple[str, float, bool, str]]:
    """(as written, value, had a magnitude suffix, raw) for every number."""
    found: list[tuple[str, float, bool, str]] = []
    for match in NUMBER.finditer(text or ""):
        raw = match.group(1)
        suffix = (match.group(2) or "").lower()
        cleaned = raw.replace(",", "").rstrip(".")
        if not cleaned:
            continue
        try:
            value = float(cleaned)
        except ValueError:
            continue
        if suffix in SUFFIX:
            value *= SUFFIX[suffix]
        found.append((cleaned, value, bool(suffix), raw))
    return found


def _appears(draft: tuple, source: list[tuple]) -> bool:
    """Is this draft number present in the source?

    Written exactly, it must appear exactly. Written in a different form -
    78,000 against 78K, 2.90M against 2,899,158.52 - it is compared by value
    with a one percent tolerance, because rounding to a magnitude is normal
    summarising rather than fabrication. The tolerance only applies above a
    thousand: for small integers one percent is noise, and a draft that says 4
    must not pass because the source says 4.04.
    """
    written, value, had_suffix, raw = draft

    for source_written, _value, _suffix, _raw in source:
        if source_written == written:
            return True

    # A list of references ("ts:143,157,169,185") reads as one huge number.
    # If every part of it is in the source then it is a list, not a figure,
    # and flagging it would fail a correct draft.
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if len(parts) > 1:
        source_parts = {item[0] for item in source}
        if all(part in source_parts for part in parts):
            return True

    # A plain number is only compared with source numbers that carried a
    # magnitude suffix, so 2006 cannot pass as 2026.
    for _written, source_value, source_had_suffix, _raw in source:
        if not had_suffix and not source_had_suffix:
            continue
        if source_value and abs(source_value - value) <= max(0.01 * value, 1):
            return True
    return False


def text_of(draft) -> str:
    """All the STRING values in a draft, flattened.

    Keys are structure, not content. So are numbers that are not prose:
    `"answer_index": 0` is a position in a list, not a claim about the world,
    and treating it as one made every quiz with a first-option answer look
    fabricated. Only strings are searched.
    """
    if isinstance(draft, dict):
        return " ".join(text_of(value) for value in draft.values())
    if isinstance(draft, list):
        return " ".join(text_of(item) for item in draft)
    return draft if isinstance(draft, str) else ""


def unsourced_numbers(draft, source: str) -> list[str]:
    """Numbers in the draft that appear nowhere in the source, in order.

    Returns the values, deduplicated, so the defect line can name them.
    """
    source_numbers = _scan(source)
    missing: list[str] = []
    for item in _scan(text_of(draft)):
        if _appears(item, source_numbers):
            continue
        if item[0] not in missing:
            missing.append(item[0])

    # Longest first: a fabricated "974.55" is more informative than "9".
    missing.sort(key=len, reverse=True)
    return missing


def defect_line(values: list[str]) -> str:
    """One readable defect naming the unsourced numbers."""
    shown = ", ".join(values[:5])
    return (
        f'"{shown}" - this number does not appear anywhere in the source document, '
        "so it is unsourced regardless of how plausible it reads"
    )


def grounding_defects(draft, source: str, existing: list[str] | None = None) -> list[str]:
    """Defect lines for unsourced numbers, skipping ones already reported.

    The critic often names the same figure itself, and a review that lists one
    problem twice reads as two problems. Values are compared as numbers, not as
    text, so a figure like 4 is not hidden by a sentence that happens to
    contain a 4.
    """
    missing = unsourced_numbers(draft, source)
    if not missing:
        return []

    reported = {item[0] for item in _scan(" ".join(existing or []))}
    fresh = [value for value in missing if value not in reported]
    return [defect_line(fresh)] if fresh else []


# The writer is asked for 120-180 words of summary, and a run once produced
# 320 words of numeric dump that the critic still passed, so the range is
# checked here rather than trusted.
SUMMARY_WORDS = (80, 220)


def length_defects(output: str, draft) -> list[str]:
    """Deterministic shape complaints that do not need a model to see."""
    if not isinstance(draft, dict):
        return []

    defects: list[str] = []

    if output == "summary":
        prose = str(draft.get("summary", ""))
        words = len(prose.split())
        bullets = draft.get("bullets")
        low, high = SUMMARY_WORDS
        # A list document legitimately needs one bullet per item, and one bullet
        # per item needs room. Judging it by the prose limit alone is what made
        # a ten-project summary "a dump".
        if isinstance(bullets, list) and len(bullets) > 7:
            high = 320
        if words > high:
            defects.append(
                f"the summary is {words} words; cut it to at most {high}. It was "
                "asked for 120-180 and anything over that is a dump rather than a "
                "summary. If the source is a list, stop walking it item by item: "
                "group the items by theme, say how many fall in each group, and "
                "leave the item-level detail to the bullets"
            )
        elif words and words < low:
            defects.append(f"the summary is {words} words, too short to be useful")

        if isinstance(bullets, list) and len(bullets) > 10:
            defects.append(
                f"there are {len(bullets)} bullets; ten is the limit even for a list"
            )

    elif output == "quiz":
        questions = draft.get("questions")
        if isinstance(questions, list):
            if len(questions) < 3:
                defects.append(
                    f"there is only {len(questions)} question; a quiz needs at "
                    "least three, and five at standard depth"
                )
            elif len(questions) > 10:
                defects.append(
                    f"there are {len(questions)} questions; eight is the deep setting"
                )

    elif output == "slides":
        slides = draft.get("slides")
        if isinstance(slides, list) and len(slides) < 3:
            defects.append(
                f"there are only {len(slides)} slides; a deck needs a title slide "
                "and at least two content slides"
            )

    elif output == "flashcards":
        cards = draft.get("cards")
        if isinstance(cards, list):
            if len(cards) > 14:
                defects.append(
                    f"there are {len(cards)} cards; cut it to eight. Twelve is the "
                    "deep setting and fourteen is the limit"
                )
            elif len(cards) < 4:
                defects.append(f"there are only {len(cards)} cards; four is the minimum")

    return defects

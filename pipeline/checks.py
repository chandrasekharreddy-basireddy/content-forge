"""Checks that do not need a model.

The critic is a model and can be talked out of its own rubric, so the numbers
in a draft are looked up in the source here, in code. A number that is not in
the source caps the score at 2 whatever the model said. It checks numbers
only: a fabricated statistic is the failure that actually damages study
material, and a number is checkable without judgement.
"""

import re

# A number as it appears in prose: 174.55, 2,245, 14%, 78K, 2.90M, 3 lakh.
# A letter suffix has to be attached ("78K"), because "5 m" is five metres and
# "10 l" is ten litres, not five million and ten lakh. Word suffixes may have
# a space.
NUMBER = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)"
    r"(\s?(?:crore|crores|lakh|lakhs))?"
    r"([kKmMbB])?"
    r"\b"
)

SUFFIX = {
    "k": 1_000,
    "m": 1_000_000,
    "b": 1_000_000_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}


def numbers_in(text: str) -> set[str]:
    """Every number in a piece of text, normalised so 2,245 and 2245 match."""
    return {item[0] for item in _scan(text)}


def _scan(text: str) -> list[tuple[str, float, bool, str]]:
    """(as written, value, had a magnitude suffix, raw) for every number."""
    found: list[tuple[str, float, bool, str]] = []
    for match in NUMBER.finditer(text or ""):
        raw = match.group(1)
        suffix = (match.group(2) or "").strip().lower() or (match.group(3) or "").lower()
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


def _appears(draft: tuple, source: list[tuple], source_compact: str = "") -> bool:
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
    # Accepting one because its fragments appear somewhere let "2,245 crore"
    # pass against a source holding "2 phases" and "245 districts", which is
    # the one failure this check exists to prevent. The list has to appear in
    # the source as written, spaces after the commas ignored.
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if len(parts) >= 3 and not had_suffix and raw in source_compact:
        return True

    # A plain number is only compared with source numbers that carried a
    # magnitude suffix, so 2006 cannot pass as 2026.
    for _written, source_value, source_had_suffix, _raw in source:
        if not had_suffix and not source_had_suffix:
            continue
        if source_value and abs(source_value - value) <= max(0.01 * value, 1):
            return True
    return False


# Number words a draft can use instead of digits. "Seven districts" when the
# source says four is the same fabrication as "7 districts", and it was never
# checked because the scan only looked at digits.
# Only words that count something: "seven districts" is a claim, while
# "Stage Three" is a label and "one of three" is prose. A first attempt checked
# every number word and flagged labels, which cost two repairs on a good deck.
NUMBER_WORDS = {
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

# Units are not figures: "crore" and "million" describe a number rather than
# being one, and flagging them would fail every Indian document.

# A quantity: the word, then a lowercase plural noun. That is what a fabricated
# figure looks like ("seven districts"), and it excludes "Stage Three" and
# "one of three".
WORD_NUMBER = re.compile(
    r"(?<![A-Za-z])(" + "|".join(NUMBER_WORDS) + r")\s+([a-z]{3,}s)\b"
)


def word_numbers_in(text: str) -> list[str]:
    """Number words used as a quantity, in order, deduplicated."""
    seen: list[str] = []
    for match in WORD_NUMBER.finditer(text or ""):
        word = match.group(1)
        if word != word.lower():  # "Four stages" at a sentence start is fine
            continue
        if word not in seen:
            seen.append(word)
    return seen


def text_of(draft, output: str | None = None) -> str:
    """All the STRING values in a draft, flattened.

    Keys are structure, not content. So are numbers that are not prose:
    `"answer_index": 0` is a position in a list, not a claim about the world,
    and treating it as one made every quiz with a first-option answer look
    fabricated. Only strings are searched.

    For a quiz, only the question, the correct option and the explanation are
    claims about the document. The three distractors are supposed to be wrong,
    so a numeric one (a date, a percentage) is not a fabrication and must not
    be grounded.
    """
    if output == "quiz" and isinstance(draft, dict):
        parts: list[str] = []
        for question in draft.get("questions") or []:
            if not isinstance(question, dict):
                continue
            parts.append(str(question.get("question", "")))
            options = question.get("options")
            index = question.get("answer_index")
            if isinstance(options, list) and isinstance(index, int) and 0 <= index < len(options):
                parts.append(str(options[index]))
            parts.append(str(question.get("explanation", "")))
        return " ".join(parts)

    if isinstance(draft, dict):
        return " ".join(text_of(value, output) for value in draft.values())
    if isinstance(draft, list):
        return " ".join(text_of(item, output) for item in draft)
    return draft if isinstance(draft, str) else ""


def unsourced_numbers(draft, source: str, output: str | None = None) -> list[str]:
    """Numbers in the draft that appear nowhere in the source, in order.

    Returns the values, deduplicated, so the defect line can name them.
    """
    source_numbers = _scan(source)
    # The same text with the spaces after commas removed, so a reference list
    # written "143,157,169" is found in a source that wrote "143, 157, 169".
    source_compact = re.sub(r",\s+", ",", source or "")
    missing: list[str] = []
    draft_text = text_of(draft, output)
    for item in _scan(draft_text):
        if _appears(item, source_numbers, source_compact):
            continue
        if item[0] not in missing:
            missing.append(item[0])

    # The same check for a figure written as a word. It is sourced when the
    # word or its digits appear, so "four" matches a source that wrote "4".
    source_lower = (source or "").lower()
    for word in word_numbers_in(draft_text):
        if word in source_lower or str(NUMBER_WORDS[word]) in source_compact:
            continue
        if word not in missing:
            missing.append(word)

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


def grounding_defects(
    draft, source: str, existing: list[str] | None = None, output: str | None = None
) -> list[str]:
    """Defect lines for unsourced numbers, skipping ones already reported.

    The critic often names the same figure itself, and a review that lists one
    problem twice reads as two problems. Values are compared as numbers, not as
    text, so a figure like 4 is not hidden by a sentence that happens to
    contain a 4.
    """
    missing = unsourced_numbers(draft, source, output)
    if not missing:
        return []

    reported = {item[0] for item in _scan(" ".join(existing or []))}
    fresh = [value for value in missing if value not in reported]
    return [defect_line(fresh)] if fresh else []


# How many items each output should have, per depth. The writer is told the
# same number, and a repair repeats it, so the two cannot disagree.
ITEM_COUNTS = {
    "quiz": {"short": 3, "standard": 5, "deep": 8},
    "flashcards": {"short": 5, "standard": 8, "deep": 12},
    "slides": {"short": 4, "standard": 6, "deep": 10},
    "report": {"short": 3, "standard": 4, "deep": 6},
}

# The key that holds the items, for the messages below.
ITEM_KEYS = {"quiz": "questions", "flashcards": "cards", "slides": "slides",
             "report": "sections"}


def expected_count(output: str, depth: str = "standard") -> int | None:
    """How many items this output should have at this depth."""
    depth = depth if depth in ("short", "standard", "deep") else "standard"
    return ITEM_COUNTS.get(output, {}).get(depth)


# The writer is asked for a different length at each depth, so the ceiling has
# to move with it. One ceiling of 220 penalised every compliant deep summary.
SUMMARY_WORDS = {"short": (60, 140), "standard": (80, 220), "deep": (140, 260)}


def length_defects(output: str, draft, depth: str = "standard") -> list[str]:
    """Deterministic shape complaints that do not need a model to see.

    A repair repeats the number the writer was given, and names the array, which
    is the phrasing the model actually follows.
    """
    if not isinstance(draft, dict):
        return []

    defects: list[str] = []

    if output == "summary":
        prose = str(draft.get("summary", ""))
        words = len(prose.split())
        bullets = draft.get("bullets")
        low, high = SUMMARY_WORDS.get(depth, SUMMARY_WORDS["standard"])
        # A list document legitimately needs one bullet per item, and one bullet
        # per item needs room. Judging it by the prose limit alone is what made
        # a ten-project summary "a dump".
        if isinstance(bullets, list) and len(bullets) > 7:
            high = 320
        if words > high:
            defects.append(
                f"the summary is {words} words; cut it to at most {high}. If the "
                "source is a list, group the items by theme instead of walking it "
                "item by item"
            )
        elif words and words < low:
            defects.append(f"the summary is {words} words, too short to be useful")

        if isinstance(bullets, list) and len(bullets) > 10:
            defects.append(
                f"there are {len(bullets)} bullets; ten is the limit even for a list"
            )

    else:
        target = expected_count(output, depth)
        key = ITEM_KEYS.get(output)
        items = draft.get(key) if key else None
        if target and isinstance(items, list):
            found = len(items)
            # The message states the range the check enforces. It used to say
            # "exactly 6" while accepting 5 to 8, so a model that produced four
            # good sections was told to produce six and the repair cost a call.
            low, high = max(3, target - 2), target + 2
            if found < low or found > high:
                defects.append(
                    f'the "{key}" array has {found} objects; this output needs '
                    f"between {low} and {high}. Reply with {target} objects in the "
                    f"{key} array."
                )

    return defects

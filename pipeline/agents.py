"""The three agents: plan, write and critique.

Each one builds messages, calls the model, parses the JSON and returns the
object. Every function takes "call" last, defaulting to llm.chat, which is
what lets the tests run the whole pipeline offline on a fake model.
"""

import json
from collections.abc import Callable

from . import checks, config, llm, schemas
from .prompts import build_messages

# A model call: (messages, **kwargs) -> (text, usage). llm.chat matches this.
Call = Callable[..., tuple[str, dict]]


class AgentError(Exception):
    """Raised when an agent cannot produce a usable object."""


# What each output needs, beyond the shared rules in prompts/write.yaml.
# This is the only place output-specific instruction text lives.
def target_line(output: str, depth: str) -> str:
    """The one instruction that fixes the size of the output.

    It names the array and the number of objects in it. "Produce exactly 8
    cards" was ignored and the model returned one; a sentence that describes
    the JSON is followed.
    """
    depth = depth if depth in ("short", "standard", "deep") else "standard"
    if output == "summary":
        words = {"short": "90-120", "standard": "140-180", "deep": "180-240"}[depth]
        bullets = {"short": 3, "standard": 5, "deep": 7}[depth]
        return (
            f"This output needs a summary of {words} words, exactly {bullets} strings "
            "in the bullets array, and exactly 5 in key_terms."
        )
    count = checks.expected_count(output, depth)
    if count is None:
        return ""
    key = checks.ITEM_KEYS[output]
    return f"This output needs exactly {count} objects in the {key} array."


OUTPUT_RULES: dict[str, str] = {
    "summary": (
        "Return {\"summary\": string, \"bullets\": [string], \"key_terms\": [string]}.\n"
        "- summary: 120-180 words of flowing prose, no bullet points inside it.\n"
        "- Choose the three or four things a reader must remember and leave the "
        "rest out. A summary that mentions every section is a table of contents, "
        "not a summary.\n"
        "- bullets: 4-7 one-line takeaways, each a full idea, not a fragment.\n"
        "- key_terms: 4-8 terms or names the reader should remember, as written "
        "in the source.\n"
        "- If the source is a LIST of more than six items: do NOT walk it item by "
        "item in the prose. Group the items by what they have in common, say how "
        "many fall in each group, and name the theme. Write 150-260 words that "
        "way. The bullets then carry the item-level detail, one per item, up to "
        "ten. A summary that reads 'Project 1 does X, Project 2 does Y' for ten "
        "items is a transcript, and the reader already has the list.\n"
        "- If the source is a table, treat each row as one item and say what the "
        "columns are."
    ),
    "quiz": (
        "Return {\"questions\": [{\"question\": string, \"options\": [4 strings], "
        "\"answer_index\": integer 0-3, \"explanation\": string}]}.\n"
        "- Write 5 questions at standard depth, 3 at short, 8 at deep.\n"
        "- Exactly 4 options per question. Exactly one is correct.\n"
        "- answer_index is the 0-based position of the correct option.\n"
        "- Every question must be answerable from the source alone.\n"
        "- No question may have 'all of the above' or 'none of the above'.\n"
        "- explanation: one sentence saying why the answer is right."
    ),
    "flashcards": (
        "Return {\"cards\": [{\"front\": string, \"back\": string}]}.\n"
        "- Write 8 cards at standard depth, 5 at short, 12 at deep.\n"
        "- front is a question or a term; back is the answer, 25 words at most.\n"
        "- One idea per card. No card may be a copy of another."
    ),
    "report": (
        "Return {\"title\": string, \"sections\": [{\"heading\": string, "
        "\"body\": string}]}.\n"
        "- 4 sections at standard depth, 3 at short, 6 at deep.\n"
        "- Each body is 100-180 words of prose. No bullet lists inside a body.\n"
        "- Use headings the source actually supports: Background, Findings, "
        "Implications, Limitations - skip any the source cannot fill."
    ),
    "slides": (
        "Return {\"slides\": [{\"title\": string, \"bullets\": [string], "
        "\"notes\": string}]}.\n"
        "- 6 slides at standard depth, 4 at short, 10 at deep.\n"
        "- 3-5 bullets per slide, each 12 words at most.\n"
        "- notes: 2-3 sentences of speaker notes for that slide.\n"
        "- The first slide is a title slide: title only, one bullet naming the "
        "source."
    ),
}

# How much source the critic sees. It must be at least what the writer saw, or
# the critic flags real content as invented: with a 6,000-character cut on an
# 8,462-character document, the writer's last paragraph looked fabricated and
# the critic correctly - but wrongly - called it a hallucination. The writer's
# context is capped at 7,000 characters, so 12,000 leaves headroom.
SOURCE_LIMIT = 12_000

# The draft limit must be generous: a ten-question quiz with explanations ran to
# about 8,000 characters and was cut off mid-object, so the critic saw an
# unfinished JSON and reported "the draft only contains one question". It then
# failed a valid quiz for two repair rounds. 24,000 characters is still nothing
# against a 128k-token context.
# How much of a rejected draft goes back into the repair prompt. Sending
# 24,000 characters plus the source is what made a model answer "...".
DRAFT_LIMIT = 4_000

# The plan is not a user-facing output, so its schema lives here rather than
# in schemas.py.
PLAN_SCHEMA = {
    "name": "plan",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "outputs": {"type": "array", "items": {"type": "string"}},
            "depth": {"type": "string"},
            "reason": {"type": "string"},
        },
        "required": ["outputs", "depth", "reason"],
        "additionalProperties": False,
    },
}

CRITIQUE_SCHEMA = {
    "name": "critique",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "score": {"type": "integer"},
            "verdict": {"type": "string"},
            # Structured, because a bare string list invites the model to write
            # down the checks it performed and passed. A quote plus a problem
            # has no room for "this is correct, but".
            "defects": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "quote": {"type": "string"},
                        "problem": {"type": "string"},
                    },
                    "required": ["quote", "problem"],
                    "additionalProperties": False,
                },
            },
            "reason": {"type": "string"},
        },
        "required": ["score", "verdict", "defects", "reason"],
        "additionalProperties": False,
    },
}

FACT_SCHEMA = {
    "name": "facts",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "facts": {"type": "array", "items": {"type": "string"}},
            "numbers": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["facts", "numbers"],
        "additionalProperties": False,
    },
}

DEPTHS = ("short", "standard", "deep")


def extract(chunk: str, part: int, parts: int, call: Call = llm.chat) -> tuple[dict, dict]:
    """Pull the load-bearing facts out of one chunk. Returns (facts, usage).

    This is the "map" half of map-reduce. A long document cannot go into one
    prompt, so each chunk is reduced to its facts first, and the writers work
    from the facts rather than from the raw text. Fewer tokens, and every
    output is anchored to the same evidence.
    """
    messages = build_messages("extract", part=part, parts=parts, chunk=chunk)
    text, usage = call(messages, model="fast", json_schema=FACT_SCHEMA)

    try:
        result = llm.parse_json(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise AgentError(f"extractor returned invalid JSON: {exc}") from exc

    facts = result.get("facts")
    numbers = result.get("numbers")
    return {
        "facts": [str(f) for f in facts] if isinstance(facts, list) else [],
        "numbers": [str(n) for n in numbers] if isinstance(numbers, list) else [],
    }, usage


def plan(
    doc_name: str,
    chunks: list[str],
    allowed: list[str],
    facts: list[str] | None = None,
    call: Call = llm.chat,
) -> tuple[dict, dict]:
    """Ask the planner what to build. Returns (plan, usage).

    The plan is advisory, not authoritative: whatever the model says is
    filtered against the allowed list, and a failure falls back to a sane
    default rather than stopping the run.
    """
    # Enough to see the shape of the document, not just its first paragraph: a
    # 361-word list of ten projects was judged from a 1,500-character window and
    # the planner reported "five projects". Short documents are passed whole.
    preview = "\n\n".join(chunks)[:2500]
    structure = describe_structure(chunks)

    facts = facts or []
    messages = build_messages(
        "plan",
        allowed=", ".join(allowed),
        doc_name=doc_name,
        words=sum(len(c.split()) for c in chunks),
        chunks=len(chunks),
        structure=structure,
        preview=preview,
        fact_count=len(facts),
        # The planner ran after extraction all along but never saw the result,
        # so it planned from the opening of the document only.
        facts="\n".join(f"- {fact}" for fact in facts[:25]) or "- none",
    )

    text, usage = call(messages, model="fast", json_schema=PLAN_SCHEMA)
    try:
        result = llm.parse_json(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise AgentError(f"planner did not return JSON: {exc}") from exc

    outputs = list(dict.fromkeys(o for o in result.get("outputs", []) if o in allowed))
    depth = result.get("depth") if result.get("depth") in DEPTHS else "standard"

    if not outputs:
        outputs = list(allowed)

    return {
        "outputs": outputs,
        "depth": depth,
        "reason": str(result.get("reason", "")).strip() or "planned by the model",
    }, usage


def write(
    output: str,
    chunk: str,
    depth: str = "standard",
    feedback: str = "",
    previous_draft: dict | None = None,
    call: Call = llm.chat,
) -> tuple[dict, dict]:
    """Draft one output from one chunk. Returns (object, usage).

    "feedback" carries the critic's defects back in on a repair pass. Each call
    is stateless, so the rejected draft goes with them: without it a repair is
    a blind rewrite that loses the parts that were already right.
    """
    if output not in OUTPUT_RULES:
        raise AgentError(f"no writing rules for output '{output}'")

    feedback_block = ""
    if feedback:
        prior = ""
        if previous_draft is not None:
            prior = (
                "\nThe draft that was rejected:\n"
                + json.dumps(previous_draft, ensure_ascii=False, indent=2)[:DRAFT_LIMIT]
            )
        feedback_block = (
            "A previous draft was rejected. Fix exactly these defects, keep "
            f"everything that was already correct, and change nothing else.{prior}"
            f"\nDefects:\n{feedback}"
        )

    messages = build_messages(
        "write",
        output=output,
        rules=OUTPUT_RULES[output],
        depth=depth,
        target=target_line(output, depth),
        feedback=feedback_block,
        chunk=chunk,
    )

    text, usage = call(
        messages,
        model=schemas.spec(output)["model"],
        json_schema=schemas.json_schema(output),
    )

    try:
        result = llm.parse_json(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise AgentError(f"writer returned invalid JSON: {exc}") from exc

    return result, usage


def critique(
    output: str,
    draft: dict,
    source: str,
    depth: str = "standard",
    grounding: str | None = None,
    call: Call = llm.chat,
) -> tuple[dict, dict]:
    """Score a draft against its source. Returns (critique, usage).

    "source" is what the critic reads, which is capped so the prompt fits.
    "grounding" is the full document for the number check: a fact from the end
    of a long document must not look invented just because the critic's copy
    was cut off.
    """
    corpus = grounding if grounding is not None else source
    messages = build_messages(
        "critique",
        output=output,
        source=source[:SOURCE_LIMIT],
        draft=json.dumps(draft, ensure_ascii=False, indent=2)[:DRAFT_LIMIT],
    )

    text, usage = call(messages, model="critic", json_schema=CRITIQUE_SCHEMA)
    try:
        result = llm.parse_json(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise AgentError(f"critic did not return JSON: {exc}") from exc

    score = result.get("score")
    if not isinstance(score, int) or isinstance(score, bool):
        raise AgentError(f"critic returned a non-integer score: {score!r}")

    defects = _read_defects(result.get("defects"))
    score = max(1, min(5, score))
    verdict = str(result.get("verdict", "revise"))

    # A number the source does not contain is checkable without judgement, so
    # check it here rather than trusting the critic's score.
    if config.GROUNDING_CHECK:
        shape = checks.length_defects(output, draft, depth)
        if shape:
            defects = shape + defects
            if score > 3:
                score = 3
            verdict = "revise"

        missing = checks.unsourced_numbers(draft, corpus, output)
        if missing:
            defects = checks.grounding_defects(
                draft, corpus, existing=defects, output=output
            ) + defects
            if score > 2:
                score = 2
            verdict = "revise"

    return {
        "score": score,
        "verdict": verdict,
        "defects": defects,
        "reason": str(result.get("reason", "")).strip(),
    }, usage


def _read_defects(raw) -> list[str]:
    """Flatten the critic's defects into readable lines.

    The schema asks for {"quote", "problem"} objects, but a plain string is
    accepted too, because a test fake may use the older shape.
    """
    if not isinstance(raw, list):
        return [str(raw)] if raw else []

    lines: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            quote = str(item.get("quote", "")).strip().strip('"')
            problem = str(item.get("problem", "")).strip()
            if problem:
                lines.append(f'"{quote}" - {problem}' if quote else problem)
        elif str(item).strip():
            lines.append(str(item))
    return lines


def describe_structure(chunks: list[str]) -> str:
    """A one-line guess at what kind of document this is."""
    text = "\n".join(chunks)
    lower = text.lower()

    signals = {
        "numbered sections": text.count("\n1.") + text.count("\n2."),
        "page markers": lower.count("[page "),
        "table rows": text.count(" | "),
        "percentages": text.count("%"),
    }
    present = [name for name, count in signals.items() if count > 0]

    if not present:
        return "plain prose, no headings or tables detected"
    return "contains " + ", ".join(present)

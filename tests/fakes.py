"""A fake model, so the whole pipeline can be tested without an API key.

It reads the messages it is given and returns a plausible reply for that
agent. It is not trying to be clever - it is trying to be deterministic, so a
test that passes today passes tomorrow and on the examiner's laptop.

This file is also the honest answer to "how do you know the critic loop works
if you have no key?" - you run it against this.
"""

import json
import re


class FakeModel:
    """A stand-in for llm.chat with the same signature."""

    def __init__(
        self,
        scores: list[int] | None = None,
        fail_outputs: tuple = (),
        mode: str = "normal",
    ):
        """
        scores         the critic's scores, handed out in order. Default
                       [3, 5] - reject once, then accept, which is exactly
                       the behaviour the loop is meant to show.
        fail_outputs   output names whose writer should raise, to prove that
                       one bad output does not kill the run.
        mode           "normal", "invalid_json" (the writer returns prose, so
                       the AgentError path runs), or "schema_invalid" (the
                       writer returns a well-formed JSON object of the wrong
                       shape, so the validator rejects it).
        """
        self.scores = list(scores or [3, 5])
        self.fail_outputs = fail_outputs
        self.mode = mode
        self.calls: list[dict] = []
        self.last_user = ""

    def __call__(self, messages, model=None, json_schema=None, **kwargs):
        system = messages[0]["content"]
        user = messages[-1]["content"]
        self.last_user = user
        self.calls.append({"model": model, "system": system[:60], "user": user[:120]})

        # Only the document counts: the instructions above it also contain
        # numbers ("140-180 words", "exactly 5 strings").
        document = user.split('"""')[-2] if '"""' in user else user
        numbers = _numbers_in(document)

        if "You extract evidence" in system:
            return json.dumps(
                {
                    "facts": [
                        "The document has three parts.",
                        "Cost fell in the second half of the year.",
                        "The team shipped a working prototype.",
                    ],
                    "numbers": numbers[:2],
                }
            ), _usage(model, 400, 90)

        if "You are the planner" in system:
            return json.dumps(
                {
                    "outputs": ["summary", "quiz", "flashcards"],
                    "depth": "standard",
                    "reason": "A short factual document supports study material.",
                }
            ), _usage(model, 500, 60)

        if "You are an evaluator" in system:
            return json.dumps(
                {
                    "faithfulness": 4,
                    "coverage": 3,
                    "concision": 5,
                    "reason": "Covers the main points without inventing anything.",
                }
            ), _usage(model, 700, 60)

        if "You are the critic" in system:
            score = self.scores.pop(0) if self.scores else 5
            verdict = "pass" if score >= 4 else "revise"
            defects = (
                []
                if verdict == "pass"
                else ["the second bullet restates the first", "one claim is unsupported"]
            )
            return json.dumps(
                {"score": score, "verdict": verdict, "defects": defects, "reason": "ok"}
            ), _usage(model, 600, 70)

        if "You are the writer" in system:
            output = _output_type(user)
            if output in self.fail_outputs:
                raise RuntimeError(f"writer exploded on {output}")
            if self.mode == "invalid_json":
                return "I cannot help with that.", _usage(model, 800, 20)
            if self.mode == "schema_invalid":
                return json.dumps({"summary": "too short to be valid"}), _usage(model, 800, 20)
            return json.dumps(_object_for(output, numbers)), _usage(model, 800, 300)

        return json.dumps({"note": "unrecognised prompt"}), _usage(model, 10, 5)


def _output_type(user: str) -> str:
    """The writer prompt states the output type on its own line."""
    for line in user.splitlines():
        if line.startswith("Output type:"):
            return line.split(":", 1)[1].strip()
    return "summary"


def _numbers_in(text: str) -> list[str]:
    """The first few distinct numbers in the source, for the fake to quote.

    A real model quotes the document, so the fake does too: otherwise every
    run against the fake fails the number check for the wrong reason.
    """
    found: list[str] = []
    for match in re.finditer(r"\d[\d,]*(?:\.\d+)?", text or ""):
        value = match.group(0).replace(",", "").rstrip(".")
        if value and value not in found:
            found.append(value)
        if len(found) == 3:
            break
    return found


def _pick(numbers: list[str], index: int, fallback: str) -> str:
    return numbers[index] if len(numbers) > index else fallback


def _object_for(output: str, numbers: list[str] | None = None) -> dict:
    """A valid object for each output type.

    It has to satisfy the same checks a real reply does - the counts, the word
    range and the numbers - or the runner tests would fail on the fake rather
    than on the pipeline.
    """
    numbers = numbers or []
    first = _pick(numbers, 0, "four")
    second = _pick(numbers, 1, "")   # a year only if the document has one
    third = _pick(numbers, 2, "two")
    in_year = f" {second}" if second else " that year"
    the_year = second or "not stated"
    summary_text = (
        f"The document describes a pilot programme that ran across {first} districts "
        f"between January and December{in_year}. Cost per learner fell by {third}% in "
        "the second half of the year, mainly because two vendors were consolidated "
        "into one. The team reports the result honestly, including the parts that "
        "did not work, and it sets out what it would measure next. The document is "
        "organised in three parts: what was tried, what happened, and what it "
        "means. It closes by naming the two figures that matter more than the rest, "
        "cost per learner and the number of districts served, and by saying that "
        "both should be measured again next year before any wider rollout is "
        "attempted."
    )
    if output == "summary":
        return {
            "summary": summary_text,
            "bullets": [
                f"The pilot ran across {first} districts in{in_year}.",
                f"Cost per learner fell by {third}% in the second half of the year.",
                "Two vendors were consolidated into one.",
                "The team reported the parts that did not work.",
                "Cost per learner and districts served are the two figures to watch.",
            ],
            "key_terms": ["pilot programme", "cost per learner", "districts", "vendors",
                          "rollout"],
        }
    if output == "quiz":
        questions = [
            ("By how much did cost per learner fall?",
             [f"{third}%", "41%", "4%", "0%"],
             f"The document states a {third}% fall in the second half of the year."),
            ("In how many districts did the pilot run?",
             [f"{first}", "Two", "Six", "One"],
             f"The pilot ran across {first} districts."),
            ("In which year did the pilot run?",
             [the_year, "2019", "2021", "2023"],
             f"The document gives January to December{in_year}."),
            ("Why did cost fall?", ["Two vendors were consolidated into one",
                                    "The pilot was cancelled", "Staff were reduced",
                                    "Prices were raised"],
             "The fall is attributed to consolidating two vendors into one."),
            ("What does the document say should happen next?",
             ["Measure both figures again before a wider rollout",
              "Roll out to every district now", "Stop the programme",
              "Change the vendor again"],
             "It says both figures should be measured again before a wider rollout."),
        ]
        return {
            "questions": [
                {"question": q, "options": o, "answer_index": 0, "explanation": e}
                for q, o, e in questions
            ]
        }
    if output == "flashcards":
        pairs = [
            ("How much did cost per learner fall?",
             f"By {third}% in the second half of the year."),
            ("How many districts did the pilot cover?", f"{first} districts."),
            ("What happened to the vendors?", "Two were consolidated into one."),
            ("When did the pilot run?", f"Between January and December{in_year}."),
            ("What did the team report honestly?", "The parts that did not work."),
            ("What are the two figures to watch?", "Cost per learner and districts served."),
            ("What should happen before a wider rollout?",
             "Both figures should be measured again."),
            ("How is the document organised?", "What was tried, what happened, what it means."),
        ]
        return {"cards": [{"front": f, "back": b} for f, b in pairs]}
    if output == "report":
        return {
            "title": "Findings",
            "sections": [
                {"heading": "Background",
                 "body": f"The pilot programme ran across {first} districts between "
                         f"January and December{in_year}, and the document sets out what "
                         "was tried."},
                {"heading": "Findings",
                 "body": f"Cost per learner fell by {third}% in the second half of the "
                         "year, mainly because two vendors were consolidated into one."},
                {"heading": "Implications",
                 "body": "The two figures that matter are cost per learner and the number "
                         "of districts served, and both should be watched."},
                {"heading": "Limitations",
                 "body": "The document reports the parts that did not work, and it says "
                         "the result should be measured again before a wider rollout."},
            ],
        }
    if output == "slides":
        titles = ["Pilot programme", "What was tried", "What happened", "The cost fall",
                  "What it means", "Next"]
        return {
            "slides": [
                {"title": titles[0], "bullets": [f"{first} districts,{in_year}"],
                 "notes": "Open with the scope."},
                {"title": titles[1], "bullets": ["Demand and supply estimated",
                                                 "Two vendors consolidated"],
                 "notes": "The method."},
                {"title": titles[2], "bullets": [f"Cost per learner fell {third}%",
                                                 "Both figures reported"],
                 "notes": "The result."},
                {"title": titles[3], "bullets": ["Fall in the second half of the year",
                                                 "Two vendors became one"],
                 "notes": "The cause."},
                {"title": titles[4], "bullets": ["Cost per learner", "Districts served"],
                 "notes": "The two figures to watch."},
                {"title": titles[5], "bullets": ["Measure again before a wider rollout"],
                 "notes": "Close on the next step."},
            ]
        }
    return {"note": "no fake for this output"}


def _usage(model: str | None, prompt_tokens: int, completion_tokens: int) -> dict:
    """The same usage shape llm.chat returns."""
    return {
        "model": model or "fake",
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cost_inr": round(prompt_tokens / 1_000_000 * 10 + completion_tokens / 1_000_000 * 25, 6),
    }


class FakeTranslator:
    """Stands in for llm.translate: marks the text so a test can see it ran."""

    def __init__(self):
        self.calls: list[dict] = []

    def __call__(self, text, target_language="hi-IN", **kwargs):
        self.calls.append({"chars": len(text), "target": target_language})
        return f"[{target_language}] {text}"

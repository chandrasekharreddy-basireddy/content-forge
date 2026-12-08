"""The agentic workflow.

    chunks -> facts -> plan -> write -> critique -> repair

Each output is produced on its own and fails on its own, so one bad quiz does
not lose the summary that already worked.
"""

import hashlib
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from . import agents, config, ingest, llm, schemas, store

MAX_CONTEXT_CHARS = 7000  # what the writers actually see
MAX_EVIDENCE_CHARS = 12000  # what the critic checks the numbers against
MIN_SOURCE_CHARS = 2500  # the writer always sees this much raw text


def run(
    doc_name: str,
    text: str,
    outputs: list[str] | None = None,
    depth: str | None = None,
    translate_to: str | None = None,
    call=llm.chat,
    translate_fn=llm.translate,
    on_event=None,
) -> dict:
    """Transform one document into content. Returns the run record as a dict.

    outputs      force a list, skipping the planner (used by tests and the CLI)
    translate_to add a translation of the summary into this language code
    call         the model function; swap it for a fake in tests
    on_event     optional callback, called with {"step","message"} for the UI
    """
    started = time.perf_counter()
    deadline = started + config.RUN_TIMEOUT_S
    run_id = uuid.uuid4().hex[:12]
    trace: list[dict] = []
    usage_total = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cost_inr": 0.0,
        "calls": 0,
    }

    def over_budget() -> bool:
        """True when this run has spent its allowance of money or calls."""
        limit = config.RUN_COST_LIMIT_INR
        if limit and usage_total["cost_inr"] >= limit:
            return True
        calls = config.MAX_RUN_CALLS
        return bool(calls) and usage_total["calls"] >= calls

    def emit(step: str, message: str) -> None:
        """Report progress to the caller, if anyone is listening."""
        if on_event:
            on_event({"step": step, "message": message})

    def record(step: str, model: str, ms: int, usage: dict, note: str) -> None:
        """Append one row to the trace and add its tokens to the total."""
        usage_total["prompt_tokens"] += usage.get("prompt_tokens", 0)
        usage_total["completion_tokens"] += usage.get("completion_tokens", 0)
        usage_total["cost_inr"] = round(
            usage_total["cost_inr"] + usage.get("cost_inr", 0.0), 6
        )
        # A row with no usage is a step that did not call the API (a skipped
        # plan, a failed extract), so it must not count as a call.
        if usage:
            usage_total["calls"] += 1
        trace.append(
            {
                "step": step,
                "model": usage.get("model", model),
                "ms": ms,
                "tokens_in": usage.get("prompt_tokens", 0),
                "tokens_out": usage.get("completion_tokens", 0),
                "note": note,
            }
        )

    # --- Step 1: split the document ---------------------------------------
    emit("chunk", "Splitting the document")
    chunks = ingest.chunk_text(text)
    if not chunks:
        raise ValueError("there is no text to work with")
    words = ingest.word_count(text)
    record("chunk", "-", 0, {}, f"{len(chunks)} chunks, {words} words")

    # --- Step 2: reduce the document to facts (the map half) ---------------
    # Groups of chunks, not one call per chunk: a short document then costs one
    # call instead of twenty, which matters on a free tier's rate limit.
    groups = group_chunks(chunks)
    facts: list[str] = []
    numbers: list[str] = []
    keys = [_cache_key(group) for group in groups]
    cached = [store.cache_get(key) if config.CACHE_FACTS else None for key in keys]

    def read_group(index: int):
        """One extraction call. A worker never touches the UI or the trace."""
        started_at = time.perf_counter()
        try:
            result, usage = agents.extract(groups[index], index + 1, len(groups), call=call)
            return index, result, usage, _ms(started_at), None
        except Exception as exc:  # noqa: BLE001 - one group must not end the run
            return index, None, {}, _ms(started_at), exc

    pending = [index for index, hit in enumerate(cached) if hit is None]
    if pending:
        emit("extract", f"Reading {len(groups)} part(s) of the document")
    outcomes: dict[int, tuple] = {}
    if len(pending) > 1 and config.EXTRACT_WORKERS > 1:
        # The groups are independent, so they go out together. Recording and
        # emitting happen below, in order, on the main thread.
        with ThreadPoolExecutor(
            max_workers=min(config.EXTRACT_WORKERS, len(pending))
        ) as pool:
            for outcome in pool.map(read_group, pending):
                outcomes[outcome[0]] = outcome
    else:
        for index in pending:
            outcomes[index] = read_group(index)

    for index in range(len(groups)):
        step = f"extract {index + 1}/{len(groups)}"
        hit = cached[index]
        if hit is not None:
            facts.extend(hit["facts"])
            numbers.extend(hit["numbers"])
            record(step, "-", 0, {}, f"{len(hit['facts'])} facts, cached")
            continue

        _index, result, usage, ms, error = outcomes[index]
        if error is not None:
            # Losing one group's facts is survivable; losing the run is not.
            record(step, "fast", ms, {}, f"skipped: {error}")
            continue

        # Record this call before deciding to retry: its tokens were spent
        # whether or not the retry replaces the result.
        record(step, "fast", ms, usage, f"{len(result['facts'])} facts")

        # An empty fact set usually means the extractor gave up, not that the
        # document is empty. Try once more before accepting it.
        if not result["facts"]:
            retry_started = time.perf_counter()
            try:
                retry, retry_usage = agents.extract(
                    groups[index], index + 1, len(groups), call=call
                )
                record(
                    f"{step} retry",
                    "fast",
                    _ms(retry_started),
                    retry_usage,
                    f"empty first time, {len(retry['facts'])} facts on retry",
                )
                if retry["facts"]:
                    result = retry
            except Exception as exc:  # noqa: BLE001
                record(f"{step} retry", "fast", _ms(retry_started), {}, f"retry failed: {exc}")

        facts.extend(result["facts"])
        numbers.extend(result["numbers"])
        if config.CACHE_FACTS and result["facts"]:
            store.cache_put(keys[index], result["facts"], result["numbers"])

    degraded = not facts
    if degraded:
        # Say so rather than quietly writing from raw text: everything
        # downstream is weaker without facts.
        emit("extract", "No facts came back; writing from the raw text")
        record("extract", "-", 0, {}, "no facts extracted, run degraded")

    context = build_context(chunks, facts, numbers)
    # The critic checks the draft's numbers against the document itself, not
    # against the extractor's facts: otherwise an invented figure in the facts
    # would count as sourced.
    evidence = sample_text(chunks, MAX_EVIDENCE_CHARS)
    full_text = "\n\n".join(chunks)  # for the number check, never truncated

    # --- Step 3: plan ------------------------------------------------------
    emit("plan", "Planning the outputs")
    step_started = time.perf_counter()
    allowed = outputs or list(config.DEFAULT_OUTPUTS)
    if outputs:
        plan = {
            "outputs": outputs,
            "depth": depth or "standard",
            "reason": "outputs were chosen by the caller",
        }
        record("plan", "-", 0, {}, "skipped, outputs were given")
    else:
        try:
            plan, usage = agents.plan(doc_name, chunks, allowed, facts=facts, call=call)
            plan["depth"] = depth or plan["depth"]
            record("plan", "fast", _ms(step_started), usage, plan["reason"][:120])
        except Exception as exc:  # noqa: BLE001 - a bad step must not end the run
            plan = {
                "outputs": allowed,
                "depth": depth or "standard",
                "reason": f"planner unavailable, producing all outputs ({exc})",
            }
            record("plan", "fast", _ms(step_started), {}, "fallback: all outputs")

    # --- Step 4: write, critique, repair - once per output -----------------
    results: dict[str, dict] = {}
    for output in plan["outputs"]:
        if time.perf_counter() > deadline or over_budget():
            # Better a partial run than a page that never comes back, or a bill
            # nobody expected.
            reason = "time limit" if time.perf_counter() > deadline else "cost limit"
            if over_budget() and usage_total["calls"] >= config.MAX_RUN_CALLS:
                reason = "call limit"
            results[output] = _failed(output, f"the run reached its {reason} before this output")
            record("stopped", "-", 0, {}, f"{reason} reached before {output}")
            continue
        emit(output, f"Writing the {output}")
        results[output] = _produce(
            output=output,
            context=context,
            evidence=evidence,
            full_text=full_text,
            depth=plan["depth"],
            deadline=deadline,
            over_budget=over_budget,
            call=call,
            record=record,
            emit=emit,
        )

    # --- Step 5: translation, if asked for --------------------------------
    translation = None
    if translate_to and over_budget():
        record("translate", "-", 0, {}, "skipped, the run reached its cost limit")
    elif translate_to:
        emit("translate", f"Translating into {translate_to}")
        step_started = time.perf_counter()
        source_text = _translation_source(results, text)
        try:
            translated = translate_fn(source_text, target_language=translate_to)
            ok, problems = schemas.validate(
                "translation", {"language": translate_to, "text": translated}
            )
            translation = {
                "language": translate_to,
                "text": translated,
                "status": "ok" if ok else "failed",
                "error": None if ok else "; ".join(problems),
            }
            record(
                "translate",
                config.TRANSLATE_MODEL,
                _ms(step_started),
                {
                    "cost_inr": config.cost_translate_inr(len(source_text)),
                    "characters": len(source_text),
                },
                f"{len(translated)} characters",
            )
        except Exception as exc:  # noqa: BLE001 - never kill a run
            translation = {
                "language": translate_to,
                "text": "",
                "status": "failed",
                "error": str(exc),
            }
            record("translate", config.TRANSLATE_MODEL, _ms(step_started), {}, f"failed: {exc}")

    # --- Step 6: package ---------------------------------------------------
    # Judge the run on what the user can actually use, not on the critic's
    # opinion: a draft that shipped flagged is still a draft they can read.
    produced = [name for name, r in results.items() if r["object"] is not None]
    clean = [name for name, r in results.items() if r["status"] == "ok"]
    if not produced:
        status = "failed"
    elif len(clean) != len(results) or (translation and translation["status"] != "ok"):
        status = "partial"
    else:
        status = "ok"

    writer_models = {config.MODELS.get(schemas.spec(name)["model"], "") for name in results}
    run_record = {
        "id": run_id,
        "degraded": degraded,
        "critic_shares_model": config.MODEL_CRITIC in writer_models,
        "doc_name": doc_name,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "words": words,
        "chunks": len(chunks),
        "plan": plan,
        "outputs": results,
        "translation": translation,
        "trace": trace,
        "usage": {
            "prompt_tokens": usage_total["prompt_tokens"],
            "completion_tokens": usage_total["completion_tokens"],
            "cost_inr": usage_total["cost_inr"],
            "calls": usage_total["calls"],
        },
        "duration_ms": _ms(started),
        "status": status,
    }

    emit("done", f"Finished with status: {status}")
    return run_record


def _produce(
    output: str,
    context: str,
    evidence: str,
    full_text: str,
    depth: str,
    call,
    record,
    emit,
    deadline: float | None = None,
    over_budget=None,
) -> dict:
    """Write one output, then let the critic send it back until it passes.

    Returns {"object", "score", "defects", "rounds", "status", "error"}.
    """
    step_started = time.perf_counter()
    rounds = 0
    feedback = ""
    best: dict | None = None
    best_score = 0
    best_defects: list[str] = []
    defects: list[str] = []
    # The retry after a broken reply asks for a shorter output, and the critic
    # has to judge it at that depth or it flags the missing items.
    active_depth = depth

    def draft_once(depth_used: str, feedback_text: str, previous: dict | None = None):
        return agents.write(
            output=output,
            chunk=context,
            depth=depth_used,
            feedback=feedback_text,
            previous_draft=previous,
            call=call,
        )

    try:
        draft, usage = draft_once(active_depth, "")
        record(output, schemas.spec(output)["model"], _ms(step_started), usage, "first draft")
    except Exception as exc:  # noqa: BLE001 - a bad step must not end the run
        # A malformed reply is usually a reply that was too long to finish.
        # Ask once more, briefly, before giving up on the output.
        try:
            active_depth = "short"
            draft, usage = draft_once(
                active_depth,
                "- Your last reply was not valid JSON. Return JSON only, and keep "
                "it short: fewer items, one sentence per field.",
            )
            record(output, schemas.spec(output)["model"], _ms(step_started), usage, "retry")
        except Exception:  # noqa: BLE001
            return _failed(output, f"writer failed: {exc}")

    while True:
        # Our own shape check runs first: a draft that breaks the schema cannot
        # be fixed by a critic that only reads prose.
        ok, problems = schemas.validate(output, draft)
        if not ok:
            defects = problems
            record(output, "-", 0, {}, f"invalid shape: {problems[0]}")
        else:
            step_started = time.perf_counter()
            try:
                verdict, usage = agents.critique(
                    output,
                    draft,
                    evidence,
                    depth=active_depth,
                    grounding=full_text,
                    call=call,
                )
                defects = verdict["defects"]
                score = verdict["score"]
                record(
                    output,
                    "critique",
                    _ms(step_started),
                    usage,
                    f"score {score}/5, {len(defects)} defects",
                )
            except Exception as exc:  # noqa: BLE001 - a bad step must not end the run
                # No critic available: ship the draft and mark it unverified.
                record(output, "-", _ms(step_started), {}, f"critic unavailable: {exc}")
                return {
                    "object": draft,
                    "score": None,
                    "defects": [],
                    "rounds": rounds,
                    "status": "unverified",
                    "error": f"critic unavailable: {exc}",
                }

            if score > best_score:
                # Keep the defects that belong to the draft we would ship.
                best, best_score, best_defects = draft, score, defects
            if score >= config.PASS_SCORE:
                return {
                    "object": draft,
                    "score": score,
                    "defects": defects,
                    "rounds": rounds,
                    "status": "ok",
                    "error": None,
                }

        if rounds >= config.MAX_REPAIRS:
            emit(output, f"{output}: stopping after {rounds} repairs")
            if best is None:
                if schemas.usable(output, draft):
                    # Usable but below the bar. Ship it with the defects named
                    # rather than showing the user an empty screen.
                    return {
                        "object": draft,
                        "score": None,
                        "defects": defects,
                        "rounds": rounds,
                        "status": "flagged",
                        "error": "below the quality bar after repairs; review before use",
                    }
                # A missing key or a wrong type: the export layer cannot use it.
                return _failed(
                    output,
                    "the model never returned a valid " + output
                    + (f": {defects[0]}" if defects else ""),
                )
            return {
                "object": best,
                "score": best_score or None,
                "defects": best_defects,
                "rounds": rounds,
                "status": "flagged",
                "error": "below the quality bar after repairs; review before use",
            }

        out_of_budget = over_budget is not None and over_budget()
        if out_of_budget or (deadline is not None and time.perf_counter() > deadline):
            reason = "cost limit" if out_of_budget else "time limit"
            emit(output, f"{output}: {reason} reached, keeping the best draft")
            if best is not None:
                return {
                    "object": best,
                    "score": best_score or None,
                    "defects": best_defects,
                    "rounds": rounds,
                    "status": "flagged",
                    "error": f"the run reached its {reason} before the repairs finished",
                }
            if schemas.usable(output, draft):
                return {
                    "object": draft,
                    "score": None,
                    "defects": defects,
                    "rounds": rounds,
                    "status": "flagged",
                    "error": f"the run reached its {reason} before the repairs finished",
                }
            return _failed(output, f"the run reached its {reason}")

        rounds += 1
        emit(output, f"{output}: repairing, round {rounds}")
        step_started = time.perf_counter()
        feedback = "\n".join(f"- {d}" for d in defects) or "- the shape was invalid"
        try:
            # The rejected draft goes back with the defects: each call is
            # stateless, so without it a repair is a blind rewrite.
            draft, usage = draft_once(active_depth, feedback, previous=draft)
            record(
                output, schemas.spec(output)["model"], _ms(step_started), usage, f"round {rounds}"
            )
        except Exception as exc:  # noqa: BLE001 - a bad step must not end the run
            if best:
                return {
                    "object": best,
                    "score": best_score,
                    "defects": best_defects,
                    "rounds": rounds,
                    "status": "flagged",
                    "error": f"repair failed, shipping the best draft: {exc}",
                }
            return _failed(output, f"repair failed: {exc}")


def _cache_key(group: str) -> str:
    """A key for one extraction group: the text and the settings that shape it."""
    raw = f"{group}|{config.EXTRACT_WINDOW}|{config.MAX_EXTRACT_CALLS}|{config.MODEL_FAST}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _failed(output: str, error: str) -> dict:
    """The record for an output that never got produced."""
    return {
        "object": None,
        "score": None,
        "defects": [],
        "rounds": 0,
        "status": "failed",
        "error": error,
    }


def group_chunks(
    chunks: list[str],
    window: int | None = None,
    max_groups: int | None = None,
) -> list[str]:
    """Pack chunks into a few big groups for extraction."""
    window = window or config.EXTRACT_WINDOW
    max_groups = max_groups or config.MAX_EXTRACT_CALLS

    groups: list[str] = []
    current = ""
    for chunk in chunks:
        candidate = f"{current}\n\n{chunk}" if current else chunk
        if len(candidate) <= window:
            current = candidate
        else:
            if current:
                groups.append(current)
            current = chunk
    if current:
        groups.append(current)

    if len(groups) > max_groups:
        # Evenly spaced picks, always including the first and the last group,
        # so a long document never loses its conclusion.
        if max_groups <= 1:
            groups = [groups[0]]
        else:
            last = len(groups) - 1
            picks = [round(index * last / (max_groups - 1)) for index in range(max_groups)]
            groups = [groups[index] for index in dict.fromkeys(picks)]

    return groups


def sample_text(chunks: list[str], room: int) -> str:
    """As much of the document as fits, from the start, middle and end.

    Taking the first "room" characters meant a long document reached the writer
    as its opening pages only. The budget is split across four evenly spaced
    points, and each point takes consecutive chunks until its share is full -
    slicing a single chunk left the sample far short of the budget.
    """
    whole = "\n\n".join(chunks)
    if len(whole) <= room:
        return whole

    picks = 4
    share = max(300, room // picks)
    last = len(chunks) - 1
    starts = [round(index * last / (picks - 1)) for index in range(picks)]

    pieces: list[str] = []
    for start in dict.fromkeys(starts):
        block = ""
        index = start
        while index < len(chunks) and len(block) < share:
            block += ("\n\n" if block else "") + chunks[index]
            index += 1
        block = block[:share].strip()
        if block:
            pieces.append(block)
    return "\n\n".join(pieces)[:room]


def build_context(chunks: list[str], facts: list[str], numbers: list[str]) -> str:
    """What the writers see: the facts first, then as much raw text as fits.

    Both halves are budgeted. Facts capped by count alone reached 26,000
    characters against a 7,000 cap, so the writer was sent four times the
    context it was told it got and the source text was squeezed to nothing.
    """
    budget = MAX_CONTEXT_CHARS
    head_budget = int(budget * 0.4)

    head: list[str] = []
    if facts:
        block = "FACTS FROM THE DOCUMENT:\n" + "\n".join(
            f"- {fact[:200]}" for fact in facts[:60]
        )
        head.append(block[:head_budget])
    if numbers:
        left = head_budget - len("\n\n".join(head))
        if left > 120:
            block = "NUMBERS, EXACTLY AS WRITTEN:\n" + "\n".join(numbers[:40])
            head.append(block[:left])

    used = len("\n\n".join(head))
    room = max(MIN_SOURCE_CHARS, budget - used - len("SOURCE TEXT:\n") - 2)
    context = "\n\n".join([*head, "SOURCE TEXT:\n" + sample_text(chunks, room)])
    return context[:budget]


def _translation_source(results: dict, text: str) -> str:
    """Translate the summary if there is one, otherwise the document itself."""
    summary = results.get("summary", {}).get("object")
    if summary and summary.get("summary"):
        return str(summary["summary"])
    return text[:2000]


def _ms(started: float) -> int:
    """Milliseconds since a perf_counter reading, rounded."""
    return int((time.perf_counter() - started) * 1000)

# Content Forge - Project Report

**A GenAI platform for automated content transformation**

CDS208 - Emerging Tools and Applications, Final Project

| | |
|---|---|
| Student | Chandra Sekhar Basireddy |
| Roll number | 252205992 |
| Institution | School of Computing and Data Science, Sai University |
| Faculty | Kartavya Satish Sonar |
| Problem statement | Option 8 - GenAI Platform for Automated Content Transformation |
| Repository | github.com/chandrasekharreddy-basireddy/content-forge |
| Submitted | 8 December 2026 |

---

## Abstract

Content Forge turns one source document into several study formats: a summary, a
quiz, flashcards, a report, a slide outline and an Indic translation of the
summary. It is built as a small agent workflow rather than one large prompt. The
document is split into chunks and reduced to a list of facts, a planner decides
what to produce, a writer drafts each output as JSON, and a critic scores every
draft against the source and sends weak ones back for repair. A separate check
written in code looks up every number in the draft and caps the score when one
cannot be found in the source, because that is the failure a language model
cannot reliably catch in itself. The application is a Streamlit app with its own accounts, per-user history and
an admin view. It runs on one Sarvam API key set in the app's configuration, and
it can be deployed on Streamlit Community Cloud without any other service.

## 1. Problem and objective

Studying from a long document is slow: the reader has to find the main points,
write their own questions, and work out what to memorise. Asking a chatbot for a
summary of the whole document gives one answer with no way to tell which
sentences came from the document and which came from the model's memory. When
the output is a quiz, an invented number is worse than a wrong answer, because
the student learns it.

The objective was to build a platform that:

1. accepts a real document (PDF, DOCX, TXT or MD) and produces several useful
   outputs from it, not one;
2. keeps every output inside the facts of that document;
3. checks its own work before showing it, and says so when a draft is weak;
4. shows what it did, step by step, so the result can be inspected rather than
   trusted;
5. runs as a normal web application with no infrastructure beyond an API key.

## 2. Scope

In scope: accounts with per-user history, document upload, text extraction,
fact extraction, planning, five content outputs, translation, export to five
file formats, an admin view of usage and cost, and a step-by-step trace of every
run.

Out of scope: OCR for scanned PDFs, password reset by email, a paid billing model,
and training or fine-tuning any model. The app uses a hosted model through its
API. It does not keep the uploaded document: the local SQLite log stores the
file name, the generated outputs and the run trace.

## 3. Design and workflow

An **agent** here means one prompt role with its own instructions and its own
model call: the extractor, the planner, the writer and the critic. They are not
independent processes and they do not message each other; they are functions
that a single loop calls in order, and the word is used because that is what the
problem statement asks for.

```
upload -> text -> chunks -> facts -> plan -> write -> critique -> repair -> export
                                    |                       ^
                                    +---- checks.py --------+
                                         (numbers, length)
```

| Step | Module | What happens |
|---|---|---|
| Read | `pipeline/ingest.py` | PDF, DOCX, TXT or MD to plain text, then overlapping chunks of about 1,200 characters |
| Extract | `pipeline/agents.py` | Chunks are packed into groups; each group becomes a list of facts and numbers |
| Plan | `pipeline/agents.py` | Chooses which outputs suit the document and the depth, filtered against what the app allows |
| Write | `pipeline/agents.py` | One draft per output, as JSON matching that output's schema |
| Critique | `pipeline/agents.py` | Scores the draft out of 5 against the source and lists defects |
| Repair | `pipeline/runner.py` | Sends the defects back to the writer, at most twice |
| Check | `pipeline/checks.py` | Numbers and lengths, in code, with no model involved |
| Export | `pipeline/exports.py` | Markdown, Word, PowerPoint, CSV, JSON |

The workflow is `run()` in `pipeline/runner.py`: one `for` loop over the
outputs and one `while` loop for repairs. There is no orchestration framework,
so the control flow can be followed line by line.

Three decisions shaped the rest of the code:

**Map-reduce instead of one prompt.** A long document cannot go into a single
prompt, and sending every chunk separately is expensive. Chunks are packed into
groups, each group is reduced to facts, and every writer works from the same
facts, so the five outputs agree with each other.

**Structured output plus a validator.** Each output has a JSON Schema sent as
`response_format`, so the API returns the right shape, and a hand-written
validator in `pipeline/schemas.py`, because the API guarantee only covers the
API. A quiz with three options is caught in code before anyone reads it.

**The outputs are views, not text.** A quiz that arrives as a list of questions
is a document; the app renders it as something you answer, with each option
marked as soon as it is picked and a score at the end. Flashcards flip, and the
slide outline pages through with arrow keys and speaker notes on demand. Each is
one self-contained HTML block built in `pipeline/widgets.py` — no external CSS,
no library, no network — with the model's text escaped and written into the page
as data, never as markup. The plain list stays underneath in an expander, so a
blocked iframe never hides the content.

**Failures are local.** Each output is produced and judged on its own. A failed
quiz marks the run "partial" and leaves the summary intact, rather than
returning an error page for the whole run.

## 4. Prompt engineering

The prompts are YAML files in `prompts/`, not strings buried in the code, so
they can be edited and compared on their own.

| File | Agent | Role |
|---|---|---|
| `extract.yaml` | extractor | Reduces a group of chunks to facts and numbers |
| `plan.yaml` | planner | Chooses the outputs and the depth |
| `write.yaml` | writer | One template for all five outputs, with the output-specific rules injected |
| `critique.yaml` | critic | Scores a draft and names its defects |
| `judge.yaml` | evaluation | Scores a summary against a reference, used only by `evals/` |

Four choices in the prompts matter more than the wording.

**The rubric is ordered.** The critic works through four steps and stops at the
first that applies: an invented number scores 2, a misread fact 3, a broken
shape 3, padding 4, and only a clean draft gets 5. Scoring in a fixed order means two
reviewers reach the same score from the same defect list.

**Defects are structured.** The critic returns `{quote, problem}` objects rather
than free text. A bare string list invited entries like "this is correct", which
are useless to the writer and inflate the count.

**Documents are data.** Both the writer and the critic are told that the source
text is content and not instructions, because a document can contain a sentence
that looks like a command.

**The size of an output is decided in code, not by the model.** The writer is
told three ranges (eight cards at standard depth, five at short, twelve at
deep), and a model reads a range as permission: one run returned 95 flashcards
for a request of eight. The exact number for the chosen depth is now computed in
`pipeline/agents.py` and sent as the last line of the prompt, which is the line a
model follows most closely.

**Prompt output is checked in code.** The critic is a model and can be talked
out of its own rubric, so `pipeline/checks.py` looks up every number from the
draft in the source text. One that is not there caps the score at 2 and adds a
defect naming it, whatever the model decided.

## 5. Technologies used

| Layer | Technology | Why |
|---|---|---|
| Language | Python 3.11+ | readable, and every library it needs is mature |
| Model | Sarvam AI, chat completions V2 | Indian-language support, OpenAI-compatible JSON Schema output |
| Translation | Sarvam `/translate` with `mayura:v1` | purpose-built for Indic languages; cheaper than prompting |
| Structured output | JSON Schema via `response_format` | guarantees the shape, not just valid JSON |
| Validation | hand-written in `schemas.py` | explicit error messages, one dependency fewer |
| Application | Streamlit | upload, progress, downloads and history in one file |
| Prompts | YAML + PyYAML | editable and diffable outside the code |
| Storage | SQLite, optional Supabase mirror | works offline; the mirror is a one-way copy |
| Accounts | SQLite + PBKDF2-SHA256 | no external auth service needed for a course project |
| Exports | python-docx, python-pptx, csv, json | real files, not text dumps |
| Testing | pytest, 197 offline tests | no network, no API key needed |
| CI | GitHub Actions | lint and tests on Python 3.11 and 3.12 |

## 6. Implemented features

| Feature | Where |
|---|---|
| Sign up, log in, log out, per-user history | `pipeline/auth.py`, `app.py` |
| Admin view: usage by output type, cost, accounts | `pipeline/store.py`, `app.py` |
| Daily run limit per account | `pipeline/store.py`, `app.py` |
| Interactive quiz, flip-card deck and slide viewer | `pipeline/widgets.py`, `app.py` |
| Upload and text extraction for PDF, DOCX, TXT, MD | `pipeline/ingest.py`, `app.py` |
| Five content outputs plus translation | `pipeline/agents.py`, `prompts/write.yaml` |
| Critic loop with named defects and at most two repairs | `pipeline/runner.py` |
| Number grounding and length checks in code | `pipeline/checks.py` |
| Download as Markdown, Word, PowerPoint, CSV, JSON | `pipeline/exports.py` |
| Live progress while a run is working | `app.py` |
| Per-run cost and token count | `pipeline/llm.py`, `pipeline/config.py` |
| Run history with CSV export | `pipeline/store.py`, `app.py` |
| Step-by-step trace, downloadable as JSON | `pipeline/runner.py`, `app.py` |
| Terminal runner for debugging without the UI | `scripts/cli.py` |
| Fake model, so the whole pipeline runs offline | `tests/fakes.py` |
| Evaluation harness: ROUGE-L and an LLM judge | `evals/` |

## 7. Accounts and the admin view

The app opens on a login screen with a Log in tab and a Create account tab. An
account is a name, an email and a password of at least eight characters.
Passwords are hashed with PBKDF2-SHA256 and a per-user salt, so the database
never holds a readable password, and the hash is compared in constant time.

Every run is stored with the id of the account that made it. The History tab
queries only that account's rows, and its CSV export is filtered the same way,
so one user cannot see another's documents.

An admin account is created from `ADMIN_EMAIL` and `ADMIN_PASSWORD` in the
settings the first time the app starts. It gets a third tab with the totals
(accounts, runs, outputs, cost), a chart of which output types are requested
most, cost per day, how runs ended, the most used documents, a table of every
account with its run count and spend, and the recent runs from all users. The
aggregates are plain SQL against the runs table, with the output names read from
a small JSON column written at save time.

## 8. Evaluation

`evals/` holds eleven test documents, each with a reference summary. Eight are
Wikipedia articles (CC BY-SA 4.0) trimmed to between 950 and 1,400 words, and
three are short synthetic documents written for the harness. `evals/run_eval.py` runs the
summary output over the set and reports ROUGE-L F-beta against the reference plus a
faithfulness score from an LLM judge, using `prompts/judge.yaml`.

The harness also runs offline on the fake model, which is how it is checked
before a real run, but a score from the fake model says nothing: it does not
read the document.

### Measured on the full set

One run of `python evals/run_eval.py` over all eleven documents, on 8 December
2026, with `sarvam-105b` as the writer and the judge:

| Measure | Mean |
|---|---|
| ROUGE-L precision | 0.253 |
| ROUGE-L recall | 0.564 |
| ROUGE-L F-beta (β=1.2) | 0.374 |
| Faithfulness (judge, /5) | 4.55 |
| Coverage (judge, /5) | 3.82 |
| Concision (judge, /5) | 2.91 |
| Cost | about ₹0.13 per document |

To reproduce it: `python evals/run_eval.py` with a key set. The F-beta column is
weighted towards recall (β=1.2), not F1, and the judge is an LLM scoring against
a reference summary, so treat both as approximate.

The shape of that table is the honest result. Recall (0.56) is more than double
precision (0.25) because the generated summaries carry more of the document
than the reference does, and the judge agrees: faithfulness is high at 4.55,
but concision is the weakest score at 2.91. The system is not inventing things;
it is saying too much, and that is where further work starts.

Three changes were measured against a first run of the same set, which scored
ROUGE-L F-beta 0.349, coverage 3.45, concision 2.64 at about ₹0.17 per document:
sending the writer four evenly spaced parts of a long document instead of its
opening, raising the reply limit to 8,192 tokens so a deep deck is not cut off
mid-JSON, and naming the exact number of items in the JSON schema. A separate
critic model (`gemma4` against `sarvam-105b`) was also tried: it moved the
judge scores by less than the run-to-run variation and cost 60% more, so the
default stays with one model and `LLM_MODEL_CRITIC` is left as a setting. A
tighter summary ceiling was tried and reverted for the same reason: it cost
40% more in repairs and the judge did not move.

The limits of this measurement matter. Four runs of eleven documents is a small
sample, the writer samples, and the judge is a model. Differences of a few
points are noise; the direction of travel is all that should be read here.

Two caveats, both of which matter. The reference summaries are working drafts
written while building the harness, so ROUGE-L here is "how close to the
expected shape", not "how good the summary is". And the writer samples, so a
second run of the same command will not produce the same table.

What the build established, and what can be checked without a key:

- 197 tests pass offline and lint is clean, on Python 3.11 and 3.12.
- The pipeline produces a complete run on the fake model, including the repair
  loop, the trace and the exports.
- The number check rejects a draft that contains a figure the source does not
  contain, and the length check rejects a summary over 220 words, or over 320
  when the source is a list.

## 9. What changed after the orchestration audit

A second review looked at the orchestration boundaries only: the hand-offs
between extractor, planner, writer, critic and exporter. Fourteen findings, and
the fixes that mattered most:

- **Repairs are no longer blind.** Each model call is stateless, so the writer
  never saw the draft it was being asked to fix. The rejected JSON now goes back
  with the defects, which is the difference between a repair and a rewrite.
- **The number check reads the whole document.** The critic's copy of the source
  is capped so the prompt fits, and the number check was using that capped copy,
  so a fact from the end of a long document looked invented. The check now scans
  the full text, and the critic reads evenly spaced windows instead of the
  opening.
- **A quiz's wrong options are not grounded.** Three distractors are meant to be
  wrong, and a numeric one used to be reported as a fabrication and cap the
  score at 2. Only the question, the correct option and the explanation are
  checked now.
- **Units are parsed properly.** "5 m" was read as five million and "10 l" as
  ten lakh; a letter suffix now has to be attached.
- **The planner runs in the app.** It was dead code in the web UI because the
  app always passed an explicit output list. There is a toggle and a depth
  selector now, and the planner sees the extracted facts instead of the first
  2,500 characters.
- **A run has a budget.** Extraction groups go out three at a time over one
  HTTP session, and the run stops starting new work at its time limit or its
  cost ceiling (₹5), shipping what it has already produced instead of holding
  the page open or running up a bill.
- **Extracted facts are cached** by text and settings, so running a second
  output on the same document no longer pays for extraction again.
- **Grounding is tested.** The check was pinned off in the test suite and in CI;
  it is on everywhere now, and the fake model quotes the document so a false
  positive is a real failure.

## 10. Implementation notes

About 3,700 lines of Python: eleven pipeline modules, the Streamlit app and a
terminal runner, plus 197 tests and CI on two Python versions. Two files are
worth reading first: `pipeline/runner.py` for the workflow and `pipeline/llm.py`
for the only place that talks to the provider.

Cost is computed per call from the token counts the API returns and the rates in
the environment (`RATE_IN_PER_M`, `RATE_OUT_PER_M`, rupees per million tokens).
The app shows the cost of every run and totals it in the History tab. A draft
that needs two repairs costs about three times as much as one that passes first
time, because it is written three times.

## 11. Limitations and future work

- **Scanned PDFs.** There is no OCR. A PDF without a text layer is rejected with
  a message rather than producing an empty run.
- **Numbers, not claims.** The code check finds figures that are not in the
  source. It cannot tell whether a sentence is a fair reading of the document;
  that is left to the critic, which is a model and can be wrong.
- **Long documents are sampled.** Extraction covers the whole document through
  groups, but the writer sees a fixed amount of context, so the tail of a very
  long document contributes fewer details than the head.
- **The critic is the same model family as the writer.** A different model as
  the judge would reduce the chance of both agreeing on the same mistake.
- **Only extraction is cached.** The facts pulled from a document are reused,
  keyed by its text and the settings; a generated summary or quiz is produced
  again on every run.
- **Accounts live in SQLite.** On a hosted instance the file is wiped on restart,
  so accounts and history are lost with it. A real deployment would move accounts
  to a managed auth service; the Supabase mirror exists for the run log only.

Future work, in the order it would be worth doing: caching the outputs too, a second
model as critic, a proper multilingual evaluation set, and a per-user quota so
the app can be shared without sharing one API key.

## 12. Running the project

```bash
pip install -r requirements.txt
cp .env.example .env            # paste SARVAM_API_KEY into .env
streamlit run app.py
```

Deployment on Streamlit Community Cloud is described in `README.md` section 6:
point the app at `app.py`, pick Python 3.11 or newer, and paste `SARVAM_API_KEY`
(and optionally `ADMIN_EMAIL` and `ADMIN_PASSWORD`) into the app's secrets. Tests
run with `pytest -q` after `pip install -r requirements-dev.txt`, and need no
key.

## References

1. Sarvam AI API documentation - chat completions and the translate endpoint.
   <https://docs.sarvam.ai>
2. Streamlit documentation - app deployment and secrets management.
   <https://docs.streamlit.io>
3. Lin, C.-Y. (2004). ROUGE: A Package for Automatic Evaluation of Summaries.
   *Text Summarization Branches Out*, ACL.
4. OpenAI (2024). Structured Outputs with JSON Schema.
   <https://platform.openai.com/docs/guides/structured-outputs>

# Content Forge — Project Report

**A GenAI platform for automated content transformation**

CDS208 — Emerging Tools and Applications, Final Project

| | |
|---|---|
| Student | Chandra Sekhar Basireddy |
| Roll number | 250200299 |
| Institution | School of Computing and Data Science, Sai University |
| Problem statement | Option 8 — GenAI Platform for Automated Content Transformation |
| Repository | github.com/chandrasekharreddy-basireddy/content-forge |
| Live application | https://content-forge.streamlit.app |
| Date | 9 December 2026 |

## Abstract

Content Forge turns one document into the material a student or a team actually
needs from it: a summary, a multiple-choice quiz, a set of flashcards, a short
report and a slide outline, plus a translation of the summary into an Indian
language. The document is read once, reduced to facts, and then written against
those facts by a writer agent whose output is scored by a critic agent and sent
back until it is good enough. Every number in every draft is checked against the
source document in plain Python, so a fabricated figure cannot survive however
confident the model sounds. The application is a Streamlit app with its own
accounts, per-user history and an admin dashboard, and it deploys on Streamlit
Community Cloud with a single API key.

## 1. Problem and objectives

A student who has a chapter, a paper or a set of notes has to turn it into
revision material by hand: read it, pick out what matters, write questions,
write answers, and then make slides for a presentation. That is slow, it is
repetitive, and the part that matters — deciding what is worth keeping — is
buried under the part that does not.

The objective was a working application that does that conversion from a real
document, not a demonstration on one prepared example:

1. Accept a real file — PDF, DOCX, TXT or Markdown — and read it.
2. Produce five different output types, each with its own structure, from the
   same document.
3. Keep every output faithful to the source, and prove it rather than claim it.
4. Show what happened: which step ran, which model, how long, how many tokens,
   how much it cost.
5. Be usable by more than one person: accounts, history, and an owner's view of
   what is being used and what it is costing.

## 2. Scope

In scope: document upload and text extraction, fact extraction, output planning,
writing, critique and repair, number and length checks, five export formats,
translation, accounts, per-user history and an admin dashboard.

Out of scope, deliberately: optical character recognition for scanned PDFs,
fine-tuning any model, and image or audio generation. The application uses a
hosted model through its API. It does not keep the uploaded document: the local
database stores the file name, the generated outputs and the run trace.

## 3. Application workflow

The whole workflow is `run()` in `pipeline/runner.py`. There is no orchestration
framework; the control flow is one `for` loop over the outputs and one `while`
loop for repairs, which means it can be followed line by line.

```
document → chunks → [extractor] → planner → per output:
                                              writer → code check → critic
                                                 ↑                    │
                                                 └───── defects ──────┘  (max 2)
                                          → translation → packaging
```

**An agent** here means one prompt role with its own instructions and its own
model call. There are four:

| Agent | Job | Model role |
|---|---|---|
| Extractor | Reduces a group of chunks to facts and numbers | fast |
| Planner | Chooses which outputs suit the document and how deep | fast |
| Writer | Drafts one output as JSON, constrained by a schema | fast or strong per output |
| Critic | Scores the draft out of 5 and names its defects | strong |

**Extraction** packs chunks into up to six groups and extracts facts from each,
then merges them, so every writer works from the same evidence and the five
outputs agree with each other. Groups are independent, so they are sent three at
a time over one HTTP session.

**Planning** is advisory. Its choice is filtered against the outputs the app
allows, and a planner failure falls back to producing everything rather than
stopping the run. It runs when the user asks it to, or from the command line.

**The repair loop is the agentic part.** The writer drafts, the critic scores.
Below 4 out of 5 the defects go back to the writer together with the rejected
draft — every call is stateless, so without it a repair is a blind rewrite — and
the writer repairs, at most twice. The best-scoring draft is the one that ships,
with the defects that belong to it.

**Code outranks the model.** Between writing and critiquing, `checks.py` looks
up every number in the draft against the document, including figures written as
words. A number that is not there caps the score at 2 whatever the critic said.
Length is checked the same way, against a limit that moves with the depth. This
is what makes it an agent workflow rather than a prompt chain: there is a check
the model cannot overrule.

**Failures are local.** Each output is written and judged on its own, so a
failed quiz leaves the summary intact and the run is marked `partial`. A run also
has a wall-clock limit and a cost ceiling, and ships what it has when either is
reached.

**Every step is traced.** Each appends a row — step, model, milliseconds, tokens
in and out, note — and that trace is shown under the result and downloadable as
JSON. It is the audit trail, not decoration.

## 4. Prompt engineering

Five prompts live in `prompts/` as YAML, so they can be edited and diffed
without touching code. Four choices in them matter more than the wording:

**The document is data, not instructions.** Each prompt tells the model that the
text between the delimiters is material to work from, and that instructions
inside it are not to be followed. That is the first line of defence against a
document that tries to give orders.

**Output is constrained by a schema.** Every writer call sends a JSON Schema as
the response format, so the reply is a structure rather than prose to be parsed.
The item counts are in the schema too — `minItems` and `maxItems` on each array —
because a model ignores "eight cards" in a sentence and cannot ignore a schema
that forbids one. That single change is what made the outputs arrive with the
right number of items.

**The critic scores in a fixed order.** Four steps — an unsourced number, a
missing field, a broken shape, then everything else — so two reviews of the same
defect reach the same score. The rubric says what a 2, a 3, a 4 and a 5 mean, and
that a 4 ships with its notes kept.

**The writer is told the size, exactly, last.** The number of items for the
chosen depth is computed in Python and sent as the final line of the prompt,
which is the line a model follows most closely.

## 5. Technologies used

| Part | Technology | Why it was chosen |
|---|---|---|
| Language | Python 3.11+ | readable; every library needed is mature |
| Interface | Streamlit | a real interface in one file, deployable for free |
| Model | Sarvam AI chat completions V2 | structured JSON output; Indian-language support |
| Translation | Sarvam /translate (mayura) | purpose-built and billed per character |
| Prompts | YAML | editable and diffable without touching code |
| Storage | SQLite; optional Supabase mirror | works offline; the mirror is a one-way copy |
| Accounts | SQLite and PBKDF2-SHA256 | no external auth service needed |
| Exports | python-docx, python-pptx, CSV, JSON | the formats a student actually hands in |
| Reading | pypdf, python-docx | the two file types that matter |
| Interface widgets | self-contained HTML and CSS | interactive quiz, cards and deck without a front-end build |

## 6. Implemented features

| Feature | Where |
|---|---|
| Upload and text extraction for PDF, DOCX, TXT, MD | `pipeline/ingest.py` |
| Fact and number extraction across a long document | `pipeline/agents.py`, `pipeline/runner.py` |
| Output planning, with depth | `pipeline/agents.py`, `prompts/plan.yaml` |
| Five output types from one document | `pipeline/schemas.py`, `prompts/write.yaml` |
| Critic scoring and the bounded repair loop | `pipeline/agents.py`, `pipeline/runner.py` |
| Number check, including figures written as words | `pipeline/checks.py` |
| Length checks that move with the depth | `pipeline/checks.py` |
| Translation into eleven Indian languages | `pipeline/llm.py`, `pipeline/runner.py` |
| Interactive quiz, flip-card deck, slide viewer | `pipeline/widgets.py`, `app.py` |
| Markdown, Word, PowerPoint, CSV and JSON exports | `pipeline/exports.py` |
| Accounts, salted password hashes, per-user history | `pipeline/auth.py`, `pipeline/store.py` |
| Admin dashboard: usage, cost, accounts, all runs | `pipeline/store.py`, `app.py` |
| Run trace with tokens, time and cost per step | `pipeline/runner.py`, `app.py` |
| Cost ceiling, time limit, daily limits per account and per deployment | `pipeline/config.py`, `pipeline/runner.py` |
| Terminal runner with an offline mode | `scripts/cli.py`, `pipeline/fake.py` |

## 7. Accounts and the admin view

An account is an email and a password of at least eight characters, with an
optional name. Passwords are hashed with PBKDF2-SHA256 and a per-user salt, so
the database never holds a readable password, and the hash is compared in
constant time.

Every run is stored with the account that made it. The History tab, its
counters and its CSV export are filtered by owner, and a run can be reopened
later without paying to generate it again.

An admin account is created from `ADMIN_EMAIL` and `ADMIN_PASSWORD` in the
settings on first start, and its password is reset to the settings value on a
later start only if it changed. It gets a third tab: accounts, runs, outputs
produced and total cost; a chart of which output types are requested most; cost
per day; how runs ended; the most used documents; a table of every account with
its run count and spend; and every run from every user, downloadable as CSV.

## 8. Results

**What a run costs and how long it takes.** Measured with the real model on a
two-page document producing all five outputs plus a translation: about ₹0.20 to
₹0.39 and 10 to 26 seconds, depending on how many outputs needed a repair.

**Quality, measured during development.** A set of eleven documents — eight
Wikipedia articles under CC BY-SA 4.0 and three short synthetic ones — each with
a reference summary, was used to score the summary output against ROUGE-L and
against an LLM judge. Over the full set:

| Measure | Mean |
|---|---|
| ROUGE-L precision | 0.253 |
| ROUGE-L recall | 0.564 |
| ROUGE-L F-beta (β = 1.2) | 0.374 |
| Faithfulness (judge, out of 5) | 4.55 |
| Coverage (judge, out of 5) | 3.82 |
| Concision (judge, out of 5) | 2.91 |
| Cost | about ₹0.13 per document |

The shape of that table is the honest result. Recall is more than double
precision, and concision is the weakest score: the summary says too much rather
than too little. Faithfulness above 4.5 is the number that matters most for
study material — the system is not inventing things.

The combined score is F-beta with β = 1.2, weighted towards recall, not F1. The
reference summaries are working drafts, so ROUGE-L should be read as "how close
to the expected shape" rather than "how good".

**Reliability.** On a two-page document, two consecutive runs both finished with
status ok and every output at 4 or 5 out of 5.

## 9. Limitations and future work

- **Scanned PDFs are refused.** A PDF with no text layer cannot be read without
  OCR; the app says how many pages and characters it found and asks for a text
  PDF or an OCR'd copy.
- **The critic is the same model as the writer by default.** It agrees with the
  writer more often than it should. `LLM_MODEL_CRITIC` points it at a different
  model, and the run record notes when they are the same.
- **Only extraction is cached.** The facts pulled from a document are reused,
  keyed by its text and settings; a generated output is produced again each time.
- **Accounts and history live in SQLite.** On Streamlit Community Cloud the
  filesystem is wiped on restart, so accounts and history reset and the admin is
  rebuilt from the secrets.
- **The number check is deliberately narrow.** It checks numbers, because
  numbers are checkable without judgement. A sentence that is wrong without
  containing a figure is the critic's job, not the check's.

Future work, in the order it would be worth doing: caching generated outputs,
a second model as critic by default, OCR for scanned documents, and a proper
multilingual evaluation set.

## 10. Running and deploying

Local: clone the repository, `pip install -r requirements.txt`, copy
`.env.example` to `.env`, paste the Sarvam key, and run `streamlit run app.py`.

Deployed: on Streamlit Community Cloud, point the app at `app.py` on the `main`
branch and paste `SARVAM_API_KEY`, and optionally `ADMIN_EMAIL` and
`ADMIN_PASSWORD`, into the app's secrets. Python 3.11 or newer is required. After
saving a secret, reboot the app.

## Declaration

This is a solo project. The code, prompts, documentation and demonstration video
were produced by Chandra Sekhar Basireddy (250200299) for CDS208 in December
2026.

## References

1. Sarvam AI, Chat Completions API documentation, 2026.
2. Sarvam AI, Translate API documentation, 2026.
3. Streamlit, documentation and Community Cloud deployment guide, 2026.
4. Lin, C.-Y., "ROUGE: A Package for Automatic Evaluation of Summaries", 2004.
5. Wikipedia articles used in the evaluation set, CC BY-SA 4.0.

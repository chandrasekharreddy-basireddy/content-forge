# Content Forge

A GenAI platform that turns one document into study material: summaries, quizzes,
flashcards, reports and slide outlines, plus a translation of the summary.

Built for **CDS208 - Emerging Tools and Applications**, Option 8:
*GenAI Platform for Automated Content Transformation*.

| | |
|---|---|
| Student | Chandra Sekhar Basireddy |
| Roll number | 252205992 |
| Institution | School of Computing and Data Science, Sai University |
| Type | Solo project |
| Model provider | Sarvam AI (chat completions V2 + translation endpoint) |

Live app: not deployed yet. Section 5 runs it locally; section 6 deploys it.

## 1. What it does

Log in, upload a PDF, DOCX, TXT or MD file, and the app produces up to five
outputs plus an optional translation:

| Output | What you get |
|---|---|
| Summary | 120-180 words of prose, four to seven takeaways and key terms |
| Quiz | An interactive quiz: pick an option, get marked, see your score |
| Flashcards | A flip-card deck you click through, with arrow keys |
| Report | A titled document with headed sections |
| Slide outline | A deck you page through, with speaker notes on demand |
| Translation | The summary in Hindi, Tamil, Telugu or another supported language |

Downloads differ by output: the summary as Markdown, Word or JSON; the quiz,
flashcards and slide outline as Markdown, Word, PowerPoint, CSV or JSON; the
report as Markdown, Word, PowerPoint or JSON; the translation as plain text.
Every run is saved to the account that made it and shows up in that account's
History tab, which can also be exported as a CSV.

## 2. How it works

```
document -> chunks -> facts -> plan -> write -> critique -> repair -> files
```

1. **Read.** The upload is converted to plain text and split into overlapping
   chunks of about 1,200 characters.
2. **Extract.** Chunks are packed into a few groups and each group is reduced to
   a list of facts and numbers. A long document therefore costs a handful of
   calls instead of one per chunk.
3. **Plan.** The planner agent picks which outputs suit the document and how
   deep to go. The plan is filtered against what the app allows.
4. **Write and critique.** A writer drafts one output as JSON. A critic agent
   scores it out of 5 against the source and lists defects. Anything below 4
   goes back to the writer with those defects, at most twice.
5. **Check the numbers in code.** Every number in a draft is looked up in the
   source text. A number that is not there caps the score at 2, whatever the
   model said.
6. **Export.** The validated object becomes Markdown, Word, PowerPoint, CSV or
   JSON. Each output fails on its own, so one bad quiz does not lose the summary.

The whole workflow is in `pipeline/runner.py` and uses no orchestration
framework - one `for` loop over the outputs and one `while` loop for repairs.
Every step appends a row to a trace that is shown in the app.

## 3. Accounts and the admin view

The app opens on a login screen with two tabs: **Log in** and **Create account**.
An account needs an email and a password of at least eight characters. The name
is optional.
Passwords are stored as a salted PBKDF2-SHA256 hash in SQLite, never in plain
text.

Each account sees only its own history. An admin account additionally gets an
**Admin** tab with:

- accounts, runs, outputs produced and total cost
- a chart of which output types are used most (summary, quiz, flashcards...)
- cost per day
- how runs ended (ok, partial, failed)
- the most used documents
- a table of every account with its run count and spend
- recent runs from all users, downloadable as a CSV

The admin account comes from two settings. Add them to `.env` or to the app
secrets:

```toml
ADMIN_EMAIL = "you@example.com"
ADMIN_PASSWORD = "choose-a-password"
```

The account is created the first time the app starts, and the password follows
whatever is in the settings. Leave both blank and no admin exists, which is the
right default for a fresh clone.

### What you can change while running it

- **Let the planner choose the outputs** - off, you pick from the list; on, the
  planner reads the document (and the extracted facts) and picks.
- **Depth** - auto, short, standard or deep. Depth decides how many items each
  output gets.
- **Also translate the summary** - Hindi, Tamil, Telugu and seven more.

## 4. Technologies

| Layer | Used |
|---|---|
| Language | Python 3.11+ |
| LLM | Sarvam AI, chat completions V2 with JSON Schema response format |
| Translation | Sarvam `mayura:v1` |
| UI | Streamlit |
| Prompts | YAML files in `prompts/`, loaded with PyYAML |
| Storage | SQLite (optional Supabase mirror) |
| Exports | python-docx, python-pptx, csv, json |
| Tests | pytest, 197 tests, no network needed |

## 5. Run it locally

```bash
git clone https://github.com/chandrasekharreddy-basireddy/content-forge.git
cd content-forge

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # then paste your key into .env
streamlit run app.py
```

Get a key from <https://dashboard.sarvam.ai> and put it in `.env` as
`SARVAM_API_KEY=...`. Nothing else is required; every other setting has a
working default.

Without a key you can still run the pipeline on the fake model:

```bash
python scripts/cli.py evals/testset/01_water_budget.txt --fake --outputs summary quiz
```

## 6. Deploy on Streamlit Community Cloud

1. Push this repository to GitHub (it is already public).
2. Go to <https://share.streamlit.io> and sign in with GitHub.
3. **New app** -> pick this repository, branch `main`, main file `app.py`.
4. Open **Advanced settings**. Pick **Python 3.11** or **3.12** under the
   Python version, then paste this into **Secrets**:

```toml
SARVAM_API_KEY = "your-key-here"
ADMIN_EMAIL = "you@example.com"
ADMIN_PASSWORD = "choose-a-password"
```

5. Deploy. The first build installs `requirements.txt` and takes two or three
   minutes.

Two things to know about the hosted version:

- **Secrets, not `.env`.** There is no `.env` file on Streamlit Cloud, so the app
  reads the same names from `st.secrets` (see `pipeline/config.py`).
- **Two limits per run.** A run stops starting new work at `RUN_COST_LIMIT_INR`
  (₹5 by default) or `RUN_TIMEOUT_S` (240 seconds), and ships whatever it has
  already produced.
- **Daily limits.** Each account gets 20 runs a day (`RUNS_PER_DAY`) and the
  whole deployment gets 60 runs and ₹100 a day (`GLOBAL_RUNS_PER_DAY`,
  `GLOBAL_COST_PER_DAY_INR`): a per-account limit is bypassed by creating another
  account. Failed runs are not counted. The admin is never limited.
- **Sign-up is open by default.** Set `SIGNUP_OPEN=false` to close it and create
  accounts yourself. There is no email verification, so the global cap is what
  protects the key.
- **The database resets.** Streamlit Cloud wipes the filesystem when the app
  restarts, so accounts and history are lost on a reboot and the admin account is
  recreated from the secrets. The optional Supabase mirror copies the run log
  only and nothing reads it back, so it does not restore the History tab.

## 7. Project structure

```
app.py                 Streamlit UI: upload, run, preview, download, history
pipeline/
  config.py            every setting, from .env or Streamlit secrets
  ingest.py            PDF, DOCX, TXT and MD to clean text, then chunks
  llm.py               the only file that talks to Sarvam
  prompts.py           loads and fills the YAML prompts
  agents.py            plan, write and critique agents
  schemas.py           JSON Schema plus a hand-written validator per output
  checks.py            number grounding and length checks, no model needed
  runner.py            the workflow: chunk -> facts -> plan -> write -> critique
  exports.py           Markdown, Word, PowerPoint, CSV and JSON exports
  widgets.py           the interactive quiz, flashcard and slide views
  store.py             SQLite run log, per-user history, admin queries, fact cache
  auth.py              accounts, password hashing, the admin flag
prompts/               five YAML prompts
scripts/cli.py         run the pipeline from a terminal
tests/                 197 offline tests, including the app screens
evals/                 test documents, ROUGE-L and an LLM judge
sql/schema.sql         the optional Supabase table and view
.github/workflows/     CI: lint, tests and a fake-model smoke test
docs/report.md         project report
.env.example           every setting, with the secrets blank
```

## 8. Tests

```bash
pip install -r requirements-dev.txt
pytest -q          # 197 tests, all offline
ruff check .       # lint
```

The tests swap `llm.chat` for a fake model, so they never touch the network and
never need an API key. CI runs the same commands on Python 3.11 and 3.12.

## 9. Cost

Cost is computed per call from token counts and the rates in `.env`
(`RATE_IN_PER_M`, `RATE_OUT_PER_M`, rupees per million tokens). Every run shows
its cost and token count in the app, and the History tab totals the cost.
Measured on a two-page document with the rates shipped in `.env.example`: about
₹0.20 for a summary and a quiz, and ₹0.65 to ₹1.00 for all five outputs. Those
rates are placeholders, so check the pricing page and put your own numbers in.
Set `RATE_TRANSLATE_PER_M` if you want translation counted too; it is 0 by
default because it is billed per character.

## 10. Limitations

- Scanned PDFs have no text layer, so they need OCR before upload.
- The number check catches unsourced figures, not unsourced claims.
- The critic is a model, so its score is an opinion; that is why the number and
  length checks are done in code instead.
- Outputs are limited by what fits in the model's context: a very long document
  is sampled, not read in full.

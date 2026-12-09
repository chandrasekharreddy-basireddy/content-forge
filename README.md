# Content Forge

One document in. A summary, a quiz, flashcards, a report and a slide outline
out — plus a translation of the summary.

**Project:** CDS208 — Emerging Tools and Applications, Option 8: *GenAI Platform
for Automated Content Transformation*

| | |
|---|---|
| Student | Chandra Sekhar Basireddy |
| Roll number | 250200299 |
| Institution | School of Computing and Data Science, Sai University |
| Type | Solo project |
| Live app | https://content-forge.streamlit.app |
| Repository | github.com/chandrasekharreddy-basireddy/content-forge |

---

## 1. What it does

Log in, upload a PDF, DOCX, TXT or MD file, and the app produces up to five
outputs plus a translation:

| Output | What you get |
|---|---|
| Summary | 120-180 words of prose, takeaways, and key terms |
| Quiz | An interactive quiz: pick an option, get marked, see your score |
| Flashcards | A flip-card deck you click through, with arrow keys |
| Report | A titled document with headed sections |
| Slide outline | A deck you page through, with speaker notes on demand |
| Translation | The summary in Hindi, Bengali, Tamil, Telugu and seven more |

Every output opens in its own card with the score a critic gave it, and every
output can be downloaded. A failed output does not take the others down with it:
the run is marked `partial` and the rest are still there.

## 2. How it works

Four agents, coordinated by one function in `pipeline/runner.py`:

```
document → chunks → [extractor] → planner → per output:
                                              writer → code check → critic
                                                 ↑                    │
                                                 └───── defects ──────┘   (max 2 repairs)
                                          → translation → packaging
```

1. **Extractor** reduces groups of chunks to facts and numbers.
2. **Planner** picks which outputs suit the document and how deep to go. It runs
   when you switch on *Let the planner choose the outputs*, or from the CLI.
3. **Writer** drafts one output as JSON, constrained by a schema.
4. **Critic** scores the draft out of 5 and names its defects. Below 4, the
   defects go back to the writer with the rejected draft, and it repairs — at
   most twice. The best-scoring draft is the one that ships.

Between the writer and the critic, `pipeline/checks.py` looks up **every number
in the draft against the document**. A figure that is not there caps the score
at 2 whatever the critic said. The check is code, so the model cannot overrule
it.

Every step appends a row to a trace — step, model, milliseconds, tokens — which
is shown under each result and can be downloaded as JSON.

## 3. Accounts

- **Create account** on the first screen: name, email, password of 8+ characters.
  Passwords are stored as a salted PBKDF2-SHA256 hash.
- **History is per user.** Each run is stored with the account that made it, and
  the History tab, its counters and its CSV export are all filtered by owner.
- **Admin** sees a third tab: accounts, runs, outputs produced, total cost, what
  people generate most, cost per day, how runs ended, the most used documents,
  every account with its spend, and every run from every user as a CSV.

To create the admin account, set both values in Streamlit secrets:

```toml
ADMIN_EMAIL = "you@example.com"
ADMIN_PASSWORD = "at-least-8-characters"
```

## 4. Technologies

| Part | What | Why |
|---|---|---|
| Language | Python 3.11+ | readable, and every library it needs is mature |
| UI | Streamlit | a working interface in one file |
| Model | Sarvam AI chat completions V2 | structured JSON output, Indian context |
| Translation | Sarvam `/translate` (mayura) | purpose-built, billed per character |
| Prompts | YAML in `prompts/` | editable and diffable without touching code |
| Storage | SQLite, optional Supabase mirror | works offline; the mirror is a one-way copy |
| Accounts | SQLite + PBKDF2-SHA256 | no external auth service needed |
| Exports | Markdown, DOCX, PPTX, CSV, JSON | what a student actually hands in |

## 5. Run it locally

```bash
git clone https://github.com/chandrasekharreddy-basireddy/content-forge.git
cd content-forge
pip install -r requirements.txt
cp .env.example .env          # then paste your SARVAM_API_KEY into .env
streamlit run app.py
```

There is also a terminal runner, useful for seeing the whole trace:

```bash
python scripts/cli.py document.pdf                       # needs a key
python scripts/cli.py document.pdf --fake                # no key needed
python scripts/cli.py document.pdf --outputs summary quiz --trace
```

## 6. Deploy on Streamlit Community Cloud

1. Push this repository to GitHub.
2. Go to <https://share.streamlit.io> → **Create app** → **Deploy a public app
   from GitHub**.
3. Repository `chandrasekharreddy-basireddy/content-forge`, branch `main`, main
   file `app.py`.
4. **Advanced settings**: Python **3.11** or **3.12** (not 3.10 — the code uses
   `datetime.UTC`), and the secrets:

```toml
SARVAM_API_KEY = "sk_..."
ADMIN_EMAIL = "you@example.com"
ADMIN_PASSWORD = "at-least-8-characters"
```

5. Deploy. After saving any secret, reboot the app (**⋮ → Reboot app**).

## 7. What it costs

Cost is computed per call from the token counts and the rates in `.env`
(`RATE_IN_PER_M`, `RATE_OUT_PER_M`, rupees per million tokens). Measured on a
two-page document with the rates shipped in `.env.example`: about **₹0.20** for
a summary and a quiz, and **₹0.65 to ₹1.00** for all five outputs. Those rates
are placeholders — check the pricing page and put your own numbers in.

Every run shows its cost and token count, and the History tab totals it.

## 8. Limits

- **Two limits per run.** A run stops starting new work at `RUN_COST_LIMIT_INR`
  (₹5) or `RUN_TIMEOUT_S` (240 s) and ships what it already has.
- **Daily limits.** 20 runs per account (`RUNS_PER_DAY`) and, across the whole
  deployment, 60 runs and ₹100 (`GLOBAL_RUNS_PER_DAY`, `GLOBAL_COST_PER_DAY_INR`).
  A per-account limit alone is bypassed by creating another account. Failed runs
  are not counted. The admin is never limited.
- **Sign-up is open.** Set `SIGNUP_OPEN=false` to close it and create accounts
  yourself.
- **Scanned PDFs need OCR first.** A PDF with no text layer is refused with a
  message saying how many pages and characters were found.

## 9. Project structure

```
app.py                 the Streamlit app: accounts, build, history, admin
pipeline/
  config.py            every setting, read from .env or Streamlit secrets
  llm.py               the only file that talks to Sarvam
  ingest.py            file in, clean text and chunks out
  schemas.py           the contract for each output type
  agents.py            extract, plan, write, critique
  checks.py            the number and length checks that need no model
  runner.py            the loop that strings the agents together
  store.py             SQLite run log, per-user history, admin queries
  auth.py              accounts, passwords, the admin flag
  exports.py           Markdown, Word, PowerPoint, CSV and JSON
  widgets.py           the interactive quiz, flashcard and slide views
  fake.py              an offline model, so the CLI runs without a key
prompts/               five YAML prompts
docs/report.md         the project report
sql/schema.sql         the optional Supabase table and view
requirements.txt       dependencies
requirements.lock      the versions this was tested with
.env.example           the settings, with the secrets blank
LICENSE                MIT
```

## 10. Declaration

Solo project. All code, prompts, documentation and the demonstration video were
produced by Chandra Sekhar Basireddy (250200299) for CDS208, December 2026.

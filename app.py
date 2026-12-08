"""Content Forge: log in, transform a document, keep a history.

Run it with:  streamlit run app.py

Accounts, history and the admin dashboard are all stored in SQLite through
pipeline/auth.py and pipeline/store.py. No model logic lives in this file.
"""

import json
import logging
import time

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from pipeline import auth, config, exports, ingest, runner, schemas, store, widgets

st.set_page_config(page_title="Content Forge", page_icon="📄", layout="wide")

log = logging.getLogger("content_forge.app")

OUTPUT_CHOICES = [name for name in schemas.OUTPUT_SPECS if name != "translation"]
LANGUAGES = {
    "Hindi": "hi-IN",
    "Bengali": "bn-IN",
    "Tamil": "ta-IN",
    "Telugu": "te-IN",
    "Marathi": "mr-IN",
    "Gujarati": "gu-IN",
    "Kannada": "kn-IN",
    "Malayalam": "ml-IN",
    "Punjabi": "pa-IN",
    "Odia": "od-IN",
}


@st.cache_data(show_spinner=False, max_entries=32, ttl=3600)
def read_upload(name: str, data: bytes) -> str:
    """Parse the upload once instead of on every rerun."""
    return ingest.read_document(name, data)


MAX_LOGIN_ATTEMPTS = 5
LOGIN_WINDOW_S = 600

# Kept in the process, not in the session: a session-state counter is reset by
# a page reload, which is exactly what an attacker does.
_FAILED_LOGINS: dict[str, list[float]] = {}


def _too_many_failures(email: str) -> bool:
    now = time.time()
    recent = [stamp for stamp in _FAILED_LOGINS.get(email, []) if now - stamp < LOGIN_WINDOW_S]
    _FAILED_LOGINS[email] = recent
    return len(recent) >= MAX_LOGIN_ATTEMPTS


def _record_failure(email: str) -> None:
    _FAILED_LOGINS.setdefault(email, []).append(time.time())


def main() -> None:
    if "user" not in st.session_state:
        st.session_state["user"] = None
        st.session_state["nonce"] = 0
        if config.RETENTION_DAYS:
            store.purge_old_payloads(config.RETENTION_DAYS)
        # One admin account comes from the settings, if they are set. The
        # message is shown on the login screen, not swallowed.
        st.session_state["admin_error"] = auth.ensure_admin()

    user = current_user()
    if user is None:
        auth_screen()
    else:
        app_screen(user)


def current_user() -> dict | None:
    """The account as it is in the database right now.

    Re-reading it means a deleted account, or one that is no longer an admin,
    loses access on the next interaction instead of at the next log out.
    """
    session_user = st.session_state.get("user")
    if not session_user:
        return None

    fresh = auth.get_user(session_user["id"])
    if fresh is None:
        log_out()
        return None

    st.session_state["user"] = fresh
    return fresh


# --- accounts ---------------------------------------------------------------


def auth_screen() -> None:
    st.title("Content Forge")
    st.caption("Turn one document into a summary, a quiz, flashcards, a report or slides.")

    if st.session_state.get("admin_error"):
        # Logged for the operator. Not shown: an anonymous visitor has no
        # business knowing how the admin account is configured.
        log.warning("admin configuration: %s", st.session_state["admin_error"])

    if not config.SIGNUP_OPEN:
        login_form()
        st.caption("Accounts are created by the owner of this deployment.")
        return

    login_tab, signup_tab = st.tabs(["Log in", "Create account"])

    with login_tab:
        login_form()

    with signup_tab:
        signup_form()


def login_form() -> None:
    with st.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Log in", type="primary")

    if not submitted:
        return

    if _too_many_failures(email.strip().lower()):
        st.error("Too many failed attempts. Wait ten minutes and try again.")
        return

    user = auth.authenticate(email, password)
    if user is None:
        _record_failure(email.strip().lower())
        st.error("Wrong email or password.")
        return

    _FAILED_LOGINS.pop(email.strip().lower(), None)
    st.session_state["user"] = user
    st.rerun()


def signup_form() -> None:
    with st.form("signup"):
        name = st.text_input("Name")
        email = st.text_input("Email")
        password = st.text_input("Password", type="password", help="At least 8 characters.")
        confirm = st.text_input("Confirm password", type="password")
        submitted = st.form_submit_button("Create account", type="primary")

    if not submitted:
        return

    if password != confirm:
        st.error("The two passwords do not match.")
        return

    user, error = auth.create_user(email, password, name)
    if error:
        st.error(error)
        return

    st.session_state["user"] = user
    st.rerun()


def log_out() -> None:
    """Forget the account and everything cached for it."""
    nonce = st.session_state.get("nonce", 0) + 1
    read_upload.clear()  # the parsed text of the previous user's document
    st.session_state.clear()
    st.session_state["user"] = None
    st.session_state["nonce"] = nonce  # a new uploader widget, so no file survives


# --- signed in --------------------------------------------------------------


def app_screen(user: dict) -> None:
    with st.sidebar:
        st.markdown(f"**{user['name'] or user['email']}**")
        st.caption(user["email"] + (" - admin" if user["is_admin"] else ""))
        if st.button("Log out"):
            log_out()
            st.rerun()

    head, action = st.columns([4, 1])
    head.title("Content Forge")
    if action.button("Log out", key="logout-header"):
        log_out()
        st.rerun()

    if not config.has_api_key():
        st.warning(
            "No Sarvam key found. Add SARVAM_API_KEY to .env locally, or to the "
            "app secrets when hosted.",
            icon="🔑",
        )

    names = ["Build", "History"] + (["Admin"] if user["is_admin"] else [])
    tabs = st.tabs(names)

    with tabs[0]:
        build_tab(user)
    with tabs[1]:
        history_tab(user)
    if user["is_admin"]:
        with tabs[2]:
            admin_tab()


def build_tab(user: dict) -> None:
    left, right = st.columns([3, 2])

    with left:
        uploaded = st.file_uploader(
            "Source document",
            type=["pdf", "docx", "txt", "md"],
            help=f"Up to {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB. "
            "Scanned PDFs need OCR first.",
            key=f"upload-{st.session_state.get('nonce', 0)}",
        )

    with right:
        auto_plan = st.checkbox(
            "Let the planner choose the outputs",
            value=False,
            help="Off: you pick. On: the planner reads the document and picks.",
        )
        chosen = st.multiselect(
            "Outputs",
            options=OUTPUT_CHOICES,
            default=["summary", "quiz", "flashcards"],
            format_func=lambda name: schemas.spec(name)["label"],
            disabled=auto_plan,
        )
        depth = st.selectbox("Depth", options=["auto", "short", "standard", "deep"], index=0)
        translate = st.checkbox("Also translate the summary", value=False)
        if translate and not auto_plan and "summary" not in chosen:
            st.caption("Translation uses the summary; without one it translates the "
                       "first part of the document instead.")
        language = st.selectbox(
            "Language", options=list(LANGUAGES), index=0, disabled=not translate
        )

    if uploaded is None:
        st.info("Upload a PDF, DOCX, TXT or MD file to begin.", icon="📄")
        # A refresh empties the uploader but not the session, so keep the last
        # result on screen instead of making the user upload again to see it.
        if st.session_state.get("last_run"):
            show_result(st.session_state["last_run"], st.session_state.get("last_doc", ""))
        return

    if not user["is_admin"] and (
        config.GLOBAL_RUNS_PER_DAY or config.GLOBAL_COST_PER_DAY_INR
    ):
        today = store.global_today()
        if config.GLOBAL_RUNS_PER_DAY and today["runs"] >= config.GLOBAL_RUNS_PER_DAY:
            st.warning("This demo has reached its run limit for today. Try again tomorrow.")
            return
        if config.GLOBAL_COST_PER_DAY_INR and today["cost"] >= config.GLOBAL_COST_PER_DAY_INR:
            st.warning("This demo has reached its cost limit for today. Try again tomorrow.")
            return

    if config.RUNS_PER_DAY and not user["is_admin"]:
        used = store.runs_today(user["id"])
        if used >= config.RUNS_PER_DAY:
            st.warning(
                f"You have used all {config.RUNS_PER_DAY} runs for today. "
                "The limit resets tomorrow."
            )
            return
        st.caption(f"{used} of {config.RUNS_PER_DAY} runs used today.")

    data = uploaded.getvalue()
    key = ingest.document_key(uploaded.name, data)
    if st.session_state.get("last_key") not in (None, key):
        # A file saved again under the same name is still a new document.
        st.session_state.pop("last_run", None)
        st.session_state["last_key"] = key
        st.session_state["last_doc"] = uploaded.name

    try:
        text = read_upload(uploaded.name, data)
    except ingest.IngestError as exc:
        st.error(str(exc))
        return
    except Exception as exc:  # noqa: BLE001 - a bad file must not show a traceback
        st.error(f"That file could not be read: {exc}")
        return

    words = ingest.word_count(text)
    chunks = len(ingest.chunk_text(text))
    first, second, third = st.columns(3)
    first.metric("Words", f"{words:,}")
    second.metric("Chunks", chunks)
    third.metric("Reading time", f"{max(1, words // 200)} min")

    with st.expander("Preview the extracted text"):
        st.text(text[:2000] + ("..." if len(text) > 2000 else ""))

    ready = auto_plan or bool(chosen)
    if st.button("Transform", type="primary", disabled=not ready):
        result = run_pipeline(
            user, uploaded.name, text, chosen, translate, language,
            auto_plan=auto_plan, depth=depth,
        )
        if result:
            st.session_state["last_run"] = result
            st.session_state["last_doc"] = uploaded.name
            st.session_state["last_key"] = key

    if st.session_state.get("last_run"):
        show_result(st.session_state["last_run"], st.session_state.get("last_doc", ""))


def run_pipeline(
    user, doc_name, text, chosen, translate, language, auto_plan=False, depth="auto"
) -> dict | None:
    progress = st.status("Starting...", expanded=True)
    lines: list[str] = []

    def on_event(event: dict) -> None:
        lines.append(f"{event['step']}: {event['message']}")
        progress.update(label=event["message"], state="running")
        progress.write(lines[-1])

    try:
        result = runner.run(
            doc_name=doc_name,
            text=text,
            outputs=None if auto_plan else chosen,
            depth=None if depth == "auto" else depth,
            translate_to=LANGUAGES[language] if translate else None,
            on_event=on_event,
        )
    except Exception as exc:  # noqa: BLE001 - the page must not show a stack trace
        progress.update(label="Failed", state="error")
        st.error(f"The run failed: {exc}")
        return None

    try:
        saved = store.save_run(result, user_id=user["id"])
    except Exception:  # noqa: BLE001 - the result on screen matters more
        saved = False
    if not saved:
        st.warning("The run finished but could not be saved to the history.")

    progress.update(
        label=f"Done - {result['status']} - ₹{result['usage']['cost_inr']:.4f}",
        state="complete" if result["status"] == "ok" else "error",
        expanded=False,
    )
    return result


def show_result(result: dict, doc_name: str, prefix: str = "") -> None:
    st.divider()

    scores = [
        item["score"] for item in result["outputs"].values() if isinstance(item["score"], int)
    ]
    a, b, c, d = st.columns(4)
    a.metric("Status", result["status"])
    b.metric("Average score", f"{sum(scores) / len(scores):.1f} / 5" if scores else "-")
    c.metric(
        "Tokens", f"{result['usage']['prompt_tokens'] + result['usage']['completion_tokens']:,}"
    )
    d.metric("Cost", f"₹{result['usage']['cost_inr']:.4f}")

    st.caption(
        f"Planner: {result['plan']['reason']} "
        f"Depth: {result['plan']['depth']}. "
        f"Took {result['duration_ms'] / 1000:.1f}s across {result['usage']['calls']} calls."
    )
    if result.get("degraded"):
        st.warning(
            "This run found no facts in the document, so it wrote from the raw text. "
            "The outputs are weaker than usual."
        )
    if result.get("critic_shares_model"):
        st.caption(
            "The critic is the same model as the writer, so it agrees with it more often. "
            "Set LLM_MODEL_CRITIC to a different model to change that."
        )

    for name, item in result["outputs"].items():
        label = schemas.spec(name)["label"]
        badge = {"ok": "✅", "flagged": "⚠️", "unverified": "❔", "failed": "❌"}.get(
            item["status"], ""
        )
        heading = f"{badge} {label}"
        if item["score"] is not None:
            heading += f" - {item['score']}/5"

        with st.expander(heading, expanded=(name == "summary")):
            if item["object"] is None:
                st.error(item["error"] or "this output was not produced")
                continue
            if item["error"]:
                st.warning(item["error"])
            if item["defects"]:
                shown = [d[:180] + ("..." if len(d) > 180 else "") for d in item["defects"][:3]]
                more = len(item["defects"]) - len(shown)
                label = "Still flagged" if item["status"] != "ok" else "Critic notes"
                st.caption(
                    f"{label}: " + " | ".join(shown) + (f" (+{more} more)" if more else "")
                )

            preview(name, item["object"])
            downloads(name, item["object"], doc_name, prefix)

    if result.get("translation"):
        translation = result["translation"]
        with st.expander(f"🌐 Translation - {translation['language']}"):
            if translation["status"] == "ok":
                st.write(translation["text"])
                st.download_button(
                    "Download .txt",
                    translation["text"].encode("utf-8"),
                    file_name=f"translation_{translation['language']}.txt",
                    key=f"{prefix}translation",
                )
            else:
                st.error(translation.get("error") or "translation failed")

    with st.expander("🔍 Trace - what each agent did"):
        st.dataframe(result["trace"])
        st.download_button(
            "Download trace as JSON",
            json.dumps(result["trace"], indent=2),
            file_name=f"trace_{result['id']}.json",
            key=f"{prefix}trace",
        )


def show_html(markup: str, height: int) -> None:
    """Render a self-contained HTML block.

    components.html keeps it in a sandboxed iframe, which is the right place for
    text a model wrote. It is deprecated in favour of st.iframe, so fall back if
    a future Streamlit removes it.
    """
    try:
        components.html(markup, height=height)
    except AttributeError:  # pragma: no cover - only on a future Streamlit
        st.iframe(markup, height=height)


def preview(name: str, obj: dict) -> None:
    """The output as the reader should meet it.

    Quiz, flashcards and slides get an interactive view; the plain list stays
    underneath in an expander, so a blocked iframe never hides the content.
    """
    if name == "summary":
        st.write(obj.get("summary", ""))
        for bullet in obj.get("bullets", [])[:7]:
            st.markdown(f"- {bullet}")
        st.caption("Key terms: " + ", ".join(obj.get("key_terms", [])[:8]))

    elif name == "report":
        st.subheader(obj.get("title", ""))
        for section in obj.get("sections", []):
            st.markdown(f"#### {section.get('heading', '')}")
            st.write(section.get("body", ""))

    elif name == "quiz":
        questions = obj.get("questions", [])
        if questions:
            show_html(widgets.quiz_html(questions), 520)
        with st.expander("Show as a plain list"):
            plain_quiz(questions)

    elif name == "flashcards":
        cards = obj.get("cards", [])
        if cards:
            show_html(widgets.flashcards_html(cards), 430)
        with st.expander("Show as a plain list"):
            plain_flashcards(cards)

    elif name == "slides":
        slides = obj.get("slides", [])
        if slides:
            show_html(widgets.slides_html(slides), 470)
        with st.expander("Show as a plain list"):
            plain_slides(slides)


def plain_quiz(questions: list[dict]) -> None:
    for number, question in enumerate(questions, start=1):
        st.markdown(f"**Q{number}. {question.get('question', '')}**")
        for index, option in enumerate(question.get("options", [])):
            if index == question.get("answer_index"):
                st.markdown(f"- **{option}**")
            else:
                st.markdown(f"- {option}")
        st.caption(question.get("explanation", ""))


def plain_flashcards(cards: list[dict]) -> None:
    for card in cards:
        st.markdown(f"**{card.get('front', '')}**")
        st.caption(card.get("back", ""))


def plain_slides(slides: list[dict]) -> None:
    for number, slide in enumerate(slides, start=1):
        st.markdown(f"**{number}. {slide.get('title', '')}**")
        for bullet in slide.get("bullets", []):
            st.markdown(f"- {bullet}")
        if slide.get("notes"):
            st.caption(f"Notes: {slide['notes']}")


def downloads(name: str, obj: dict, doc_name: str, prefix: str = "") -> None:
    formats = exports.formats_for(name)
    columns = st.columns(len(formats))
    for column, fmt in zip(columns, formats, strict=True):
        content, filename, mime = exports.render(name, obj, fmt, doc_name)
        column.download_button(
            fmt.upper(),
            content,
            file_name=filename,
            mime=mime,
            key=f"{prefix}{name}-{fmt}",
        )


def history_tab(user: dict) -> None:
    try:
        runs = store.list_runs(limit=100, user_id=user["id"])
    except Exception:  # noqa: BLE001 - a damaged database is not a crash page
        log.exception("history could not be read")
        st.error("The history could not be read. The database may be damaged.")
        return

    if not runs:
        st.info("No runs yet. Build one on the Build tab.")
        return

    summary = store.stats(user_id=user["id"])
    a, b, c, d = st.columns(4)
    a.metric("Your runs", summary["runs"])
    b.metric("Outputs produced", summary["outputs"])
    if summary.get("scored"):
        c.metric("Average score", f"{summary['avg_score']} / 5")
    else:
        c.metric("Average score", "-")
    d.metric("Total cost", f"₹{summary['cost_inr']:.4f}")

    st.dataframe(pd.DataFrame(runs).drop(columns=["user_id"], errors="ignore"))

    st.download_button(
        "Download your runs as CSV",
        store.runs_as_csv(user_id=user["id"]),
        file_name="my_runs.csv",
        mime="text/csv",
        key="history-csv",
    )

    with st.expander("Open a past run"):
        labels = {
            run["id"]: f"{run['created_at'][:16].replace('T', ' ')} - {run['doc_name']}"
            for run in runs
        }
        chosen = st.selectbox("Run", options=list(labels), format_func=labels.get)
        if st.button("Show it", key="open-run"):
            st.session_state["open_run"] = chosen

    if st.session_state.get("open_run"):
        past = store.get_run(st.session_state["open_run"], user_id=user["id"])
        if past is None:
            st.info("That run is no longer available.")
        else:
            show_result(past, past.get("doc_name", ""), prefix=f"past-{past['id']}-")


# --- admin ------------------------------------------------------------------


def admin_tab() -> None:
    if not st.session_state.get("user", {}).get("is_admin"):
        st.error("Admins only.")
        return

    try:
        overview = store.admin_overview()
    except Exception:  # noqa: BLE001
        log.exception("admin overview failed")
        st.error("The dashboard could not be read.")
        return
    totals = overview["totals"]

    a, b, c, d = st.columns(4)
    a.metric("Accounts", overview["users"])
    b.metric("Runs", totals["runs"])
    c.metric("Outputs produced", totals["outputs"])
    d.metric("Total cost", f"₹{totals['cost_inr']:.4f}")

    if not totals["runs"]:
        st.info("No runs yet. The charts fill up once people use the app.")
        accounts = pd.DataFrame(overview["per_user"])
        if not accounts.empty:
            st.subheader("Accounts")
            st.dataframe(accounts)
        return

    st.subheader("What people generate most")
    by_output = pd.DataFrame(overview["by_output"])
    if not by_output.empty:
        by_output["output"] = by_output["output"].map(
            lambda name: schemas.OUTPUT_SPECS.get(name, {}).get("label", name)
        )
        st.bar_chart(by_output, x="output", y="runs", height=260)
        st.dataframe(by_output)

    st.subheader("Cost per day")
    by_day = pd.DataFrame(overview["by_day"])
    if not by_day.empty:
        st.bar_chart(by_day, x="day", y="cost", height=260)

    left, right = st.columns(2)
    with left:
        st.subheader("How runs ended")
        st.dataframe(pd.DataFrame(overview["by_status"]))
    with right:
        st.subheader("Most used documents")
        documents = pd.DataFrame(overview["top_documents"])
        if documents.empty:
            st.caption("Nothing yet.")
        else:
            st.dataframe(documents)

    st.subheader("Accounts")
    accounts = pd.DataFrame(overview["per_user"])
    if accounts.empty:
        st.caption("No accounts yet.")
    else:
        st.dataframe(accounts)

    st.subheader("Recent runs, all users")
    st.dataframe(pd.DataFrame(overview["recent"]))
    st.download_button(
        "Download every run as CSV",
        store.runs_as_csv(all_users=True),
        file_name="all_runs.csv",
        mime="text/csv",
    )


if __name__ == "__main__":
    main()

"""All settings in one place.

Values come from the environment (.env locally, Streamlit secrets when hosted).
Everything here is a plain module-level name that the rest of the code imports.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# The project root is the folder that contains this "pipeline" folder.
ROOT = Path(__file__).resolve().parent.parent

# .env is loaded with override=True so the file always wins over a stale
# variable left in the shell. On Streamlit Cloud there is no .env file, so the
# values come from st.secrets instead (see _secret below).
load_dotenv(ROOT / ".env", override=True)


def _secret(name: str) -> str:
    """A setting from the environment, or from Streamlit secrets when hosted."""
    value = os.getenv(name)
    if value:
        return value
    try:
        import streamlit as st

        return str(st.secrets.get(name, ""))
    except Exception:  # not running under Streamlit, or no secrets file
        return ""


def _path(name: str, default: str) -> Path:
    """Read a path from the environment, always returning an absolute one."""
    raw = _secret(name) or default
    path = Path(raw).expanduser()
    return path if path.is_absolute() else ROOT / path


def _num(name: str, default: float) -> float:
    """Read a number from the environment, falling back to a default."""
    raw = _secret(name)
    if not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


# --- Sarvam credentials and endpoints ---------------------------------------

# The Sarvam key. ADMIN_EMAIL and ADMIN_PASSWORD are further down.
SARVAM_API_KEY = _secret("SARVAM_API_KEY")

CHAT_URL = _secret("SARVAM_CHAT_URL") or "https://api.sarvam.ai/v2/chat/completions"
MODELS_URL = _secret("SARVAM_MODELS_URL") or "https://api.sarvam.ai/v2/models"
TRANSLATE_URL = _secret("SARVAM_TRANSLATE_URL") or "https://api.sarvam.ai/translate"

# Two model roles: a cheap one for planning and a strong one for writing.
MODEL_STRONG = _secret("LLM_MODEL_STRONG") or "sarvam-105b"
MODEL_FAST = _secret("LLM_MODEL_FAST") or "sarvam-105b"

# The critic can be a different model from the writer. One model grading its
# own work tends to agree with itself, so this is worth setting.
MODEL_CRITIC = _secret("LLM_MODEL_CRITIC") or MODEL_STRONG

MODELS = {"strong": MODEL_STRONG, "fast": MODEL_FAST, "critic": MODEL_CRITIC}

# The API default is 2048 tokens, which truncates a quiz mid-JSON. A deep
# report or a ten-slide deck needs more than 4,096; the API accepts 8,192.
MAX_TOKENS = int(_num("LLM_MAX_TOKENS", 8192))

# Low, because we want JSON that follows the counts, not creative prose.
TEMPERATURE = _num("LLM_TEMPERATURE", 0.2)

RETRIES = int(_num("LLM_RETRIES", 3))
TIMEOUT = _num("LLM_TIMEOUT", 90)

# --- Translation ------------------------------------------------------------

TRANSLATE_MODEL = _secret("TRANSLATE_MODEL") or "mayura:v1"

# mayura:v1 accepts 1,000 characters per request, so chunk below the limit.
TRANSLATE_CHUNK = int(_num("TRANSLATE_CHUNK_CHARS", 900))

TRANSLATE_TO = _secret("TRANSLATE_TO") or "hi-IN"

# --- Storage ----------------------------------------------------------------

# On Streamlit Cloud the filesystem is wiped when the app restarts, so the
# History tab starts empty after a reboot. The Supabase mirror is write-only.
DB_PATH = _path("DB_PATH", str(ROOT / "data" / "runs.db"))
OUTPUT_DIR = _path("OUTPUT_DIR", str(ROOT / "outputs"))

SUPABASE_URL = _secret("SUPABASE_URL").rstrip("/")
SUPABASE_KEY = _secret("SUPABASE_KEY")

# --- Admin ------------------------------------------------------------------

# Set both to get an admin account and the Admin tab. Blank means no admin
# exists, which is the right default for a fresh clone.
ADMIN_EMAIL = _secret("ADMIN_EMAIL")
ADMIN_PASSWORD = _secret("ADMIN_PASSWORD")

# --- Pipeline behaviour -----------------------------------------------------

# 1200 characters is roughly 300 tokens of English.
CHUNK_SIZE = int(_num("CHUNK_SIZE", 1200))
CHUNK_OVERLAP = int(_num("CHUNK_OVERLAP", 150))

# Extraction runs on groups of chunks rather than one call per chunk. Groups
# are packed up to EXTRACT_WINDOW characters; if there are more than
# MAX_EXTRACT_CALLS of them, groups are sampled evenly across the document.
EXTRACT_WINDOW = int(_num("EXTRACT_WINDOW", 6000))
MAX_EXTRACT_CALLS = int(_num("MAX_EXTRACT_CALLS", 6))

# Every number in a draft is looked up in the source text in code. A number
# that is not there caps the score at 2, whatever the model decided.
GROUNDING_CHECK = (_secret("GROUNDING_CHECK") or "true").strip().lower() not in (
    "0", "false", "no", ""
)

# A draft at or above PASS_SCORE ships. Below it, it goes back to the writer
# with the defects, at most MAX_REPAIRS times.
PASS_SCORE = _num("PASS_SCORE", 4)
MAX_REPAIRS = int(_num("MAX_REPAIRS", 2))

DEFAULT_OUTPUTS = ["summary", "quiz", "flashcards", "report", "slides"]

# Reuse extracted facts for a document that has been seen before. Off in the
# tests, so a fake model cannot leak its facts into the next test.
CACHE_FACTS = (_secret("CACHE_FACTS") or "true").strip().lower() not in (
    "0", "false", "no", ""
)

# Seconds a single run may take before it stops starting new work.
RUN_TIMEOUT_S = int(_num("RUN_TIMEOUT_S", 240))

# Rupees one run may spend before it stops starting new work. 0 means no limit.
# A runaway document costs a few rupees; this is the guard, not the budget.
RUN_COST_LIMIT_INR = _num("RUN_COST_LIMIT_INR", 5)

# Model calls one run may make. Six extraction groups plus five outputs with two
# repairs each is about 37, so this is the backstop rather than the plan.
MAX_RUN_CALLS = int(_num("MAX_RUN_CALLS", 40))

# Extraction groups are independent, so they can go out together. Set to 1 to
# force one call at a time.
EXTRACT_WORKERS = int(_num("EXTRACT_WORKERS", 3))

# Runs one account may make in a day. 0 means no limit. The admin account is
# never limited, so the owner can always demonstrate the app. Failed runs are
# not counted against it.
RUNS_PER_DAY = int(_num("RUNS_PER_DAY", 20))

# Runs and rupees per day across every account together. A per-account limit is
# bypassed by creating another account, so this is the limit that actually
# protects the key. 0 means no limit.
GLOBAL_RUNS_PER_DAY = int(_num("GLOBAL_RUNS_PER_DAY", 60))
GLOBAL_COST_PER_DAY_INR = _num("GLOBAL_COST_PER_DAY_INR", 100)

# Whether strangers can create an account. False runs a closed demo where the
# owner creates accounts.
SIGNUP_OPEN = (_secret("SIGNUP_OPEN") or "true").strip().lower() not in (
    "0", "false", "no", ""
)

# Delete the stored payload of runs older than this many days. 0 keeps them.
RETENTION_DAYS = int(_num("RETENTION_DAYS", 0))

# Refuse documents larger than this.
MAX_UPLOAD_BYTES = int(_num("MAX_UPLOAD_BYTES", 10 * 1024 * 1024))

# Minutes to add to a UTC timestamp when grouping runs by day. 330 is IST.
TZ_OFFSET_MINUTES = int(_num("TZ_OFFSET_MINUTES", 330))

# --- Cost -------------------------------------------------------------------

# Rupees per 1,000,000 tokens. Check Sarvam's pricing page and put your own
# numbers in .env or in the Streamlit secrets.
RATE_IN_PER_M = _num("RATE_IN_PER_M", 10)
RATE_OUT_PER_M = _num("RATE_OUT_PER_M", 25)

# Rupees per 1,000,000 characters translated. Left at 0 unless you know your
# plan's rate, so the cost figure never invents a price.
RATE_TRANSLATE_PER_M = _num("RATE_TRANSLATE_PER_M", 0)


def cost_inr(prompt_tokens: int, completion_tokens: int) -> float:
    """Turn token counts into rupees."""
    cost = prompt_tokens / 1_000_000 * RATE_IN_PER_M
    cost += completion_tokens / 1_000_000 * RATE_OUT_PER_M
    return round(cost, 6)


def cost_translate_inr(characters: int) -> float:
    """Turn a character count into rupees, using the translation rate."""
    return round(characters / 1_000_000 * RATE_TRANSLATE_PER_M, 6)


def has_api_key() -> bool:
    """True when a key is configured."""
    return bool(SARVAM_API_KEY.strip())

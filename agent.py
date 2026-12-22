"""
Sunny Choby LinkedIn Agent  (runs on GitHub Actions with your Claude subscription, no API key)
-----------------------------------------------------------------------------------------------
GitHub Actions runs `python agent.py auto` every 10 minutes. Your PC can be off.

  8:30 AM IST (first run after it)
      1. Claude Code (`claude -p`, your subscription via CLAUDE_CODE_OAUTH_TOKEN)
         researches the top 2 export-related LinkedIn posts with web search.
      2. Repackages the ideas (never copies) in Sunny Choby's style into 2 drafts:
         Post 1 = Problem (goes out 9 AM), Post 2 = Solution (goes out 6 PM).
      3. Sends both to Telegram: "Ye 2 draft ready hain, post kar dun? YES / NO"

  Every run
      - Reads your Telegram reply. YES = approve both, NO = skip today.
      - After YES: Post 1 goes to LinkedIn at 9 AM (or right away if later),
        Post 2 at 6 PM. Nothing is ever posted without your YES.

Other commands: `draft`, `check`, `token-test`, `should-draft`. Add --dry-run to
draft/check to print instead of sending / posting.

Settings come from environment variables (GitHub Secrets), or from a local .env
for manual testing: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, LINKEDIN_ACCESS_TOKEN,
CLAUDE_CODE_OAUTH_TOKEN.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

import linkedin
import videos
import youtube
from card import make_card
from carousel import make_carousel
from journey import make_journey

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "drafts")
STATE_FILE = os.path.join(DATA, "state.json")
OFFSET_FILE = os.path.join(DATA, "telegram_offset.txt")
ATTEMPT_FILE = os.path.join(DATA, "last_draft_attempt.txt")
IST = timezone(timedelta(hours=5, minutes=30))
CLAUDE_TIMEOUT_SECONDS = 15 * 60

# When each approved post goes live (IST, 24h clock).
# "youtube" comes before "video": the reel is deleted from GitHub only after both are posted.
POST_TIMES = {"problem": (9, 0), "youtube": (13, 0), "video": (13, 0), "solution": (18, 0)}
# Drafts are made by the first run at or after DRAFT_TIME, and not after DRAFT_LAST.
DRAFT_TIME, DRAFT_LAST = (8, 30), (18, 0)
LABELS = {"problem": "POST 1 - 9 AM - TRADE JOURNEY PHOTO",
          "youtube": "YOUTUBE SHORT - 1 PM - SAME REEL",
          "video": "VIDEO - 1 PM - REEL",
          "solution": "POST 2 - 6 PM - CAROUSEL"}
SHORT = {"problem": "Post 1 (Trade journey photo)", "youtube": "YouTube Short", "video": "Video (Reel)",
         "solution": "Post 2 (Carousel)"}
TIME_TEXT = {"problem": "9:00 AM", "youtube": "1:00 PM", "video": "1:00 PM", "solution": "6:00 PM"}
YT_TRIES, YT_RETRY_MINUTES = 3, 15
MAX_CHARS = 2900  # LinkedIn allows 3000 characters per post

# ---------------------------------------------------------------------------
# Who Sunny is. Edit this block to change the voice or the offer.
# ---------------------------------------------------------------------------
PROFILE = {
    "name": "Sunny Choby",
    "linkedin": "https://www.linkedin.com/in/sunny-choby-184555452",
    "business": "Export Consultancy: helping new exporters get their FIRST export order",
    "program": (
        "6-Month Hand-Hold Program: 2 Months Live Training + 4 Months Team Support. "
        "Only Live Workshops. No Recorded Videos."
    ),
}

STYLE = """
Sunny Choby's writing style on LinkedIn (value first, like a practical export teacher):
- LANGUAGE: simple, clear English only. No Hindi or Hinglish words at all. Short, everyday
  words a new exporter anywhere can follow.
- Teach ONE concrete export topic per post: real terms (Incoterms, THC, BAF, CHA, CFS,
  Shipping Bill, LUT, LC, HS code...), real steps, real costs. Specific beats general.
- Structure that works:
    1. Hook line with a number or a surprise ("Your $500 freight became $850. Here is why.")
    2. The breakdown: a short list, steps, or a cost split (one item per line).
    3. One practical rule the reader can use today ("Always ask for an ALL-IN quote").
    4. A light ending: "Save this for your next shipment" / "Share with your team", or one
       honest question that invites comments ("Which of these surprised you?").
- Short lines, lots of white space. A few emojis as bullets are fine, never more than 6.
- Numbers must be realistic and labelled as examples when they are examples.
  Never invent clients, case studies or results.
- 3-6 relevant hashtags at the end.
- Never promise a free PDF, list or file in return for a comment (we do not have one ready).
"""

HONESTY = """
Honesty rules (must follow):
- Never promise a guaranteed export order, guaranteed income or guaranteed results.
- No fake testimonials, fake numbers or invented client stories.
- Do not copy sentences or phrases from the source posts. Take only the core idea,
  then write it completely fresh in Sunny's own words and angle.
- Do not mention or tag the original authors.
"""

PITCH_WEEKDAY = 5  # Saturday: the only day a post mentions the paid program
TOPICS_FILE = os.path.join(DATA, "topics.json")
TOPIC_MEMORY_DAYS = 30

PROGRAM_LINES = [
    "6-Month Hand-Hold",
    "2 Months Live Training + 4 Months Team Support",
    "Only Live",
    "No Recorded",
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def now() -> datetime:
    return datetime.now(IST)


def log(msg: str) -> None:
    print(f"[{now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def load_env_file(path: str) -> None:
    """Load KEY=VALUE lines from .env into os.environ (without overriding)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_state() -> dict:
    if not os.path.exists(STATE_FILE):
        return {}
    with open(STATE_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_state(state: dict) -> None:
    os.makedirs(DATA, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
def _tg(method: str, **payload) -> dict:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token or not os.environ.get("TELEGRAM_CHAT_ID"):
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing. Add them to .env")
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=60)
    r.raise_for_status()
    return r.json()


def send_telegram(text: str) -> None:
    # Telegram limit is 4096 chars per message.
    for i in range(0, len(text), 4000):
        _tg("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"],
            text=text[i : i + 4000], disable_web_page_preview=True)


def send_photo(path: str, caption: str = "") -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    with open(path, "rb") as f:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                          data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "caption": caption[:1000]},
                          files={"photo": f}, timeout=120)
    r.raise_for_status()


def send_document(path: str, caption: str = "") -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    with open(path, "rb") as f:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendDocument",
                          data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "caption": caption[:1000]},
                          files={"document": f}, timeout=120)
    r.raise_for_status()


def read_replies() -> list[str]:
    """New text messages from Sunny's chat since the last check."""
    offset = 0
    if os.path.exists(OFFSET_FILE):
        offset = int(open(OFFSET_FILE).read().strip() or 0)
    updates = _tg("getUpdates", offset=offset, timeout=0).get("result", [])
    chat_id = str(os.environ["TELEGRAM_CHAT_ID"])
    texts = []
    for u in updates:
        offset = max(offset, u["update_id"] + 1)
        msg = u.get("message") or {}
        # Only accept replies from Sunny's own chat.
        if str(msg.get("chat", {}).get("id")) == chat_id and msg.get("text"):
            texts.append(msg["text"])
    os.makedirs(DATA, exist_ok=True)
    with open(OFFSET_FILE, "w") as f:
        f.write(str(offset))
    return texts


# ---------------------------------------------------------------------------
# Drafting (Claude Code on the subscription)
# ---------------------------------------------------------------------------
def is_pitch_day() -> bool:
    return now().weekday() == PITCH_WEEKDAY


def recent_topics() -> list[str]:
    try:
        with open(TOPICS_FILE) as f:
            items = json.load(f)
    except (OSError, ValueError):
        return []
    cutoff = (now() - timedelta(days=TOPIC_MEMORY_DAYS)).strftime("%Y-%m-%d")
    return [t["topic"] for t in items if t.get("date", "") >= cutoff]


def remember_topics(data: dict) -> None:
    try:
        with open(TOPICS_FILE) as f:
            items = json.load(f)
    except (OSError, ValueError):
        items = []
    today = now().strftime("%Y-%m-%d")
    j, c = data["problem"].get("journey") or {}, data["solution"].get("carousel") or {}
    items.append({"date": today, "topic": "Trade journey: " + (j.get("title") or data["problem"].get("angle", ""))})
    items.append({"date": today, "topic": "Carousel: " + (c.get("headline") or data["solution"].get("angle", ""))})
    cutoff = (now() - timedelta(days=TOPIC_MEMORY_DAYS)).strftime("%Y-%m-%d")
    with open(TOPICS_FILE, "w") as f:
        json.dump([t for t in items if t.get("date", "") >= cutoff], f, indent=1)


def program_rule(pitch: bool) -> str:
    if pitch:
        return """TODAY IS PROGRAM DAY (once a week). The POST 2 caption ends with a short, honest
section about the program, after the value. It must include these exact details:
- 6-Month Hand-Hold
- 2 Months Live Training + 4 Months Team Support
- Only Live Workshops, No Recorded Videos
End POST 2 with a soft invitation, e.g. "If you want to be guided step by step, DM me 'HAND-HOLD'."
POST 1 stays pure value with no program mention."""
    return """NO SELLING TODAY. Do not mention the program, workshops, coaching, DMs for services or
any paid offer in either post. Pure value. The goal is trust: the reader should feel they
learned something real for free."""


def build_prompt(today: str, pitch: bool = False, avoid: list[str] | None = None) -> str:
    avoid_text = "\n".join(f"- {t}" for t in (avoid or [])) or "- (none yet)"
    return f"""Today is {today} (India).

You are the content agent for {PROFILE['name']} ({PROFILE['linkedin']}).
Business: {PROFILE['business']}.
Program (only for the weekly program day): {PROFILE['program']}

STEP 1 - RESEARCH (use web search)
a) For POST 1, pick ONE India export trade lane for today: a destination country (or a product
   from India to a country) that is NOT in the recent topics list below. Find REAL, recent
   figures from reliable sources (Ministry of Commerce / DGCI&S / TradeStat, PIB, Department of
   Commerce annual report, UN Comtrade, the destination's official trade statistics, or a major
   news report quoting them): India's export value to that country with its year, the top 3
   products India exports there, the main Indian port of loading, the main destination port,
   the usual sea route and the typical transit time. Never guess a number: if you cannot find a
   figure, leave that field out.
b) For POST 2, find which practical export topics get strong engagement on LinkedIn recently
   (documents, Incoterms, payments, costing, finding buyers, mistakes, customs, freight...).

STEP 2 - WRITE 2 POSTS
POST 1 (9 AM): TRADE JOURNEY PHOTO POST. An illustrated infographic (we draw it in code from
the "journey" data) of goods moving India -> the country: seller warehouse and truck, the
ship, the buyer truck and warehouse, with an Incoterm at each stage. The text (80-180 words)
explains the lane simply: the value and what it means, the top products and why, one
practical tip for a new exporter targeting this market (e.g. which Incoterm to quote,
a document or certification buyers there ask for), and the source of the numbers.

POST 2 (6 PM): CAROUSEL (a swipeable PDF of slides we draw from the "carousel" data) that
teaches ONE practical topic step by step. 4-6 point slides. The post text (caption) is
400-1,200 characters: a hook line, 2-4 short lines on what the carousel covers, and
"Swipe through" plus a question.

Recent topics (do not repeat):
{avoid_text}

{program_rule(pitch)}

NAME: the name is always spelled exactly "Sunny Choby" (C-H-O-B-Y). Never "Chaubey",
"Choubey", "Chobey" or any other spelling.

{STYLE}
{HONESTY}

Write everything in simple English. Emoji fields must be ONE single emoji character
(no flags, no combined emoji).

STEP 3 - OUTPUT
Do not create or edit any files. Reply with ONLY one JSON object, no other text, in this shape:
{{
  "sources": [
    {{"title": "where the trade figures come from", "url": "https://..."}},
    {{"title": "a source or popular post for the carousel topic", "url": "https://..."}}
  ],
  "problem": {{
    "angle": "one line: the lane chosen and why",
    "draft": "full post text",
    "journey": {{
      "title": "India → <Country> Trade Journey" (or "India → <Country>: <Product> Journey"),
      "subtitle": "max 8 words, e.g. Trade route • Key products • Incoterms • Value",
      "origin": {{"country": "India", "code": "in", "place": "max 5 words, e.g. Textile hub, Tiruppur",
                  "port": "Indian port of loading"}},
      "dest": {{"country": "...", "code": "2-letter ISO code, lowercase", "place": "max 5 words",
                "port": "destination port"}},
      "route": "max 7 words, e.g. Arabian Sea → Suez Canal → Mediterranean",
      "transit": "e.g. ~18-25 days",
      "products": [{{"name": "1-2 words", "detail": "max 5 words", "emoji": "💊"}}, ... exactly 3],
      "value": "e.g. USD 22.7 Billion",
      "value_note": "max 12 words: what the value is and the year, e.g. India's exports to the Netherlands, FY 2024-25",
      "incoterms": [{{"code": "EXW|FCA|FAS", "meaning": "max 7 words"}},
                    {{"code": "FOB|CFR|CIF", "meaning": "max 7 words"}},
                    {{"code": "DAP|DPU|DDP|CIP", "meaning": "max 7 words"}}],
      "terms": [{{"code": "B/L", "meaning": "max 4 words", "emoji": "📄"}}, ... exactly 5 export terms useful for this lane],
      "source": "short source name, e.g. Ministry of Commerce, FY 2024-25"
    }}
  }},
  "solution": {{
    "angle": "one line: the topic and why it matters",
    "draft": "the carousel caption",
    "carousel": {{
      "series": "2-4 words, e.g. Export Payments Series",
      "headline": "max 9 words with a number or a surprise",
      "highlight": "1-2 words from the headline shown in orange",
      "subtitle": "max 14 words",
      "emoji": "one emoji for the cover",
      "points": [{{"title": "max 6 words", "emoji": "one emoji", "text": "max 25 words",
                  "bullets": ["max 7 words", "..."] (0-3), "example": "optional, max 22 words"}}, ... 4-6 points],
      "summary_title": "max 5 words, e.g. Payment safety checklist",
      "takeaway": "max 18 words: the one rule to remember",
      "question": "max 10 words, a question for the comments"
    }}
  }}
}}
"""


def find_claude() -> str:
    for path in (shutil.which("claude"), "/opt/homebrew/bin/claude",
                 os.path.expanduser("~/.local/bin/claude"), "/usr/local/bin/claude"):
        if path and os.path.exists(path):
            return path
    raise RuntimeError("Claude Code not found. Install it and log in with `claude` then /login.")


def ask_claude(prompt: str, web: bool) -> str:
    """One headless Claude Code call on the subscription. Returns the reply text."""
    tools = ["WebSearch", "WebFetch"]
    cmd = [find_claude(), "-p", prompt, "--output-format", "json"]
    if web:
        cmd += ["--allowedTools", *tools]
    cmd += ["--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit", *([] if web else tools),
            "--no-session-persistence"]
    env = os.environ.copy()
    # Use the subscription login, never an API key, even if one is set in the shell.
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("CLAUDECODE", None)

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=HERE,
                          stdin=subprocess.DEVNULL, timeout=CLAUDE_TIMEOUT_SECONDS)
    if proc.returncode != 0:
        raise RuntimeError(f"Claude Code failed (exit {proc.returncode}):\n{proc.stderr[-1500:] or proc.stdout[-1500:]}")
    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"Unexpected Claude Code output:\n{proc.stdout[-1500:]}")
    if result.get("is_error"):
        raise RuntimeError(f"Claude Code reported an error: {str(result.get('result', ''))[:1500]}")
    return result.get("result", "")


def repair_json(text: str, error: Exception) -> dict:
    """Ask Claude to fix only the JSON syntax of a reply (no new research, same content)."""
    return parse_json(ask_claude(
        "The text below should be ONE valid JSON object with the top-level keys \"sources\", "
        "\"problem\" and \"solution\", but it does not parse "
        f"({error}). Fix only the JSON syntax (brackets, commas, quotes, nesting). Keep every "
        "value word for word. Do not add missing content. Reply with ONLY the JSON object.\n\n" + text, web=False))


def research_and_draft() -> dict:
    """Research + drafts. A broken JSON reply is repaired; if that fails, one full new try."""
    for attempt in (1, 2):
        text = ask_claude(build_prompt(now().strftime("%d %B %Y"), is_pitch_day(), recent_topics()), web=True)
        try:
            return parse_json(text)
        except ValueError as e:  # includes json.JSONDecodeError
            log(f"Claude's reply was not usable ({e}). Repairing it...")
            try:
                return repair_json(text, e)
            except Exception as e2:
                if attempt == 2:
                    raise RuntimeError(f"Claude's reply could not be read, even after a second try: {e2}")
                log("Repair failed. Drafting once more...")
    raise AssertionError("unreachable")


def parse_json(text: str) -> dict:
    """The first complete JSON object in the reply; any text around it is ignored."""
    start = text.find("{")
    if start == -1:
        raise ValueError("no JSON in the reply")
    data, _ = json.JSONDecoder().raw_decode(text[start:])
    for slot in ("problem", "solution"):
        if not isinstance(data.get(slot), dict) or not data[slot].get("draft"):
            raise ValueError(f"the reply has no '{slot}' draft")
    return data


def ensure_program_lines(draft: str) -> str:
    """Make sure every required program detail is in the draft."""
    missing = [line for line in PROGRAM_LINES if line.lower() not in draft.lower()]
    if not missing:
        return draft
    return draft.rstrip() + (
        "\n\n6-Month Hand-Hold Program:\n"
        "2 Months Live Training + 4 Months Team Support\n"
        "Only Live Workshops. No Recorded Videos."
    )


_WRONG_NAME = re.compile(r"\b(Chaubey|Choubey|Chobey|Chaube|Choubay|Chaubay)\b", re.I)


def fix_name(text: str) -> str:
    """Sunny's surname is always spelled Choby."""
    return _WRONG_NAME.sub("Choby", text)


def fit_length(draft: str, pitch: bool = False) -> str:
    """Keep a post under LinkedIn's limit, cutting at a paragraph break if needed."""
    if len(draft) <= MAX_CHARS:
        return draft
    room = MAX_CHARS - (200 if pitch else 0)  # space for the program lines
    cut = draft[:room].rfind("\n\n")
    draft = draft[: cut if cut > 0 else room].rstrip()
    return ensure_program_lines(draft) if pitch else draft


def fix_card(card) -> dict:
    """Apply the name fix to every text field of an image card."""
    def walk(v):
        if isinstance(v, str):
            return fix_name(v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v
    return walk(card if isinstance(card, dict) else {})


def format_draft(slot: str, post: dict) -> str:
    return (
        f"📝 {LABELS[slot]}\n"
        f"━━━━━━━━━━━━━━━\n\n"
        f"{post['draft']}\n\n"
        f"━━━━━━━━━━━━━━━\n"
        f"Angle: {post.get('angle', '')}"
    )


def slots(state: dict) -> list[str]:
    """Today's post slots in posting order (the video slot only when a video was picked)."""
    return [s for s in POST_TIMES if s in state.get("posts", {})]


def format_question(data: dict) -> str:
    sources = "\n".join(
        f"{i}. {s.get('title', '')}\n   {s.get('url', '')}"
        for i, s in enumerate(data.get("sources", []), 1)
    )
    names = slots(data)
    times = "\n".join(f"{SHORT[s]} → {TIME_TEXT[s]}" for s in names)
    return (
        f"✅ Ye {len(names)} draft ready hain, post kar dun?\n\n"
        f"{times}\n\n"
        f"Idea yahan se liya (copy nahi kiya):\n{sources}\n\n"
        "👉 Reply YES ya NO"
    )


def write_video_caption(v: dict) -> str:
    """English LinkedIn caption for a reel the Mac uploaded without one."""
    prompt = f"""Write a LinkedIn caption for a short vertical video (reel) on {PROFILE['name']}'s
LinkedIn profile. {PROFILE['name']} (always spelled C-H-O-B-Y) is an export consultant who helps
new Indian exporters get their first export order. The video is in Hindi; the caption must be
in simple, clear English only (no Hindi or Hinglish words).

Video type: {v.get('kind', 'lesson')} ("lesson" = advice from a coaching session,
"testimonial" = a real client describing his own experience, "dexon" = a Dexon International
explainer reel). What the video says (may be an automatic transcript with errors, or the
original Hinglish Instagram caption):
---
{v.get('context', '')[:4000]}
---
Rules:
- First line: a short hook, max 12 words.
- Then 3-6 short lines with the real lesson. Only say what the video actually says. Do not
  invent numbers, names, results or promises. If the transcript is unclear, stay general.
- Testimonial: make clear it is the client's own experience; never promise the same result.
- No offer of sheets, lists or DMs for comments. No mention of any paid program or workshop.
- Then the line "(Video in Hindi)", then ONE simple question for comments (the only question in the caption), then 3-5 hashtags.
- Under 900 characters. Reply with ONLY the caption text."""
    cmd = [find_claude(), "-p", prompt, "--output-format", "json",
           "--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit", "WebSearch", "WebFetch",
           "--no-session-persistence"]
    env = os.environ.copy()
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("CLAUDECODE", None)
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=HERE, timeout=600)
    result = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
    text = str(result.get("result", "")).strip()
    if proc.returncode != 0 or result.get("is_error") or not text:
        raise RuntimeError(f"Could not write the video caption: {(proc.stderr or text)[-500:]}")
    if v.get("credits"):
        text += "\n\n" + v["credits"]
    return text[:2900]


def _cut(text: str, n: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(" ,.!-") + "…"


def youtube_text_fallback(v: dict) -> dict:
    """Title / description / tags from the reel's own words only (no Claude)."""
    ctx = v.get("context", "").strip()
    lines = [l.strip() for l in ctx.splitlines() if l.strip()] or [v.get("id", "").replace("_", " ")]
    hook = next((l.split(":", 1)[1].strip() for l in lines if l.startswith("Hook:")), "")
    spoken = next((l.split(":", 1)[1].strip() for l in lines if l.startswith("Spoken:")), "")
    parts = [x.strip() for x in spoken.split(" / ") if x.strip()]
    rows = [" ".join(parts[i:i + 3]) for i in range(0, min(len(parts), 15), 3)]
    desc = "\n".join(r[0].upper() + r[1:] for r in rows)
    if not hook and not spoken and v.get("caption"):  # only the English LinkedIn caption is known
        cap = [l for l in v["caption"].splitlines() if l.strip() and not l.startswith("(Video in Hindi)")]
        return {"title": _cut(v.get("title") or cap[0]), "description": "\n".join(cap[:8]),
                "tags": ["export business", "export from india", "new exporter", "export tips", "Sunny Choby"]}
    title = hook or re.sub(r"^Transcript \(automatic, may have errors\): ", "", lines[0])
    return {"title": _cut(title), "description": (desc + "\n\n" if desc else "") + "#Export #ExportBusiness #NewExporter",
            "tags": ["export business", "export from india", "new exporter", "export tips", "Sunny Choby"]}


def write_youtube_text(v: dict) -> dict:
    """YouTube Short title, description and tags (Hinglish, Roman script).
    Dexon reels reuse their approved caption (CTA + credits). Sunny Choby reels: no CTA."""
    kind = v.get("kind") or ("dexon" if v.get("id", "").lower().startswith("dexon") else
                             "testimonial" if "testimonial" in v.get("id", "") else "lesson")
    ctx = v.get("context", "")
    mac = v.get("yt") or {}
    if mac.get("title") and mac.get("description"):  # written on the Mac from the reel's own words
        return {"title": fix_name(mac["title"])[:95], "description": fix_name(mac["description"])[:4800],
                "tags": [fix_name(t)[:30] for t in mac.get("tags", [])][:10], "source": "Mac (reel ki apni lines)"}
    if not ctx and v.get("caption"):
        ctx = "English LinkedIn caption of this reel (rewrite it in Hinglish, same facts only):\n" + v["caption"]
    if kind == "dexon" and ctx and not ctx.startswith(("Transcript", "English LinkedIn")):
        first = next((l for l in ctx.splitlines() if l.strip()), v["id"])
        return {"title": fix_name(_cut(first)), "description": fix_name(ctx.strip()),
                "tags": ["export business", "export from india", "new exporter", "Dexon International", "Sunny Choby"],
                "source": "Dexon caption"}
    prompt = f"""Write the YouTube Shorts title, description and tags for one vertical reel on the
channel of {PROFILE['name']} (always spelled C-H-O-B-Y), an export coach for first-time Indian exporters.
Language: Hinglish in Roman script (no Devanagari), simple words, calm mentor voice.
Reel type: {kind} ("lesson" = advice from a coaching session, "testimonial" = a real client
describing his own experience).
What the reel says (may be an automatic transcript with errors):
---
{ctx[:4000]}
---
Rules:
- Only say what the reel says. No invented numbers, names, countries or results.
- Never promise a guaranteed order, guaranteed profit or "ghar baithe lakhon".
- Testimonial: make clear it is the client's own experience.
- NO call to action: no "book a call", no link, no "comment karo", no DM offer, no selling.
- Title: max 80 characters, a clear hook from the reel, at most one emoji, no hashtags.
- Description: 2-5 short lines with the lesson, then a blank line and 3-5 hashtags
  (for example #Export #ExportBusiness #NewExporter). Do not add #Shorts.
- Tags: 6-10 short search phrases.
Reply with ONLY JSON: {{"title": "...", "description": "...", "tags": ["..."]}}"""
    try:
        cmd = [find_claude(), "-p", prompt, "--output-format", "json",
               "--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit", "WebSearch", "WebFetch",
               "--no-session-persistence"]
        env = os.environ.copy()
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("CLAUDECODE", None)
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=HERE, timeout=600)
        result = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
        text = str(result.get("result", ""))
        data = json.loads(text[text.find("{"): text.rfind("}") + 1]) if "{" in text else {}
        if proc.returncode != 0 or result.get("is_error") or not (data.get("title") and data.get("description")):
            raise ValueError(f"exit {proc.returncode}: {text[:200] or proc.stderr[-200:]}")
        data["source"] = "Claude"
    except Exception as e:
        log(f"YouTube text from Claude failed ({str(e)[:200]}); using the reel's own lines.")
        data = youtube_text_fallback(v)
        data["source"] = "reel ki apni lines"
    title = fix_name(re.sub(r"#\w+", "", str(data["title"])).strip())[:95]
    tags = [fix_name(str(t)).strip()[:30] for t in (data.get("tags") or []) if str(t).strip()][:10]
    return {"title": title, "description": fix_name(str(data["description"]).strip())[:4800],
            "tags": tags, "source": data["source"]}


def youtube_post(v: dict) -> dict | None:
    """The YouTube Short slot for today's reel, or None when YouTube is not set up."""
    if not youtube.enabled():
        return None
    t = write_youtube_text(v)
    brand = "Dexon (CTA)" if v.get("kind") == "dexon" else "Sunny Choby (No CTA)"
    shown = (f"TITLE:\n{t['title']}\n\nDESCRIPTION:\n{t['description']}\n\n"
             f"TAGS: {', '.join(t['tags'])}\n\n{brand} | text: {t['source']}")
    return {"draft": shown, "angle": f"Same reel on YouTube: {v['id']}", "video_id": v["id"],
            "asset": v["video"], "yt_title": t["title"], "yt_description": t["description"],
            "yt_tags": t["tags"], "status": "waiting", "url": None, "error": None, "tries": 0}


def pick_video() -> dict | None:
    """Today's reel from the private videos repo, or None (never stops the drafts)."""
    if not videos.enabled():
        return None
    try:
        v, left = videos.next_video()
    except Exception as e:
        log(f"Video skipped: {e}")
        send_telegram(f"⚠️ Aaj video nahi chun paaya (baaki drafts normal hain):\n{str(e)[:500]}")
        return None
    if not v:
        send_telegram("📹 Saari videos post ho chuki hain. Nayi reels upload karo to roz video phir shuru ho jaayegi.")
        return None
    if not v.get("caption"):
        try:
            v["caption"] = write_video_caption(v)
        except Exception as e:
            log(f"Video skipped: {e}")
            send_telegram(f"⚠️ Aaj ki video ka caption nahi ban paaya (baaki drafts normal hain):\n{str(e)[:500]}")
            return None
        v["title"] = v["caption"].split("\n")[0][:200]
    if left <= 3:
        send_telegram(f"📹 Sirf {left} video aur bachi hain. Nayi reels upload kar dena.")
    try:
        yt = youtube_post(v)
    except Exception as e:  # YouTube must never stop the LinkedIn drafts
        log(f"YouTube draft skipped: {youtube.scrub(str(e))}")
        yt = None
    return {"_youtube": yt, "draft": fix_name(v["caption"]), "angle": f"Reel: {v['id']}", "video_id": v["id"],
            "asset": v["video"], "thumb": v.get("thumb"), "title": v.get("title", ""),
            "image": v.get("thumb_path"),
            "status": "waiting", "url": None, "error": None}


def cmd_preview() -> int:
    """Make today's drafts with the real research and send them to Telegram as a PREVIEW.
    Nothing is saved for approval and nothing is posted. Also checks that LinkedIn accepts the PDF."""
    data = research_and_draft()
    send_telegram("👀 PREVIEW: naye format ke drafts. Ye post NAHI honge, sirf dekhne ke liye.")
    for slot in ("problem", "solution"):
        base = os.path.join(DATA, f"preview_{slot}")
        draft = fix_name(data[slot]["draft"])
        if slot == "problem" and data[slot].get("journey"):
            send_photo(make_journey(fix_card(data[slot]["journey"]), base + ".png"), f"🖼 {SHORT[slot]}")
        elif slot == "solution" and data[slot].get("carousel"):
            pdf, _ = make_carousel(fix_card(data[slot]["carousel"]), base)
            send_document(pdf, f"📑 {SHORT[slot]}: saari slides (PDF)")
            try:
                urn = linkedin.upload_document(pdf, linkedin.person_urn())
                log(f"LinkedIn accepts the PDF carousel: {urn} (not posted)")
            except Exception as e:
                log(f"LinkedIn PDF upload failed, the slides would go as images: {e}")
        send_telegram(format_draft(slot, {"draft": draft, "angle": data[slot].get("angle", "")}))
    srcs = "\n".join(f"- {x.get('title', '')}: {x.get('url', '')}" for x in data.get("sources", []))
    send_telegram(f"Sources:\n{srcs}\n\n(Ye preview tha. Asli drafts kal 8:30 baje aayenge.)")
    return 0


def cmd_draft(dry_run: bool) -> int:
    log("Drafting 2 posts with Claude Code...")
    data = research_and_draft()
    pitch = is_pitch_day()
    posts = {}
    for slot in ("problem", "solution"):
        draft = fix_name(data[slot]["draft"])
        if pitch and slot == "solution":
            draft = ensure_program_lines(draft)
        draft = fit_length(draft, pitch and slot == "solution")
        posts[slot] = {"draft": draft, "angle": data[slot].get("angle", ""),
                       "status": "waiting", "url": None, "error": None}
        base = os.path.join(DATA, f"{now():%Y-%m-%d}_{slot}")
        if slot == "problem" and data[slot].get("journey"):
            journey = fix_card(data[slot]["journey"])
            posts[slot].update(card={"headline": journey.get("title", "")},
                               image=make_journey(journey, base + ".png"))
        elif slot == "solution" and data[slot].get("carousel"):
            car = fix_card(data[slot]["carousel"])
            pdf, pngs = make_carousel(car, base)
            posts[slot].update(card={"headline": car.get("headline", "")}, document=pdf,
                               slides=pngs, image=pngs[0])
        else:  # fallback: the simple infographic card
            card = fix_card(data[slot].get("card") or {"headline": draft.split("\n")[0]})
            posts[slot].update(card=card, image=make_card(card, base + ".png"))

    if not dry_run:
        video = pick_video()
        if video:
            yt = video.pop("_youtube", None)
            posts["video"] = video
            if yt:
                posts["youtube"] = yt

    state = {"date": now().strftime("%Y-%m-%d"), "status": "pending",
             "created_at": now().isoformat(), "sources": data.get("sources", []), "posts": posts}

    if dry_run:
        print(f"Program day: {'YES' if pitch else 'no'} | avoiding {len(recent_topics())} recent topics\n")
        for slot in posts:
            print(format_draft(slot, posts[slot]), "\n")
        print(format_question(state))
        return 0

    # Ignore any old replies so a stale YES can't approve today's drafts.
    read_replies()
    save_state(state)
    remember_topics(data)
    for slot in slots(state):
        if posts[slot].get("document"):
            send_document(posts[slot]["document"], f"📑 {SHORT[slot]}: saari slides (PDF)")
        elif posts[slot].get("image") and os.path.exists(posts[slot]["image"]):
            what = "video ka ek frame" if slot == "video" else "photo"
            send_photo(posts[slot]["image"], f"🖼 {SHORT[slot]} ki {what}")
        send_telegram(format_draft(slot, posts[slot]))
    send_telegram(format_question(state))
    log(f"{len(posts)} drafts sent to Telegram. Waiting for YES / NO.")
    return 0


# ---------------------------------------------------------------------------
# Approval + posting
# ---------------------------------------------------------------------------
def is_due(slot: str) -> bool:
    h, m = POST_TIMES[slot]
    return now() >= now().replace(hour=h, minute=m, second=0, microsecond=0)


TEST_FILE = os.path.join(DATA, "token_test.json")
TEST_POST = "Testing my LinkedIn agent ✅ Please ignore this post."


def load_test() -> dict:
    try:
        with open(TEST_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_test(test: dict) -> None:
    os.makedirs(DATA, exist_ok=True)
    tmp = TEST_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(test, f, ensure_ascii=False, indent=2)
    os.replace(tmp, TEST_FILE)


def cmd_image_check() -> int:
    """Upload a sample card to LinkedIn without posting it (checks image permission)."""
    path = make_card({"tag": "Test", "headline": "Image upload check", "points": ["Not posted"]},
                     os.path.join(DATA, "image_check.png"))
    urn = linkedin.upload_image(path, linkedin.person_urn())
    log(f"LinkedIn image upload OK (not posted): {urn.split(':')[0]}:li:image:…")
    return 0


def cmd_token_test() -> int:
    """Check the LinkedIn token without posting, then ask on Telegram before a test post."""
    read_replies()  # skip old replies so they don't approve the test
    urn = linkedin.person_urn()
    log(f"LinkedIn token OK: {urn}")
    save_test({"status": "pending", "asked_at": now().isoformat()})
    send_telegram("Token lag gaya, test karun?\n\n👉 Reply YES ya NO")
    return 0


def handle_test_reply(test: dict, word: str) -> None:
    if word in ("YES", "Y", "HAAN"):
        try:
            url = linkedin.post_text(TEST_POST)
            test.update(status="posted", url=url, posted_at=now().isoformat())
            send_telegram(f"✅ Test post LinkedIn pe live hai:\n{url}\n\nDekh lo, chaho to LinkedIn se delete kar dena.")
        except Exception as e:
            test.update(status="failed", error=str(e))
            send_telegram(f"⚠️ Test post nahi hua:\n{str(e)[:1000]}")
    else:
        test["status"] = "rejected"
        send_telegram("❌ Theek hai, test post nahi karunga.")
    save_test(test)


def handle_reply(state: dict, text: str) -> None:
    word = text.strip().upper().strip(".!")
    if word in ("YT RETRY", "RETRY YT", "YOUTUBE RETRY"):
        yt = state.get("posts", {}).get("youtube")
        if yt and yt.get("status") == "failed" and state.get("date") == now().strftime("%Y-%m-%d"):
            yt.update(status="waiting", tries=0, next_try=None, error=None)
            save_state(state)
            send_telegram("🔁 Theek hai, YouTube Short dobara try kar raha hoon.")
        else:
            send_telegram("Aaj koi failed YouTube post nahi hai.")
        return
    test = load_test()
    if test.get("status") == "pending" and word in ("YES", "Y", "HAAN", "NO", "N", "NAHI"):
        handle_test_reply(test, word)
        return
    today = now().strftime("%Y-%m-%d")
    pending = state.get("status") == "pending" and state.get("date") == today

    if word not in ("YES", "Y", "HAAN", "NO", "N", "NAHI"):
        send_telegram("Main sirf YES ya NO samajhta hoon. 🙂")
        return
    if not pending:
        send_telegram("Abhi koi draft approval ke liye pending nahi hai.")
        return

    if word in ("YES", "Y", "HAAN"):
        state["status"] = "approved"
        state["approved_at"] = now().isoformat()
        lines = [f"{SHORT[s]} " + ("abhi jaa raha hai." if is_due(s) else f"{TIME_TEXT[s]} pe jaayega.")
                 for s in slots(state)]
        send_telegram("👍 Approved!\n" + "\n".join(lines))
    else:
        state["status"] = "rejected"
        send_telegram("❌ Theek hai, aaj ke drafts post nahi honge.")
    save_state(state)


def post_due(state: dict, dry_run: bool) -> None:
    if state.get("status") != "approved" or state.get("date") != now().strftime("%Y-%m-%d"):
        return
    for slot in slots(state):
        post = state["posts"][slot]
        if post["status"] != "waiting" or not is_due(slot):
            continue
        label = SHORT[slot]
        if slot == "youtube":
            if post.get("next_try") and now().isoformat() < post["next_try"]:
                continue
            if dry_run:
                log(f"[dry-run] Would post {label} to YouTube now: {post['yt_title']}")
                continue
            post_youtube(state, post)
            save_state(state)
            continue
        if dry_run:
            log(f"[dry-run] Would post {label} to LinkedIn now.")
            continue
        try:
            image = post.get("image")
            if slot == "video":
                post["url"] = post_video(post, state)
            elif post.get("document") and os.path.exists(post["document"]):
                post["url"] = post_carousel(post)
            elif image and os.path.exists(image):
                post["url"] = linkedin.post_with_image(post["draft"], image,
                                                       post.get("card", {}).get("headline", ""))
            else:
                post["url"] = linkedin.post_text(post["draft"])
            post["status"] = "posted"
            post["posted_at"] = now().isoformat()
            send_telegram(f"🚀 {label} LinkedIn pe live hai:\n{post['url']}")
            log(f"Posted {slot}: {post['url']}")
        except linkedin.LinkedInAuthError as e:
            post["status"], post["error"] = "failed", str(e)
            send_telegram(f"⚠️ {label} post nahi hua. LinkedIn token missing ya expire ho gaya.\n"
                          f"Naya token .env mein daalo.\n\n{e}")
            log(f"LinkedIn auth error: {e}")
        except Exception as e:  # network / API errors
            post["status"], post["error"] = "failed", str(e)
            send_telegram(f"⚠️ {label} post nahi hua:\n{e}")
            log(f"LinkedIn error: {e}")
        save_state(state)


def post_carousel(post: dict) -> str:
    title = post.get("card", {}).get("headline", "")
    try:
        return linkedin.post_with_document(post["draft"], post["document"], title)
    except linkedin.LinkedInAuthError:
        raise
    except Exception as e:  # PDF posts not allowed / failed: post the slides as images
        log(f"PDF carousel failed ({e}); posting the slides as images instead.")
        return linkedin.post_with_images(post["draft"], post["slides"], title)


def cleanup_reel(state: dict) -> None:
    """Delete today's reel from GitHub once LinkedIn AND YouTube (if planned) have it."""
    posts = state.get("posts", {})
    video, yt = posts.get("video"), posts.get("youtube")
    if not video or video.get("status") != "posted" and not video.get("url"):
        return
    if yt and yt.get("status") != "posted":
        return  # YouTube still needs the file (waiting, or failed and may be retried)
    try:
        videos.delete_posted(video)
    except Exception as e:  # posting worked; cleanup can wait
        log(f"Could not delete the posted reel from GitHub: {e}")


def post_youtube(state: dict, post: dict) -> None:
    """Upload today's reel as a YouTube Short. Retries a few times, then waits for 'YT RETRY'."""
    path = os.path.join(DATA, "today_youtube.mp4")
    try:
        log(f"Downloading {post['asset']} for YouTube...")
        videos.download(post["asset"], path)
        log("Uploading the Short to YouTube...")
        vid, privacy = youtube.upload_short(path, post["yt_title"], post["yt_description"], post.get("yt_tags", []))
        post.update(status="posted", url=f"https://youtube.com/shorts/{vid}", yt_id=vid, privacy=privacy,
                    posted_at=now().isoformat(), error=None)
        note = ("" if privacy == "public" else
                "\n\n🔒 Google ne ise PRIVATE rakha hai (API audit abhi baaki hai). YouTube Studio me Public kar do.")
        send_telegram(f"🚀 YouTube Short upload ho gaya:\n{post['yt_title']}\n{post['url']}\nStatus: {privacy}{note}")
        log(f"Posted youtube: {vid} ({privacy})")
        cleanup_reel(state)
    except Exception as e:
        err = youtube.scrub(str(e))
        post["tries"] = post.get("tries", 0) + 1
        post["error"] = err
        log(f"YouTube error (try {post['tries']}): {err}")
        if post["tries"] < YT_TRIES:
            post["next_try"] = (now() + timedelta(minutes=YT_RETRY_MINUTES)).isoformat()
            send_telegram(f"⚠️ YouTube Short post nahi hua (try {post['tries']}/{YT_TRIES}).\n"
                          f"{youtube.plain_reason(e)}\nDetail: {err[:300]}\n\n"
                          f"{YT_RETRY_MINUTES} minute baad khud dobara try karunga.")
        else:
            post["status"] = "failed"
            send_telegram(f"❌ YouTube Short {YT_TRIES} baar try karke bhi post nahi hua.\n"
                          f"{youtube.plain_reason(e)}\nDetail: {err[:300]}\n\n"
                          "Dobara try karna ho to reply karo: YT RETRY")
    finally:
        if os.path.exists(path):  # keep the video out of the Actions cache
            os.remove(path)


def post_video(post: dict, state: dict) -> str:
    path = os.path.join(DATA, "today_video.mp4")
    try:
        log(f"Downloading {post['asset']}...")
        videos.download(post["asset"], path)
        log("Uploading the video to LinkedIn (can take a few minutes)...")
        url = linkedin.post_with_video(post["draft"], path, post.get("title", ""))
        videos.mark_posted(post["video_id"])
        post["url"] = url  # so cleanup_reel sees LinkedIn is done
        cleanup_reel(state)
        return url
    finally:
        if os.path.exists(path):  # keep the video out of the Actions cache
            os.remove(path)


def cmd_video_check() -> int:
    """Download the smallest reel and upload it to LinkedIn without posting (checks the setup)."""
    items = sorted(videos.manifest(), key=lambda v: v.get("bytes", 0))
    path = os.path.join(DATA, "video_check.mp4")
    try:
        videos.download(items[0]["video"], path)
        log(f"Downloaded {items[0]['video']} ({os.path.getsize(path) // 1_000_000} MB) from the videos repo.")
        urn = linkedin.upload_video(path, linkedin.person_urn())
        log(f"LinkedIn video upload works: {urn} (not posted). {len(items)} videos in the list.")
        log("Token can delete posted reels from GitHub: "
            + ("YES" if videos.can_delete() else "NO (needs Contents: Read and write)"))
        new = [v for v in items if not v.get("caption")]
        if new:
            log(f"{len(new)} reels from the Mac still need a caption. Sample for {new[-1]['id']}:")
            print(write_video_caption(new[-1]), flush=True)
    finally:
        if os.path.exists(path):
            os.remove(path)
    return 0


def cmd_youtube_check() -> int:
    """Check the YouTube login and channel, and show a sample title/description. Posts nothing."""
    ch = youtube.channel()
    log(f"YouTube connected: {ch['title']} ({ch['handle']})")
    items = videos.manifest()
    if items:
        t = write_youtube_text(next((x for x in items if x.get("yt")), items[0]))
        log(f"Sample for {items[0]['id']} (text: {t['source']}):\nTITLE: {t['title']}\n{t['description']}\nTAGS: {t['tags']}")
    send_telegram(f"✅ GitHub agent YouTube se juda hai: {ch['title']} ({ch['handle']}). Kuch post nahi kiya.")
    return 0


def cmd_check(dry_run: bool) -> int:
    state = load_state()
    for text in read_replies():
        log(f"Reply: {text!r}")
        handle_reply(state, text)
    post_due(state, dry_run)
    return 0


def should_draft() -> bool:
    """True when today's drafts have not been made or tried yet and it is drafting time."""
    t, today = now(), now().strftime("%Y-%m-%d")
    start = t.replace(hour=DRAFT_TIME[0], minute=DRAFT_TIME[1], second=0, microsecond=0)
    last = t.replace(hour=DRAFT_LAST[0], minute=DRAFT_LAST[1], second=0, microsecond=0)
    if not (start <= t < last) or load_state().get("date") == today:
        return False
    try:
        with open(ATTEMPT_FILE) as f:
            return f.read().strip() != today
    except FileNotFoundError:
        return True


WATCH_SECONDS = 50 * 60   # one GitHub run watches this long, then starts the next run
POLL_SECONDS = 30


def day_active() -> bool:
    """True while today's drafts still need a reply or an approved post is still waiting."""
    state, today = load_state(), now().strftime("%Y-%m-%d")
    if state.get("date") != today:
        return False
    if state.get("status") == "pending":
        return True
    return state.get("status") == "approved" and any(
        p.get("status") == "waiting" for p in state.get("posts", {}).values())


def cmd_watch() -> int:
    """Check Telegram every 30 s while the day is active. Prints active=true/false at the end."""
    start = time.time()
    errors = 0
    while True:
        try:
            cmd_check(False)
            errors = 0
        except Exception as e:  # a network blip must not stop the day
            errors += 1
            log(f"Check failed ({errors}), will retry: {e}")
            if errors == 10:
                try:
                    send_telegram(f"⚠️ Agent ko Telegram/LinkedIn se baar baar error aa raha hai:\n{str(e)[:500]}")
                except Exception:
                    pass
        if not day_active() or time.time() - start > WATCH_SECONDS:
            break
        time.sleep(POLL_SECONDS)
    active = day_active()
    log(f"Watch finished. Still active: {active}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"active={'true' if active else 'false'}\n")
    return 0


def cmd_auto() -> int:
    if should_draft():
        os.makedirs(DATA, exist_ok=True)
        with open(ATTEMPT_FILE, "w") as f:  # one try a day, so a failure can't loop
            f.write(now().strftime("%Y-%m-%d"))
        try:
            cmd_draft(False)
        except Exception as e:
            log(f"ERROR while drafting: {e}")
            try:
                send_telegram(f"⚠️ Aaj ke drafts nahi ban paaye:\n{str(e)[:1000]}")
            except Exception:
                pass
    return cmd_watch()


def main() -> int:
    parser = argparse.ArgumentParser(description="Sunny Choby LinkedIn agent")
    parser.add_argument("command", nargs="?", default="auto", choices=["auto", "draft", "check", "watch", "token-test", "image-check", "video-check", "youtube-check", "preview", "should-draft"])
    parser.add_argument("--dry-run", action="store_true", help="print instead of sending / posting")
    args = parser.parse_args()

    load_env_file(os.path.join(HERE, ".env"))
    try:
        if args.command == "should-draft":
            print("true" if should_draft() else "false")
            return 0
        if args.command == "image-check":
            return cmd_image_check()
        if args.command == "video-check":
            return cmd_video_check()
        if args.command == "youtube-check":
            return cmd_youtube_check()
        if args.command == "preview":
            return cmd_preview()
        if args.command == "watch":
            return cmd_watch()
        if args.command == "auto":
            return cmd_auto()
        if args.command == "token-test":
            return cmd_token_test()
        return cmd_draft(args.dry_run) if args.command == "draft" else cmd_check(args.dry_run)
    except Exception as e:
        log(f"ERROR: {e}")
        if args.command == "draft" and not args.dry_run:
            try:
                send_telegram(f"⚠️ Aaj ke drafts nahi ban paaye:\n{str(e)[:1000]}")
            except Exception:
                pass
        return 1


if __name__ == "__main__":
    sys.exit(main())

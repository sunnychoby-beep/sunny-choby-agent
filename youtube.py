"""
YouTube Shorts upload for the Sunny Choby channel (official YouTube Data API v3).

Settings (GitHub Secrets, never printed):
  YT_CLIENT_ID, YT_CLIENT_SECRET   Desktop OAuth client of the Google Cloud project "sunny-youtube-agent"
  YT_REFRESH_TOKEN                 made once on the Mac with `python3 tools/yt.py auth client_secret.json`

The reel file is the original export the Mac uploaded to the videos repo (never a re-download
from Instagram). Until Google's API audit approves the project, YouTube keeps API uploads private.
"""

import os

import requests

API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
KEYS = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")


class YouTubeError(Exception):
    pass


def enabled() -> bool:
    return all(os.environ.get(k, "").strip() for k in KEYS)


def scrub(text: str) -> str:
    """Remove every YouTube secret from a message before it goes to Telegram or the log."""
    for k in KEYS:
        v = os.environ.get(k, "").strip()
        if len(v) > 6:
            text = text.replace(v, "•••")
    return text


def _error(r: requests.Response) -> str:
    try:
        body = r.json()
        err = body.get("error")
        if isinstance(err, dict):
            reason = ((err.get("errors") or [{}])[0]).get("reason", "")
            return f"{r.status_code} {reason}: {err.get('message', '')}".strip()
        return f"{r.status_code} {err}: {body.get('error_description', '')}".strip()
    except ValueError:
        return f"{r.status_code}: {r.text[:200]}"


def access_token() -> str:
    if not enabled():
        raise YouTubeError("YouTube secrets (YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN) are missing.")
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YT_CLIENT_ID"].strip(), "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
        "refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(), "grant_type": "refresh_token"}, timeout=30)
    if r.status_code != 200:
        raise YouTubeError(scrub(f"Google login failed ({_error(r)})"))
    return r.json()["access_token"]


def channel() -> dict:
    t = access_token()
    r = requests.get(f"{API}/channels", params={"part": "snippet", "mine": "true"},
                     headers={"Authorization": f"Bearer {t}"}, timeout=30)
    if r.status_code != 200:
        raise YouTubeError(scrub(f"Channel check failed ({_error(r)})"))
    items = r.json().get("items") or []
    if not items:
        raise YouTubeError("This Google account has no YouTube channel.")
    return {"title": items[0]["snippet"]["title"], "handle": items[0]["snippet"].get("customUrl", "")}


def upload_short(path: str, title: str, description: str, tags: list[str]) -> tuple[str, str]:
    """Upload `path` as a public Short. Returns (video_id, privacy status YouTube actually set)."""
    if "#shorts" not in (title + description).lower():
        description = (description.rstrip() + "\n\n#Shorts").strip()
    meta = {"snippet": {"title": title[:100], "description": description[:4900], "categoryId": "27",
                        "tags": [t for t in tags if t][:15], "defaultLanguage": "hi", "defaultAudioLanguage": "hi"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    t = access_token()
    size = os.path.getsize(path)
    r = requests.post(UPLOAD, params={"uploadType": "resumable", "part": "snippet,status"}, json=meta, timeout=60,
                      headers={"Authorization": f"Bearer {t}", "X-Upload-Content-Length": str(size),
                               "X-Upload-Content-Type": "video/mp4"})
    if r.status_code != 200 or "Location" not in r.headers:
        raise YouTubeError(scrub(f"YouTube did not start the upload ({_error(r)})"))
    session = r.headers["Location"]
    with open(path, "rb") as f:
        up = requests.put(session, data=f, timeout=1800,
                          headers={"Authorization": f"Bearer {t}", "Content-Type": "video/mp4",
                                   "Content-Length": str(size)})
    if up.status_code not in (200, 201):
        raise YouTubeError(scrub(f"YouTube upload failed ({_error(up)})"))
    res = up.json()
    return res["id"], res.get("status", {}).get("privacyStatus", "")


def plain_reason(e: Exception) -> str:
    """One Hinglish line that says what went wrong."""
    low = str(e).lower()
    if "invalid_grant" in low or "login failed" in low:
        return ("YouTube ka login expire ya cancel ho gaya. Mac pe `python3 tools/yt.py auth client_secret.json` "
                "chala ke naya YT_REFRESH_TOKEN GitHub Secret me daalna hoga.")
    if "secrets" in low and "missing" in low:
        return "GitHub me YouTube ke secrets nahi mile."
    if "quota" in low:
        return "Aaj ka YouTube API quota khatam ho gaya."
    if "uploadlimitexceeded" in low:
        return "Channel ki aaj ki upload limit poori ho gayi."
    if "timed out" in low or "connection" in low:
        return "YouTube se connection nahi bana."
    return "YouTube ne upload mana kar diya."

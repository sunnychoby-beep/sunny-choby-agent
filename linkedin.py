"""
Post text to Sunny Choby's LinkedIn profile with the LinkedIn Posts API.

Needs in .env:
  LINKEDIN_ACCESS_TOKEN   token with scopes: openid profile w_member_social
Optional:
  LINKEDIN_PERSON_URN     urn:li:person:xxxx  (looked up automatically if missing)
  LINKEDIN_VERSION        YYYYMM API version (defaults to a recent month)
"""

import os
import re
import time
from datetime import date

import requests

API = "https://api.linkedin.com"


class LinkedInError(Exception):
    pass


class LinkedInAuthError(LinkedInError):
    """Token missing, expired or without the right permissions."""


def _token() -> str:
    token = os.environ.get("LINKEDIN_ACCESS_TOKEN", "").strip()
    if not token:
        raise LinkedInAuthError("LINKEDIN_ACCESS_TOKEN is missing in .env")
    return token


def _api_version() -> str:
    v = os.environ.get("LINKEDIN_VERSION", "").strip()
    if v:
        return v
    # LinkedIn versions are monthly (YYYYMM) and stay valid for about a year.
    # Use two months back so the version is always already released.
    today = date.today()
    y, m = today.year, today.month - 2
    if m <= 0:
        y, m = y - 1, m + 12
    return f"{y}{m:02d}"


def person_urn() -> str:
    urn = os.environ.get("LINKEDIN_PERSON_URN", "").strip()
    if urn:
        return urn
    r = requests.get(f"{API}/v2/userinfo",
                     headers={"Authorization": f"Bearer {_token()}"}, timeout=30)
    if r.status_code in (401, 403):
        raise LinkedInAuthError(f"LinkedIn token rejected ({r.status_code}). It may have expired (60 days).")
    if not r.ok:
        raise LinkedInError(f"LinkedIn userinfo failed: {r.status_code} {r.text[:300]}")
    return f"urn:li:person:{r.json()['sub']}"


# LinkedIn "little text" format: these characters must be escaped in commentary.
_RESERVED = re.compile(r"([\\|{}@\[\]()<>#*_~])")
_HASHTAG = re.compile(r"(?<![\w#])#(\w+)")


def _escape(text: str) -> str:
    return _RESERVED.sub(r"\\\1", text)


def to_little_text(text: str) -> str:
    """Escape reserved characters and turn #Words into real LinkedIn hashtags."""
    out, last = [], 0
    for m in _HASHTAG.finditer(text):
        out.append(_escape(text[last:m.start()]))
        out.append("{hashtag|\\#|" + _escape(m.group(1)) + "}")
        last = m.end()
    out.append(_escape(text[last:]))
    return "".join(out)


def _headers(json_body: bool = True) -> dict:
    h = {"Authorization": f"Bearer {_token()}", "LinkedIn-Version": _api_version(),
         "X-Restli-Protocol-Version": "2.0.0"}
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def upload_image(path: str, author: str) -> str:
    """Upload a PNG/JPG to LinkedIn. Returns the image URN (urn:li:image:...)."""
    r = requests.post(f"{API}/rest/images?action=initializeUpload",
                      json={"initializeUploadRequest": {"owner": author}},
                      headers=_headers(), timeout=30)
    if r.status_code in (401, 403):
        raise LinkedInAuthError(f"LinkedIn refused the image upload ({r.status_code}): {r.text[:300]}")
    if not r.ok:
        raise LinkedInError(f"LinkedIn image upload failed: {r.status_code} {r.text[:300]}")
    value = r.json()["value"]
    with open(path, "rb") as f:
        up = requests.put(value["uploadUrl"], data=f.read(),
                          headers={"Authorization": f"Bearer {_token()}"}, timeout=120)
    if not up.ok:
        raise LinkedInError(f"LinkedIn image upload failed: {up.status_code} {up.text[:300]}")
    urn = value["image"]
    # Wait until LinkedIn has processed the image (usually a few seconds).
    for _ in range(15):
        g = requests.get(f"{API}/rest/images/{requests.utils.quote(urn, safe='')}",
                         headers=_headers(False), timeout=30)
        if g.ok and g.json().get("status") == "AVAILABLE":
            break
        time.sleep(2)
    return urn


def upload_video(path: str, author: str) -> str:
    """Upload an MP4 to LinkedIn in parts. Returns the video URN (urn:li:video:...)."""
    size = os.path.getsize(path)
    r = requests.post(f"{API}/rest/videos?action=initializeUpload",
                      json={"initializeUploadRequest": {"owner": author, "fileSizeBytes": size,
                                                        "uploadCaptions": False, "uploadThumbnail": False}},
                      headers=_headers(), timeout=30)
    if r.status_code in (401, 403):
        raise LinkedInAuthError(f"LinkedIn refused the video upload ({r.status_code}): {r.text[:300]}")
    if not r.ok:
        raise LinkedInError(f"LinkedIn video upload failed: {r.status_code} {r.text[:300]}")
    value = r.json()["value"]
    urn, etags = value["video"], []
    with open(path, "rb") as f:
        for part in value["uploadInstructions"]:
            f.seek(part["firstByte"])
            chunk = f.read(part["lastByte"] - part["firstByte"] + 1)
            for attempt in range(3):
                try:
                    up = requests.put(part["uploadUrl"], data=chunk,
                                      headers={"Content-Type": "application/octet-stream"}, timeout=300)
                    if up.ok:
                        break
                except requests.RequestException as e:
                    up = None
                    err = e
                time.sleep(5)
            if up is None or not up.ok:
                raise LinkedInError(f"LinkedIn video part upload failed: "
                                    f"{up.status_code if up is not None else err}")
            etags.append(up.headers.get("ETag", "").strip('"'))
    fin = requests.post(f"{API}/rest/videos?action=finalizeUpload",
                        json={"finalizeUploadRequest": {"video": urn, "uploadToken": value.get("uploadToken", ""),
                                                        "uploadedPartIds": etags}},
                        headers=_headers(), timeout=60)
    if not fin.ok:
        raise LinkedInError(f"LinkedIn video finalize failed: {fin.status_code} {fin.text[:300]}")
    # LinkedIn processes the video; wait until it is ready (usually under a few minutes).
    for _ in range(60):
        g = requests.get(f"{API}/rest/videos/{requests.utils.quote(urn, safe='')}",
                         headers=_headers(False), timeout=30)
        status = g.json().get("status") if g.ok else ""
        if status == "AVAILABLE":
            return urn
        if status == "PROCESSING_FAILED":
            raise LinkedInError(f"LinkedIn could not process the video: {g.text[:300]}")
        time.sleep(10)
    raise LinkedInError("LinkedIn is still processing the video after 10 minutes.")


def post_with_video(text: str, video_path: str, title: str = "") -> str:
    """Publish a post with one video. Returns the public URL of the post."""
    author = person_urn()
    video = upload_video(video_path, author)
    return post_text(text, author=author,
                     content={"media": {"id": video, "title": (title or "Sunny Choby")[:200]}})


def upload_document(path: str, author: str) -> str:
    """Upload a PDF to LinkedIn (shown as a swipeable carousel). Returns urn:li:document:..."""
    r = requests.post(f"{API}/rest/documents?action=initializeUpload",
                      json={"initializeUploadRequest": {"owner": author}}, headers=_headers(), timeout=30)
    if r.status_code in (401, 403):
        raise LinkedInAuthError(f"LinkedIn refused the document upload ({r.status_code}): {r.text[:300]}")
    if not r.ok:
        raise LinkedInError(f"LinkedIn document upload failed: {r.status_code} {r.text[:300]}")
    value = r.json()["value"]
    with open(path, "rb") as f:
        up = requests.put(value["uploadUrl"], data=f.read(),
                          headers={"Authorization": f"Bearer {_token()}"}, timeout=300)
    if not up.ok:
        raise LinkedInError(f"LinkedIn document upload failed: {up.status_code} {up.text[:300]}")
    urn = value["document"]
    for _ in range(30):
        g = requests.get(f"{API}/rest/documents/{requests.utils.quote(urn, safe='')}",
                         headers=_headers(False), timeout=30)
        status = g.json().get("status") if g.ok else ""
        if status == "AVAILABLE":
            return urn
        if status == "PROCESSING_FAILED":
            raise LinkedInError(f"LinkedIn could not process the document: {g.text[:300]}")
        time.sleep(5)
    return urn


def post_with_document(text: str, pdf_path: str, title: str) -> str:
    """Publish a PDF carousel post. Returns the public URL of the post."""
    author = person_urn()
    doc = upload_document(pdf_path, author)
    return post_text(text, author=author, content={"media": {"id": doc, "title": (title or "Sunny Choby")[:200]}})


def post_with_images(text: str, image_paths: list[str], alt_text: str = "") -> str:
    """Publish a multi-image post (2-20 images). Returns the public URL of the post."""
    author = person_urn()
    images = [{"id": upload_image(p, author), "altText": (alt_text or "Sunny Choby")[:400]} for p in image_paths[:20]]
    return post_text(text, author=author, content={"multiImage": {"images": images}})


def post_with_image(text: str, image_path: str, alt_text: str = "") -> str:
    """Publish a post with one image. Returns the public URL of the post."""
    author = person_urn()
    image = upload_image(image_path, author)
    return post_text(text, author=author,
                     content={"media": {"id": image, "altText": (alt_text or "Sunny Choby")[:400]}})


def post_text(text: str, author: str = "", content: dict | None = None) -> str:
    """Publish a text post (optionally with media content). Returns the public URL of the post."""
    body = {
        "author": author or person_urn(),
        "commentary": to_little_text(text),
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    if content:
        body["content"] = content
    r = requests.post(
        f"{API}/rest/posts",
        json=body,
        headers=_headers(),
        timeout=30,
    )
    if r.status_code in (401, 403):
        raise LinkedInAuthError(f"LinkedIn refused the post ({r.status_code}): {r.text[:300]}")
    if r.status_code != 201:
        raise LinkedInError(f"LinkedIn post failed: {r.status_code} {r.text[:300]}")
    post_id = r.headers.get("x-restli-id", "")
    return f"https://www.linkedin.com/feed/update/{post_id}/" if post_id else "https://www.linkedin.com/in/me/recent-activity/all/"

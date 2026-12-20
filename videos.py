"""
Daily reel for LinkedIn: picks the next unposted video from the private videos repo.

The video files live as assets of the release `reels` in a PRIVATE repo
(VIDEO_REPO), with a manifest.json that gives the order and the caption of each video.
GitHub Actions reads them with the VIDEOS_TOKEN secret (a fine-grained token with
read-only Contents access to that one repo).

Which videos were already posted is kept in drafts/videos_posted.json (carried between
runs with the Actions cache, like the rest of drafts/).
"""

import json
import os

import requests

VIDEO_REPO = os.environ.get("VIDEO_REPO", "sunnychoby-beep/sunny-choby-videos")
RELEASE_TAG = "reels"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "drafts")
POSTED_FILE = os.path.join(DATA, "videos_posted.json")


class VideoError(RuntimeError):
    pass


def enabled() -> bool:
    return bool(os.environ.get("VIDEOS_TOKEN", "").strip())


def _headers(binary: bool = False) -> dict:
    token = os.environ.get("VIDEOS_TOKEN", "").strip()
    if not token:
        raise VideoError("VIDEOS_TOKEN is not set.")
    return {"Authorization": f"Bearer {token}",
            "Accept": "application/octet-stream" if binary else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def _assets() -> dict:
    r = requests.get(f"https://api.github.com/repos/{VIDEO_REPO}/releases/tags/{RELEASE_TAG}",
                     headers=_headers(), timeout=30)
    if r.status_code in (401, 403, 404):
        raise VideoError(f"Videos repo not readable ({r.status_code}). Check the VIDEOS_TOKEN secret.")
    r.raise_for_status()
    return {a["name"]: a["id"] for a in r.json().get("assets", [])}


def download(name: str, path: str, assets: dict | None = None) -> str:
    assets = assets or _assets()
    if name not in assets:
        raise VideoError(f"{name} is not in the videos release.")
    # requests drops the Authorization header when GitHub redirects to its file storage.
    with requests.get(f"https://api.github.com/repos/{VIDEO_REPO}/releases/assets/{assets[name]}",
                      headers=_headers(binary=True), stream=True, timeout=300) as r:
        r.raise_for_status()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    return path


def can_delete() -> bool:
    r = requests.get(f"https://api.github.com/repos/{VIDEO_REPO}", headers=_headers(), timeout=30)
    return r.ok and bool(r.json().get("permissions", {}).get("push"))


def delete_posted(video: dict) -> None:
    """Remove a posted reel (and its thumbnail) from the release, so GitHub only keeps unposted ones."""
    for name in (video.get("asset"), video.get("thumb")):
        if not name:
            continue
        assets = _assets()
        if name in assets:
            r = requests.delete(f"https://api.github.com/repos/{VIDEO_REPO}/releases/assets/{assets[name]}",
                                headers=_headers(), timeout=30)
            if r.status_code not in (204, 404):
                raise VideoError(f"Could not delete {name} from GitHub ({r.status_code}). "
                                 "The VIDEOS_TOKEN needs Contents: Read and write.")


def manifest(assets: dict | None = None) -> list[dict]:
    path = os.path.join(DATA, "videos_manifest.json")
    download("manifest.json", path, assets)
    with open(path) as f:
        return json.load(f)["videos"]


def posted_ids() -> list[str]:
    try:
        with open(POSTED_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def mark_posted(video_id: str) -> None:
    ids = posted_ids()
    if video_id not in ids:
        ids.append(video_id)
    os.makedirs(DATA, exist_ok=True)
    with open(POSTED_FILE, "w") as f:
        json.dump(ids, f, indent=1)


def next_video() -> tuple[dict | None, int]:
    """The next video to post (with its thumbnail downloaded) and how many are left after it."""
    assets = _assets()
    done = set(posted_ids())
    todo = [v for v in manifest(assets) if v["id"] not in done and v["video"] in assets]
    if not todo:
        return None, 0
    v = dict(todo[0])
    v["remaining"] = len(todo)
    if v.get("thumb") in assets:
        v["thumb_path"] = download(v["thumb"], os.path.join(DATA, "video_thumb.jpg"), assets)
    return v, len(todo) - 1

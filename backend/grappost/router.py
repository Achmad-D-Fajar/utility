"""Platform detection, URL validation, multi-URL parsing, and engine routing."""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

_URL_TOKEN_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)

_TWITTER_HOSTS = {
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "vxtwitter.com",
    "fxtwitter.com",
    "fixupx.com",
    "fixvx.com",
}

_INSTAGRAM_HOSTS = {
    "instagram.com",
    "www.instagram.com",
    "m.instagram.com",
    "instagr.am",
}

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
}

_GALLERY_FIRST_PLATFORMS = {"pinterest", "pixiv", "imgur", "tumblr"}

SUPPORTED_PLATFORMS = [
    ("youtube", "YouTube"),
    ("instagram", "Instagram"),
    ("twitter", "Twitter / X"),
    ("tiktok", "TikTok"),
    ("reddit", "Reddit"),
    ("facebook", "Facebook"),
    ("threads", "Threads"),
    ("pinterest", "Pinterest"),
    ("twitch", "Twitch"),
    ("soundcloud", "SoundCloud"),
    ("bilibili", "Bilibili"),
    ("vimeo", "Vimeo"),
    ("dailymotion", "Dailymotion"),
    ("bluesky", "Bluesky"),
    ("tumblr", "Tumblr"),
    ("imgur", "Imgur"),
    ("pixiv", "Pixiv"),
]


def validate_url(raw: str) -> str:
    """Validate and lightly normalize a single HTTP(S) URL."""
    url = (raw or "").strip()
    if not url:
        raise ValueError("URL cannot be empty.")
    if url.startswith("-"):
        raise ValueError("Invalid URL.")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are supported.")
    host = (parsed.hostname or "").lower()
    if not host or "." not in host and host != "localhost":
        raise ValueError("URL must include a valid domain name.")
    if host in ("localhost",) or host.startswith("127.") or host == "0.0.0.0":
        raise ValueError("Localhost URLs are not supported.")

    # Normalize proxy tweet domains to x.com for consistent extractor matching
    if host in ("vxtwitter.com", "fxtwitter.com", "fixupx.com", "fixvx.com", "mobile.twitter.com", "mobile.x.com"):
        url = urllib.parse.urlunparse(parsed._replace(netloc="x.com"))
    return url


def parse_urls(text: str) -> list[str]:
    """Extract deduplicated valid HTTP(S) URLs from single or multi-line input."""
    candidates = _URL_TOKEN_RE.findall(text or "")
    seen: set[str] = set()
    out: list[str] = []
    for raw in candidates:
        cleaned = raw.rstrip(".,);]")
        try:
            valid = validate_url(cleaned)
        except ValueError:
            continue
        if valid not in seen:
            seen.add(valid)
            out.append(valid)
    return out


def _host_matches(host: str, *domains: str) -> bool:
    for d in domains:
        if host == d or host.endswith("." + d):
            return True
    return False


def detect_platform(url: str) -> dict[str, Any]:
    """Classify URL into a known platform key or 'other' with flags."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    query = urllib.parse.parse_qs(parsed.query)

    base = {
        "is_playlist": False,
        "has_list_param": False,
        "is_short": False,
        "is_reel": False,
        "is_post": False,
        "is_story": False,
    }

    if host in _YOUTUBE_HOSTS or host.endswith(".youtube.com"):
        is_playlist = ("list" in query and not ("v" in query and "start_radio" in query)) or path.startswith("/playlist")
        return {
            **base,
            "platform": "youtube",
            "label": "YouTube",
            "is_playlist": is_playlist and path.startswith("/playlist"),
            "has_list_param": "list" in query,
            "is_short": "/shorts/" in path,
        }

    if host in _INSTAGRAM_HOSTS or host.endswith(".instagram.com"):
        return {
            **base,
            "platform": "instagram",
            "label": "Instagram",
            "is_reel": "/reel/" in path or "/reels/" in path,
            "is_post": "/p/" in path,
            "is_story": "/stories/" in path,
        }

    if host in _TWITTER_HOSTS:
        return {**base, "platform": "twitter", "label": "Twitter / X", "is_post": "/status/" in path}

    if _host_matches(host, "tiktok.com"):
        return {**base, "platform": "tiktok", "label": "TikTok", "is_post": "/photo/" in path}
    if _host_matches(host, "reddit.com", "redd.it", "redditmedia.com"):
        return {**base, "platform": "reddit", "label": "Reddit", "is_post": "/gallery/" in path}
    if _host_matches(host, "facebook.com", "fb.watch", "fb.com"):
        return {**base, "platform": "facebook", "label": "Facebook", "is_reel": "/reel/" in path}
    if _host_matches(host, "threads.net", "threads.com"):
        return {**base, "platform": "threads", "label": "Threads", "is_post": "/post/" in path}
    if _host_matches(host, "pinterest.com", "pin.it"):
        return {**base, "platform": "pinterest", "label": "Pinterest", "is_post": True}
    if _host_matches(host, "twitch.tv"):
        return {**base, "platform": "twitch", "label": "Twitch"}
    if _host_matches(host, "soundcloud.com", "on.soundcloud.com"):
        return {**base, "platform": "soundcloud", "label": "SoundCloud"}
    if _host_matches(host, "bilibili.com", "b23.tv"):
        return {**base, "platform": "bilibili", "label": "Bilibili"}
    if _host_matches(host, "vimeo.com"):
        return {**base, "platform": "vimeo", "label": "Vimeo"}
    if _host_matches(host, "dailymotion.com", "dai.ly"):
        return {**base, "platform": "dailymotion", "label": "Dailymotion"}
    if _host_matches(host, "bsky.app"):
        return {**base, "platform": "bluesky", "label": "Bluesky", "is_post": "/post/" in path}
    if _host_matches(host, "tumblr.com"):
        return {**base, "platform": "tumblr", "label": "Tumblr", "is_post": True}
    if _host_matches(host, "imgur.com"):
        return {**base, "platform": "imgur", "label": "Imgur", "is_post": True}
    if _host_matches(host, "pixiv.net"):
        return {**base, "platform": "pixiv", "label": "Pixiv", "is_post": True}

    short_host = host[4:] if host.startswith("www.") else host
    return {**base, "platform": "other", "label": short_host or "Web"}


def choose_engine(url: str, mode: str) -> str:
    """Choose primary engine ('yt-dlp' or 'gallery-dl') for the URL and mode."""
    info = detect_platform(url)
    platform = info["platform"]
    norm_mode = (mode or "video").lower()

    if norm_mode == "transcript":
        return "yt-dlp"
    if platform in _GALLERY_FIRST_PLATFORMS:
        return "gallery-dl"
    if platform == "youtube" or platform == "soundcloud":
        return "yt-dlp"
    if platform == "instagram":
        if norm_mode == "post" or info["is_post"] or info["is_story"]:
            return "gallery-dl"
        return "yt-dlp"
    if platform == "reddit":
        if norm_mode == "post" or info["is_post"]:
            return "gallery-dl"
        return "yt-dlp"
    if norm_mode == "post":
        return "gallery-dl"
    return "yt-dlp"

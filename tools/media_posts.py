"""Read native video posts from an unformatted X search timeline."""

from email.utils import parsedate_to_datetime
from html import unescape
import re
from urllib.parse import urlsplit


def _get(obj, *keys):
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _count(value, default=0):
    raw = str(value).strip().replace(",", "")
    return int(raw) if re.fullmatch(r"[0-9]{1,20}", raw) else default


def _items(data):
    root = data.get("data", data)
    root = _get(root, "data") or root
    instructions = _get(root, "search_by_raw_query", "search_timeline", "timeline", "instructions")
    for block in instructions or []:
        for entry in (_get(block, "entries") or []) + [_get(block, "entry")]:
            content = _get(entry, "content") or {}
            if _get(content, "promotedMetadata"):
                continue
            yield _get(content, "itemContent")
            for child in _get(content, "items") or []:
                yield _get(child, "item", "itemContent")
        for child in _get(block, "moduleItems") or []:
            yield _get(child, "item", "itemContent")


def _video(legacy, post_id, author_id):
    media = _get(legacy, "extended_entities", "media") or _get(legacy, "entities", "media") or []
    for item in media:
        if _get(item, "type") != "video":
            continue
        owner = _get(item, "additional_media_info", "source_user")
        owners = [
            item.get("source_user_id_str"), item.get("source_user_id"),
            _get(owner, "id_str") or _get(owner, "rest_id") or _get(owner, "id"),
            _get(item, "source_user_results", "result", "rest_id"),
        ]
        origin = item.get("source_status_id_str") or item.get("source_status_id")
        link = re.search(r"/status/(\d+)", str(item.get("expanded_url") or ""))
        if any(str(uid) != author_id for uid in owners if uid):
            continue
        if (origin and str(origin) != post_id) or (link and link[1] != post_id):
            continue
        variants = {}
        for variant in _get(item, "video_info", "variants") or []:
            if _get(variant, "content_type") != "video/mp4":
                continue
            url = str(variant.get("url") or "")
            if not url.startswith("https://video.twimg.com/") or not urlsplit(url).path.endswith(".mp4"):
                continue
            variants[url] = _count(variant.get("bitrate"))
        if variants:
            proof = "self-media" if any(owners) else "native"
            duration = _count(_get(item, "video_info", "duration_millis")) / 1000
            return sorted(variants, key=variants.get, reverse=True), duration, proof
    return None


def parse(data: dict) -> list[dict]:
    """Only walk timeline items, never nested quotes or reposts."""
    results = {}
    for item in _items(data):
        if _get(item, "promotedMetadata"):
            continue
        raw = _get(item, "tweet_results", "result")
        post = _get(raw, "tweet") or raw
        legacy = _get(post, "legacy")
        author = _get(post, "core", "user_results", "result")
        if not isinstance(legacy, dict) or not isinstance(author, dict):
            continue
        if any(post.get(k) or legacy.get(k) for k in (
            "retweeted_status_result", "retweeted_status", "retweeted_status_id_str",
            "quoted_status_result", "quoted_status_id_str", "quoted_status_id", "is_quote_status",
        )) or str(legacy.get("full_text") or "").startswith("RT @"):
            continue
        pid = str(post.get("rest_id") or legacy.get("id_str") or "")
        uid = str(author.get("rest_id") or legacy.get("user_id_str") or "")
        handle = _get(author, "core", "screen_name") or _get(author, "legacy", "screen_name")
        if not pid.isdigit() or not uid.isdigit() or pid in results or not handle:
            continue
        if str(legacy.get("user_id_str") or uid) != uid:
            continue
        video = _video(legacy, pid, uid)
        if not video:
            continue
        urls, duration, proof = video
        try:
            created = int(parsedate_to_datetime(str(legacy.get("created_at"))).timestamp())
        except (TypeError, ValueError, OverflowError):
            created = ((int(pid) >> 22) + 1288834974657) // 1000
        text = _get(post, "note_tweet", "note_tweet_results", "result", "text") or legacy.get("full_text") or ""
        location = _get(author, "location", "location") or _get(author, "legacy", "location") or ""
        results[pid] = {
            "platform": "x", "id": pid, "handle": handle,
            "title": re.sub(r"https?://t\.co/\w+", "", unescape(text)).strip(),
            "name": _get(author, "core", "name") or _get(author, "legacy", "name") or handle,
            "bio": _get(author, "legacy", "description") or "", "country": location,
            "fans": _count(_get(author, "legacy", "followers_count"), None),
            "likes": _count(legacy.get("favorite_count")), "comments": _count(legacy.get("reply_count")),
            "shares": _count(legacy.get("retweet_count")), "views": _count(_get(post, "views", "count")),
            "created": created, "duration": duration, "url": f"https://x.com/{handle}/status/{pid}",
            "media": urls, "proof": proof,
        }
    return list(results.values())

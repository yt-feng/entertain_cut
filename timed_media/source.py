"""Discover, validate and download original uploads from a configured media feed."""
from __future__ import annotations

import json
import math
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx


def _number(value):
    return int(value) if re.fullmatch(r"[0-9]{1,14}", str(value)) else 0


def _walk(data, stop=None):
    if isinstance(data, list):
        for item in data:
            yield from _walk(item, stop)
    elif isinstance(data, dict):
        yield data
        if stop is None or stop not in data:
            for item in data.values():
                yield from _walk(item, stop)


def _request(client, endpoint, **params):
    """Retry a short transient failure without logging query strings or responses."""
    if not endpoint.startswith("https://"):
        return {}
    for tries in range(2):
        try:
            response = client.get(endpoint, params=params)
            if response.status_code == 200:
                body = response.json()
                if not isinstance(body, dict):
                    return {}
                status = _number(body.get("code", 200))
                if status == 200:
                    return body
            else:
                status = response.status_code
            if status in (401, 402):
                raise RuntimeError("feed_auth")
            if status not in (408, 429) and status < 500:
                return {}
        except (httpx.HTTPError, ValueError):
            pass
        if not tries:
            time.sleep(1)
    return {}


def _parse(body, cfg):
    # Do not descend into quoted or embedded records inside a rejected record.
    key = cfg["id_field"]
    for item in _walk(body, stop=key):
        post_id = str(item.get(key, ""))
        if not re.fullmatch(r"[0-9]{8,26}", post_id):
            continue
        flags = ("is_ads", "is_repost", "is_forward", "is_duet", "is_stitch",
                 "duet_from_id", "stitch_from_id", "repost_from_id", "forward_item_id")
        if (item.get("image_post_info") or item.get("forward_item")
                or any(item.get(k) not in (None, "", "0", 0, False) for k in flags)):
            continue
        user, video, stats = (item.get(k) for k in ("author", "video", "statistics"))
        if not all(isinstance(v, dict) and v for v in (user, video, stats)):
            continue
        handle = str(user.get("unique_id") or "")
        if not re.fullmatch(r"[A-Za-z0-9._]{1,64}", handle):
            continue
        links = []
        variants = video.get("bit_rate")
        addresses = [video.get("play_addr")]
        if isinstance(variants, list):
            addresses.extend(b.get("play_addr") for b in variants if isinstance(b, dict))
        addresses.append(video.get("download_addr"))
        for address in addresses:
            if isinstance(address, dict) and isinstance(address.get("url_list"), list):
                links.extend(url for url in address["url_list"] if isinstance(url, str) and url)
        if not links:
            continue
        yield dict(
            id=post_id, handle=handle, uid=str(user.get("uid") or ""),
            title=str(item.get("desc") or "")[:2000], bio=str(user.get("signature") or "")[:500],
            post_region=str(item.get("region") or "").upper(), fans=_number(user.get("follower_count")),
            likes=_number(stats.get("digg_count")), comments=_number(stats.get("comment_count")),
            shares=_number(stats.get("share_count")), views=_number(stats.get("play_count")),
            created=_number(item.get("create_time")), duration=_number(video.get("duration")) / 1000,
            media=list(dict.fromkeys(links)), url=cfg["post_url"].format(handle=handle, id=post_id),
        )


def _matches(row, cfg, now):
    text = " ".join(row["title"].split())
    return (
        0 <= now - row["created"] <= cfg["max_days"] * 86400
        and cfg["min_duration"] <= row["duration"] <= cfg["max_duration"]
        and row["post_region"] in cfg["countries"] and row["fans"] <= cfg["max_fans"]
        and row["likes"] >= cfg["likes"] and row["comments"] >= cfg["comments"]
        and row["views"] >= cfg["min_views"]
        and re.search(cfg["language"], text)
        and not re.search(cfg["skip"], text, re.I)
        and re.search(cfg["allow"], text + " " + row["bio"], re.I)
    )


def _fans(client, cfg, row):
    body = _request(client, cfg["profile_url"], unique_id=row["handle"])
    for account in _walk(body.get("data")):
        if str(account.get("unique_id")).casefold() != row["handle"].casefold():
            continue
        if row["uid"] and account.get("uid") and row["uid"] != str(account["uid"]):
            continue
        followers = _number(account.get("follower_count"))
        if followers:
            return followers
    return 0


def _verified(client, cfg, row):
    body = _request(client, cfg["country_url"], username=row["handle"])
    for account in _walk(body.get("data")):
        country = str(account.get("country") or "").upper()
        if not country or country != row["post_region"] or country not in cfg["countries"]:
            continue
        name = str(account.get("username") or account.get("unique_id") or "")
        uid = str(account.get("user_id") or account.get("uid") or "")
        if (name and name.casefold() != row["handle"].casefold()) or (
                uid and row["uid"] and uid != row["uid"]):
            continue
        if name or (uid and uid == row["uid"]):
            return country
    return None


def _score(row, cfg):
    fresh = 1 / (1 + row["age"] / 72)
    original = 1.7 if re.search(cfg["own"], row["title"], re.I) else 1.0
    interaction = row["likes"] + 2 * row["comments"] + 3 * row["shares"]
    reach = min(200, row["views"] / row["fans"])
    return fresh * original * math.sqrt(interaction) * min(15, row["ratio"]) ** .35 * reach ** .15


def _search_window(cfg, attempt):
    """Keep the first pass, then rotate each group through the weighted regions."""
    groups, regions = cfg["groups"], cfg["search_regions"]
    cycle, group = divmod(attempt, len(groups))
    start = group % len(regions)
    order = regions[start:] + regions[:start]
    laps, slot = divmod(cycle, len(order))
    region = order[slot]
    # Each repeat of this group and region should visit a new page, including
    # repeated slots in a weighted list. The persisted attempt spans retries.
    page = laps * order.count(region) + order[:slot].count(region)
    return groups[group], region, page * cfg["page_size"]


def discover(cfg, key, attempt, excluded_ids, excluded_handles, *, progress=None):
    """Yield ranked, region-checked candidates. Attempts start at zero."""
    if not key:
        raise ValueError("Missing feed credential")
    if attempt > 0:
        cfg = {**cfg, **cfg.get("fallback", {})}
    terms, region, offset = _search_window(cfg, attempt)
    now = int(time.time())
    seen = set(map(str, excluded_ids))
    skipped = {name.casefold() for name in excluded_handles}
    candidates = []
    seen_rows = 0
    headers = {"Authorization": "Bearer " + key}
    with httpx.Client(timeout=15, headers=headers, follow_redirects=False) as client:
        def query(pair):
            index, keyword = pair
            body = _request(client, cfg["search_url"], keyword=keyword, offset=offset,
                            count=cfg["page_size"], region=region,
                            sort_type=1 if index % 3 else 0,
                            publish_time=1 if index < 2 else cfg["max_days"])
            return list(_parse(body, cfg))

        with ThreadPoolExecutor(max_workers=2) as pool:
            for rows in pool.map(query, enumerate(terms)):
                seen_rows += len(rows)
                if progress:
                    progress("search", scanned=seen_rows)
                for row in rows:
                    if row["id"] in seen or row["handle"].casefold() in skipped:
                        continue
                    if _matches(row, cfg, now):
                        candidates.append(row)
                        seen.add(row["id"])

        if progress:
            progress("profiles", scanned=seen_rows, candidates=len(candidates))
        profiles, eligible = {}, []
        for row in sorted(candidates, key=lambda r: r["likes"], reverse=True):
            if not row["fans"]:
                name = row["handle"].casefold()
                if name not in profiles and len(profiles) < cfg["max_profiles"]:
                    if progress:
                        progress("profiles", checked=len(profiles))
                    profiles[name] = _fans(client, cfg, row)
                row["fans"] = profiles.get(name, 0)
            if not 0 < row["fans"] <= cfg["max_fans"]:
                continue
            row["ratio"] = row["likes"] / row["fans"]
            if row["ratio"] < cfg["ratio"]:
                continue
            row["age"] = (now - row["created"]) / 3600
            eligible.append(row)

        checks = 0
        for row in sorted(eligible, key=lambda r: _score(r, cfg), reverse=True):
            if checks >= cfg["max_accounts"]:
                break
            name = row["handle"].casefold()
            if name in skipped:
                continue
            skipped.add(name)
            checks += 1
            if progress:
                progress("verification", eligible=len(eligible), checked=checks)
            country = _verified(client, cfg, row)
            if country:
                yield dict(row, country=country)


def _allowed(url, hosts):
    if url.scheme != "https" or url.userinfo or url.port not in (None, 443):
        return False
    return any(url.host == value or url.host.endswith("." + value) for value in hosts if value)


def _probe(path, cfg):
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
         "mov,mp4,m4a,3gp,3g2,mj2", "-show_entries",
         "stream=codec_type,width,height:format=duration", "-of", "json", str(path)],
        stderr=subprocess.DEVNULL, timeout=12)
    data = json.loads(raw)
    duration = float(data.get("format", {}).get("duration", 0))
    streams = data.get("streams", [])
    return (cfg["min_duration"] <= duration <= cfg["max_duration"] + .25
            and any(s.get("codec_type") == "audio" for s in streams)
            and any(s.get("codec_type") == "video" and s.get("width") and s.get("height")
                    for s in streams))


def _download(client, link, path, cfg):
    url = httpx.URL(link)
    for _ in range(5):
        if not _allowed(url, cfg["media_hosts"]):
            break
        with client.stream("GET", url) as response:
            if response.is_redirect and response.next_request:
                url = response.next_request.url
                continue
            response.raise_for_status()
            if _number(response.headers.get("content-length")) > cfg["max_bytes"]:
                return False
            with path.open("wb") as output:
                for block in response.iter_bytes(65536):
                    if output.tell() + len(block) > cfg["max_bytes"]:
                        return False
                    output.write(block)
            return bool(path.stat().st_size and _probe(path, cfg))
    return False


def fetch(row, destination: Path, cfg):
    """Keep the API key out of asset requests and publish a complete file atomically."""
    destination = Path(destination)
    with TemporaryDirectory(dir=destination.parent) as temp, httpx.Client(
            timeout=25, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=False) as client:
        path = Path(temp) / "source.mp4"
        links = row["media"][:5]
        for link in links + links[:1]:
            try:
                if _download(client, link, path, cfg):
                    path.replace(destination)
                    return True
            except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, subprocess.SubprocessError):
                continue
    return False

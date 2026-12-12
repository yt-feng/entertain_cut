"""Select and sample video records for review."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit

import httpx
import run_douyin_tikhub_daily as dy


def count(value):
    text = str(value).strip()
    return int(text) if re.fullmatch(r"[0-9]{1,12}", text) else None


def topic(title, cfg):
    if re.search(cfg["skip"], title, re.I):
        return None
    body = re.sub(r"#[^#\s]+", " ", title)
    for name, pattern in cfg["groups"].items():
        if re.search(pattern, body, re.I):
            return name
    return None


def prioritize(item, now):
    age = (now - item["create_time"]) / 3600
    impact = item["like_count"] + 2 * item["comment_count"] + 3 * item["share_count"] + item["collect_count"]
    return math.log1p(impact) - math.log(6 + age) * .8


def profile_count(data, author):
    record = data.get("data") or {}
    if not isinstance(record, dict):
        return None
    user = record.get("user") or record.get("user_info") or record
    if not isinstance(user, dict):
        return None
    pairs = [(str(user[k]), str(author[k])) for k in ("uid", "sec_uid")
             if user.get(k) and author.get(k)]
    if not pairs or any(a != b for a, b in pairs):
        return None
    return count(user.get("follower_count"))


def valid(item, fans, cfg):
    return (fans is not None and 0 < fans <= cfg["max_fans"]
            and item["like_count"] >= max(cfg["likes"], fans * cfg["ratio"])
            and item["comment_count"] >= cfg["comments"])


def find(client, cfg, report):
    now = int(time.time())
    info = {}
    endpoint, used = "video_v2", 0
    pool, seen = [], set()
    stats = Counter()
    report["counts"] = stats
    for idx, keyword in enumerate(cfg["terms"][:15]):
        if used >= 15:
            break
        payload = dict(keyword=keyword, cursor=0, sort_type="1",
                       publish_time=dy.resolve_publish_time_filter(24 if idx < 8 else cfg["window"]),
                       filter_duration="0", content_type="1", search_id="", backtrace="")
        result = dy.request_tikhub_search(client, payload, keyword=keyword, page=1,
                  preferred_endpoint=endpoint, request_count=used, max_search_requests=15,
                  retry_attempts=1, run_info=info)
        used = result["request_count"]
        if result.get("fatal"):
            stats["provider_error"] += 1
            break
        if not result.get("data"):
            continue
        endpoint = result["endpoint"]
        stats["searches"] += 1
        for raw in dy.iter_aweme_infos(result["data"]):
            item = dy.normalize_aweme(raw, keyword, Path("."))
            ident = item["aweme_id"]
            if not re.fullmatch(r"\d{10,24}", ident) or ident in seen:
                continue
            seen.add(ident)
            stats["records"] += 1
            if not 0 <= now - item["create_time"] <= cfg["window"] * 3600:
                continue
            stats["recent"] += 1
            if item["like_count"] < cfg["likes"] or item["comment_count"] < cfg["comments"]:
                continue
            stats["engaged"] += 1
            group = topic(item["title"], cfg)
            if not group or not item["author"]:
                continue
            stats["matched"] += 1
            if item["media_rejection_reason"] or not item["download_urls"] or not 8000 <= item["duration_ms"] <= 480000:
                continue
            item["group"] = group
            item["url"] = f"https://www.douyin.com/video/{ident}"
            item["width"] = count(raw["video"].get("width"))
            item["height"] = count(raw["video"].get("height"))
            pool.append((item, raw["author"]))
    report["calls"] = used
    report["responses"] = dict(Counter((a["outcome"] + str(a.get("http_status", "")))
                                    for a in info.get("tikhub_attempts", [])))
    stats["video"] = len(pool)
    pool.sort(key=lambda pair:prioritize(pair[0], now), reverse=True)
    cache, accepted = {}, []
    for item, author in pool:
        fans = count(author.get("follower_count"))
        uid = author.get("sec_uid")
        if fans is not None and fans > cfg["max_fans"]:
            stats["large"] += 1
            continue
        if not fans and uid:
            if uid not in cache and stats["lookups"] < 22:
                stats["lookups"] += 1
                try:
                    response = client.get("https://api.tikhub.io/api/v1/douyin/app/v3/handler_user_profile",
                                          params={"sec_user_id":uid})
                    stats[f"http_{response.status_code}"] += 1
                    cache[uid] = profile_count(response.json(), author)
                except (ValueError, httpx.HTTPError):
                    cache[uid] = None
            fans = cache.get(uid)
        if not fans:
            stats["unknown"] += 1
            continue
        stats["measured"] += 1
        if not valid(item, fans, cfg):
            continue
        item["fans"] = fans
        item["ratio"] = round(item["like_count"] / fans, 4)
        item["score"] = round(prioritize(item, now) + 1.7*math.log1p(min(item["ratio"], 30)), 3)
        accepted.append(item)
    selected, authors, titles = [], set(), set()
    for item in sorted(accepted, key=lambda r:r["score"], reverse=True):
        key = re.sub(r"\W", "", item["title"].split("#")[0]).casefold()[:24]
        if item["author"] in authors or (key and key in titles):
            continue
        authors.add(item["author"])
        titles.add(key)
        selected.append(item)
    report["timestamp"] = datetime.fromtimestamp(now, timezone.utc).isoformat()
    report["candidates"] = [{k:v for k,v in item.items()
                             if k not in {"download_urls","source_file","source_keyword"}} for item in selected]
    return selected


def download(item, target):
    with httpx.Client(timeout=30, headers={"Referer":"https://www.douyin.com/",
                     "User-Agent":"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/132.0.0.0 Safari/537.36"}) as client:
        for url in item["download_urls"][:5]:
            try:
                for redirect in range(4):
                    host = urlsplit(url).hostname or ""
                    if not host.endswith((".douyinvod.com", ".douyin.com", ".snssdk.com", ".bytecdn.cn",
                                          ".amemv.com", ".iesdouyin.com", ".douyinpic.com", ".bytedance.com")):
                        break
                    with client.stream("GET", url) as response:
                        if response.is_redirect:
                            url = str(response.next_request.url)
                            continue
                        response.raise_for_status()
                        with target.open("wb") as stream:
                            for chunk in response.iter_bytes():
                                if stream.tell() + len(chunk) > 180*1024*1024:
                                    raise ValueError("Size limit")
                                stream.write(chunk)
                        dy.validate_downloaded_video(target)
                        return True
                    break
            except (httpx.HTTPError, OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                pass
    target.unlink(missing_ok=True)
    return False


def collect(cfg, out):
    report = {}
    client = httpx.Client(timeout=35, headers={"Authorization": "Bearer "+os.environ["TIKHUB_API_KEY"]})
    with client:
        selected = find(client, cfg, report)
    (out/"report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    for row in selected[:8]:
        path = out.parent/"sample.mp4"
        if download(row, path):
            step = row["duration_ms"]/9000
            subprocess.run(["ffmpeg","-v","error","-i",str(path),"-vf",
                f"fps=1/{step:.3f},scale=360:270:force_original_aspect_ratio=decrease,pad=360:270:(ow-iw)/2:(oh-ih)/2,tile=3x3",
                "-q:v","3","-frames:v","1",str(out/(row["aweme_id"]+".jpg"))], timeout=80,check=False)
            path.unlink(missing_ok=True)
    if not selected:
        raise RuntimeError("No eligible records")

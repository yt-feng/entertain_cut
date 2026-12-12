"""Collect native post metadata and private review files."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit

import httpx
import media_posts


def number(n):
    return int(n) if re.fullmatch(r"[0-9]{1,14}", str(n)) else 0


def objects(data):
    if isinstance(data, list):
        for value in data:
            yield from objects(value)
    elif isinstance(data, dict):
        yield data
        for value in data.values():
            yield from objects(value)


def tt(data):
    for v in objects(data):
        key = str(v.get("aweme_id") or "")
        user, vid, stats = v.get("author"), v.get("video"), v.get("statistics")
        if not (key.isdigit() and user and vid and stats and isinstance(user,dict)):
            continue
        handle = user.get("unique_id")
        if not handle or v.get("image_post_info") or v.get("is_ads") or v.get("duet_from_id") not in (None,"0",0,""):
            continue
        media = []
        for addr in [vid.get("play_addr"), *(b.get("play_addr") for b in vid.get("bit_rate") or []),
                     vid.get("download_addr")]:
            if isinstance(addr,dict):
                media.extend(addr.get("url_list") or [])
        yield dict(platform="tiktok",id=key,handle=handle, name=user.get("nickname") or "",
            title=v.get("desc") or "",bio=user.get("signature") or "",
            country=user.get("region") or "",post_region=v.get("region") or "",
            fans=number(user.get("follower_count")), likes=number(stats.get("digg_count")),
            comments=number(stats.get("comment_count")),shares=number(stats.get("share_count")),
            views=number(stats.get("play_count")),created=number(v.get("create_time")),
            duration=number(vid.get("duration"))/1000,url=f"https://www.tiktok.com/@{handle}/video/{key}",
            media=media, proof="native", uid=str(user.get("uid") or ""))


def eligible(row, cfg):
    return (0 < (row["fans"] or 0) <= cfg["max_fans"] and row["likes"] >= cfg["likes"]
            and row["comments"] >= cfg["comments"] and row["likes"]/row["fans"] >= cfg["ratio"])


def request(client, route, **params):
    try:
        response = client.get("https://api.tikhub.io/api/v1/" + route, params=params)
        res = response.json()
        return res, str(res.get("code",response.status_code))
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        return {}, type(exc).__name__


def searches(cfg):
    today = datetime.now(timezone.utc)
    for i, query in enumerate(cfg["x"][:8]):
        date = (today-timedelta(days=3 if i<4 else 6)).date().isoformat()
        query += f" filter:native_video -filter:retweets -filter:replies -filter:quote lang:en min_faves:{cfg['likes']} since:{date}"
        yield "twitter/web_v2/fetch_search_timeline",dict(keyword=query,search_type="Top",need_format="false")
    for i, term in enumerate(cfg["tt"][:9]):
        yield "tiktok/app/v3/fetch_video_search_result",dict(keyword=term,offset=0,count=20,region="US",
                        sort_type=1 if i%3 else 0,publish_time=1 if i<3 else 7)


def find(cfg):
    now = int(time.time())
    report = dict(timestamp=now,responses=[])
    pool, seen = [], set()
    headers = {"Authorization":"Bearer "+os.environ.pop("TIKHUB_API_KEY")}
    with httpx.Client(timeout=40,headers=headers) as client:
        def query(pair):
            route,params=pair
            data,status = request(client,route,**params)
            try:
                items=list(tt(data)) if route.startswith("tiktok") else media_posts.parse(data)
            except Exception as exc:
                items=[]
                status=type(exc).__name__
            sample = list(data.get("data") or {})[:12] if isinstance(data.get("data"),dict) else []
            return items,[route.split("/")[0],status,len(items),sample]
        with ThreadPoolExecutor(max_workers=2) as queue:
            for items, summary in queue.map(query, searches(cfg)):
                report["responses"].append(summary)
                for v in items:
                    key=(v["platform"],v["id"])
                    if key in seen:
                        continue
                    seen.add(key)
                    if not (0 <= now-v["created"] <= 7*86400 and 7 <= v["duration"] <= 210
                          and v["likes"]>=cfg["likes"] and v["comments"]>=cfg["comments"]):
                        continue
                    if (v["fans"] or 0) > cfg["max_fans"] or not v["media"]:
                        continue
                    title = v["title"]
                    if re.search(cfg["skip"],title) or not re.search(cfg["allow"],title+" "+v["bio"], re.I):
                        continue
                    if not re.search("[a-zA-Z]{3,}",title) or re.search("[\u4e00-\u9fff]",title):
                        continue
                    pool.append(v)
        report.update(unique=len(seen), short=len(pool))
        pool.sort(key=lambda v:v["likes"], reverse=True)
        calls=0
        for v in pool:
            if v["platform"]!="tiktok":
                continue
            if not v["fans"] and calls<8:
                info, _ = request(client,"tiktok/app/v3/handler_user_profile",unique_id=v["handle"])
                calls+=1
                for a in objects(info):
                    if a.get("unique_id")==v["handle"] and a.get("follower_count"):
                        v["fans"]=number(a["follower_count"])
                        v["bio"]=a.get("signature") or v["bio"]
                        break
            if eligible(v,cfg) and calls<12:
                info, _ = request(client,"tiktok/app/v3/fetch_user_country_by_username",username=v["handle"])
                calls+=1
                record=info.get("data") or {}
                if isinstance(record,dict) and record.get("country") and (
                    not record.get("user_id") or str(record["user_id"])==v["uid"]):
                    v["country"]=record["country"]
                    v["proof"]+="/account-country"
        report["additional"]=calls
    rows=[]
    handles=set()
    for v in pool:
        if not eligible(v,cfg) or v["handle"] in handles or v["country"].lower() in ("cn","china","中国"):
            continue
        handles.add(v["handle"])
        v["ratio"]=round(v["likes"]/v["fans"],3)
        v["age"]=round((now-v["created"])/3600,2)
        rows.append(v)
    def rank(v):
        own = re.search(r"\b(I|my|I['’]m|our|we|built|building|invented|created)\b", v["title"],re.I)
        return ((2 if v["age"]<=72 else 1) * (3 if own else 1) * (1.8 if v["country"] else 1)
               * (1.3 if 13<=v["duration"]<=95 else 1) * v["likes"]**.5 * min(v["ratio"],15)**.45)
    return sorted(rows,key=rank,reverse=True),report


def fetch(links, path):
    domains=(".twimg.com",".tiktokcdn.com",".tiktokcdn-us.com",".tiktok.com",".tiktokv.com",
             ".tiktokcdn-eu.com",".tiktokcdn-in.com",".tiktokcdn-us.net",".tiktokv.us",".byteoversea.com")
    with httpx.Client(timeout=25,headers={"User-Agent":"Mozilla/5.0"}) as client:
        for link in links[:5]:
            try:
                url=link
                for _ in range(4):
                    parsed=urlsplit(url)
                    if parsed.scheme!="https" or not (parsed.hostname or "").endswith(domains):
                        break
                    with client.stream("GET",url) as response:
                        if response.is_redirect:
                            url=str(response.next_request.url)
                            continue
                        response.raise_for_status()
                        with path.open("wb") as target:
                            for part in response.iter_bytes():
                                if target.tell()+len(part)>140*1024*1024:
                                    raise ValueError("Too large")
                                target.write(part)
                    streams=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_entries",
                          "stream=codec_type,codec_name,width,height:format=duration","-of","json",str(path)],timeout=15))
                    track=next(s for s in streams["streams"] if s["codec_type"]=="audio")
                    pic=next(s for s in streams["streams"] if s["codec_type"]=="video")
                    return dict(codec=track["codec_name"],size=[pic["width"],pic["height"]],
                                duration=float(streams["format"]["duration"]),link=link,
                                sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            except (httpx.HTTPError,OSError,ValueError,StopIteration,KeyError,subprocess.SubprocessError):
                pass
    return {}


def review(row, out):
    name=row["id"]
    if not re.fullmatch("[0-9]{8,26}",name):
        return
    path=out.parent/f"{name}.mp4"
    try:
        meta=fetch(row["media"],path)
        if not meta:
            return
        row["file"]=meta
        base=["ffmpeg","-nostdin","-v","error","-i",str(path)]
        subprocess.run(base+["-an","-vf",f"fps=12/{meta['duration']:.4f},scale=320:240:force_original_aspect_ratio=decrease,pad=320:240:(ow-iw)/2:(oh-ih)/2,tile=4x3",
                      "-frames:v","1","-q:v","3",str(out/f"{name}.jpg")],timeout=100)
        subprocess.run(base+["-vn","-ar","24000","-ac","1","-b:a","64k",str(out/f"{name}.mp3")],timeout=80)
    except Exception as exc:
        row["issue"]=type(exc).__name__
    finally:
        path.unlink(missing_ok=True)


def collect(cfg,out):
    rows,report=find(cfg)
    with ThreadPoolExecutor(max_workers=3) as queue:
        list(queue.map(lambda v:review(v,out),rows[:12]))
    for row in rows:
        row.pop("media",None)
        row.pop("uid",None)
    report["items"]=rows
    (out/"records.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    if not rows:
        raise RuntimeError("No eligible result")


def account_context(rows):
    """Check account-region metadata separately from language and search region."""
    headers = {"Authorization":"Bearer "+os.environ.pop("TIKHUB_API_KEY")}
    result = {}
    with httpx.Client(timeout=25,headers=headers) as client:
        for row in rows[:8]:
            handle = row["handle"]
            if row["platform"] == "x":
                body,status=request(client,"twitter/web/fetch_user_about",screen_name=handle)
            elif row["platform"] == "tiktok":
                body,status=request(client,"tiktok/app/v3/fetch_user_country_by_username",username=handle)
            else:
                continue
            info={"status":status}
            for obj in objects(body.get("data")):
                for k,v in obj.items():
                    if not isinstance(v,(str,bool)) or len(str(v))>120:
                        continue
                    if re.search(r"country|based_in|location|username|screen_name|verified_date",k,re.I):
                        info[k]=v
            result[row["url"]]=info
    return result

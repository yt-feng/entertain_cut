"""Package timed subtitles without changing the source audio."""
import json
import os
import subprocess

from media_feed import account_context, eligible, fetch
from media_render import render_original


def timing(t):
    whole, ms = divmod(round(t * 1000), 1000)
    minutes, sec = divmod(whole, 60)
    return f"{minutes//60:02d}:{minutes%60:02d}:{sec:02d},{ms:03d}"


def captions(lines, duration):
    items, text = [], []
    end = 0
    for n, (a,b,phrase,mark) in enumerate(lines, 1):
        if not (end <= a < b <= duration + .05 and phrase.strip() and mark in phrase):
            raise ValueError("Invalid caption")
        b = min(duration, b)
        items.append(dict(start=a,end=b,text=phrase,keyword=mark))
        text.append(f"{n}\n{timing(a)} --> {timing(b)}\n{phrase}\n")
        end = b
    if not items:
        raise ValueError("Missing captions")
    return items, "\n".join(text)


def ff(*args, timeout=240):
    subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror",*map(str,args)],check=True,timeout=timeout)


def summary(path):
    data=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format",
                                           "-of","json",str(path)],timeout=30))
    picture=next(s for s in data["streams"] if s["codec_type"]=="video")
    sound=next(s for s in data["streams"] if s["codec_type"]=="audio")
    checksum = subprocess.check_output(["ffmpeg","-nostdin","-v","error","-i",str(path),"-map","0:a:0",
                                       "-c:a","copy","-f","hash","-hash","sha256","-"],timeout=60).decode().strip()
    return dict(duration=float(data["format"]["duration"]),audio=sound["codec_name"],checksum=checksum,
                size=[picture["width"],picture["height"]],frames=picture.get("nb_frames"),
                fps=picture["avg_frame_rate"],start=sound.get("start_time"))


def check(path, original, *, full):
    info = summary(path)
    if abs(info["duration"]-original["duration"]) > .12 or (original["frames"] and info["frames"] != original["frames"]):
        raise ValueError("Timeline mismatch")
    if original["audio"] == "aac" and info["checksum"] != original["checksum"]:
        raise ValueError("Audio mismatch")
    if info["size"] != ([1080,1920] if full else original["size"]):
        raise ValueError("Unexpected dimensions")
    thumb = ("scale=320:568" if full else
             "scale=400:280:force_original_aspect_ratio=decrease,pad=400:280:(ow-iw)/2:(oh-ih)/2")
    ff("-i",path,"-vf",f"fps=6/{info['duration']:.6f},{thumb},tile=3x2",
       "-an","-frames:v","1","-q:v","2",path.with_suffix(".jpg"))
    return info


def verified_source(cfg, row):
    context = cfg.get("verified_accounts", {}).get(row["url"], {})
    region = context.get("country")
    return bool(region and region in cfg.get("regions", [])
                and region == row.get("country") == row.get("post_region")
                and context.get("status") == "200" and context.get("username") == row["handle"])


def package(cfg, job, out):
    row=job["record"]
    if not eligible(row,cfg) or row["platform"] not in ("x","tiktok") or not job["attribution"]:
        raise ValueError("Missing attribution or ineligible source")
    if not verified_source(cfg, row):
        raise ValueError("Missing account or post confirmation")
    source=out.parent/(out.name+".mp4")
    meta=fetch([row["file"]["link"]], source)
    if meta.get("sha256")!=row["file"]["sha256"]:
        raise ValueError("Source differs from review copy")
    original=summary(source)
    cues,text=captions(job["lines"],meta["duration"])
    srt=out/"zh.srt"
    srt.write_text(text,encoding="utf-8")
    simple, framed = out/"subtitled.mp4",out/"vertical.mp4"
    # Preserve aspect ratio and keep the type within the caption safe area.
    portrait=original["size"][0] < original["size"][1]
    style="FontName=Noto Sans CJK SC,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00141110,Outline=1.2,Shadow=0"
    style+=f",FontSize={13 if portrait else 19},MarginV={job.get('margin',22)},MarginL=5,MarginR=5"
    audio = ["-c:a","copy"] if original["audio"]=="aac" else ["-c:a","aac","-b:a","256k"]
    ff("-i",source,"-map","0:v:0","-map","0:a:0","-vf",f"subtitles={srt}:force_style='{style}'",
       "-c:v","libx264","-crf","17","-preset","veryfast","-pix_fmt","yuv420p","-fps_mode:v","passthrough",
       *audio,"-map_metadata","-1","-movflags","+faststart",simple,timeout=420)
    info = {"source":original,"clean":check(simple,original,full=False)}
    if not job.get("clean_only"):
        render_original(source,framed,cues=cues,**job["layout"])
        info["vertical"]=check(framed,original,full=True)
        ff("-ss",job.get("poster",cues[0]["start"]+.3),"-i",framed,"-frames:v","1","-q:v","2",out/"cover.jpg")
    (out/"check.json").write_text(json.dumps(info,indent=2))
    source.unlink()


def produce(cfg,out):
    if cfg.get("accounts"):
        context = account_context(cfg["accounts"])
        (out/"accounts.json").write_text(json.dumps(context,ensure_ascii=False,indent=2))
    os.environ.pop("TIKHUB_API_KEY",None)
    for i, job in enumerate(cfg["clips"]):
        folder = out/str(i+1)
        folder.mkdir(mode=0o700)
        package(cfg,job,folder)

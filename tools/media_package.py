"""Produce a narrated preview and an inspection sheet."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import wave

import httpx
import numpy as np

from media_candidates import download, dy, valid
from media_render import render, mask_text
from media_voice import synthesize


def source_for(row, target: Path):
    ident = row["aweme_id"]
    if not re.fullmatch(r"\d{10,24}", ident):
        raise ValueError("Invalid selection")
    endpoints = ("app/v3/fetch_one_video_v2", "web/fetch_one_video", "app/v3/fetch_one_video")
    key = os.environ.pop("TIKHUB_API_KEY")
    with httpx.Client(timeout=35, headers={"Authorization":"Bearer " + key}) as client:
        for endpoint in endpoints:
            try:
                response = client.get("https://api.tikhub.io/api/v1/douyin/" + endpoint, params={"aweme_id":ident})
                if response.status_code in (401, 402, 403):
                    break
                response.raise_for_status()
                for raw in dy.iter_aweme_infos(response.json()):
                    item = dy.normalize_aweme(raw, "", target.parent)
                    if item["aweme_id"] == ident and not item["media_rejection_reason"]:
                        if download(item, target):
                            return
                        break
            except (httpx.HTTPError, ValueError):
                continue
    raise RuntimeError("Media unavailable")


def sheet(path, target, *, composed=False):
    crop = "crop=1080:608:0:698" if composed else "crop=iw:trunc(ih*0.315/2)*2:0:trunc(ih*0.174/2)*2"
    filt = (f"fps=2,{crop},scale=240:136,setsar=1,"
            "drawtext=fontfile=/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc:"
            "text='%{pts}':fontsize=15:fontcolor=white:x=6:y=111:box=1:boxcolor=black@0.65,"
            "tile=6x12")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-an",
                    "-vf", filt, "-frames:v", "1", "-q:v", "2", str(target)],
                   timeout=120, check=True)


def comparison(source, cuts, cues, duration, out):
    # Align both panels to the same narration beats before adding the inset.
    from PIL import Image, ImageDraw, ImageFont
    plate = Image.new("RGBA", (1080, 608))
    pen = ImageDraw.Draw(plate)
    pen.rounded_rectangle((16, 32, 180, 105), radius=10, fill=(10,30,40,255))
    face = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
    pen.text((98, 67), "AI 生成", anchor="mm", font=ImageFont.truetype(face, 36, index=2), fill=(150,234,222))
    pen.rectangle((23, 401, 348, 586), outline=(169,239,226,255), width=3)
    pen.rectangle((26, 544, 104, 583), fill=(10,30,40,255))
    pen.text((65, 562), "原片", anchor="mm", font=ImageFont.truetype(face, 26, index=2), fill=(232,255,251))
    plate.save(source.parent / "inset.png")
    parts = len(cuts)
    graph = [f"[0:v]fps=30,split={parts}" + "".join(f"[v{i}]" for i in range(parts))]
    for n, (index, first, last) in enumerate(cuts):
        end = cuts[n + 1][0] if n + 1 < parts else len(cues)
        start = cues[index]["start"] if index else 0
        stop = cues[end]["start"] if end < len(cues) else duration
        factor = (stop - start) / (last - first)
        if not 0 < factor < 4:
            raise ValueError("Invalid cut")
        graph.append(f"[v{n}]trim=start={first}:end={last},setpts=(PTS-STARTPTS)*{factor:.9f},"
                     f"fps=30,tpad=stop_mode=clone:stop_duration=1,trim=duration={stop-start:.6f}[p{n}]")
    graph.extend([
        "".join(f"[p{i}]" for i in range(parts)) + f"concat=n={parts}:v=1:a=0,split=2[main][ref]",
        "[main]crop=trunc(iw*0.9167/2)*2:trunc(ih*0.290/2)*2:(iw-ow)/2:trunc(ih*0.174/2)*2,scale=1080:608:flags=lanczos,setsar=1[panel]",
        "[ref]crop=trunc(iw*0.882/2)*2:trunc(ih*0.278/2)*2:(iw-ow)/2:trunc(ih*0.5235/2)*2,scale=320:180,setsar=1[small]",
        "[panel][small]overlay=26:404[base]",
        "[base][1:v]overlay=0:0[out]"
    ])
    result = source.parent / "cut.mp4"
    subprocess.run(["ffmpeg","-nostdin","-v","error","-i",str(source),
        "-i",str(source.parent / "inset.png"),"-filter_complex_threads","1",
        "-filter_complex",";".join(graph),"-map","[out]","-an","-r","30",
        "-c:v","libx264","-crf","15","-pix_fmt","yuv420p","-preset","veryfast",str(result)],
        check=True,timeout=160)
    subprocess.run(["ffmpeg","-v","error","-ss","7","-i",str(source),"-frames:v","1",
         "-q:v","2",str(out/"panels.jpg")], check=True,timeout=40)
    return result


def timecode(seconds):
    sec, ms = divmod(round(seconds * 1000), 1000)
    minutes, sec = divmod(sec, 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}:{sec:02d},{ms:03d}"


def check(video, duration):
    probe = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams",
                     "-of","json",str(video)]))
    picture, audio = [s for s in probe["streams"] if s["codec_type"] in ("video","audio")]
    if ((picture["width"],picture["height"],picture["codec_name"],audio["codec_name"]) != (1080,1920,"h264","aac")
            or any(abs(float(s["duration"])-duration) > .1 for s in (picture,audio))):
        raise ValueError("Unexpected format or duration")
    pcm = subprocess.check_output(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(video),
          "-map","0:a:0","-ac","1","-ar","16000","-f","f32le","pipe:1"])
    samples = np.frombuffer(pcm, dtype="<f4")
    rms = float(np.sqrt((samples**2).mean()))
    if not .005 < rms < .45:
        raise ValueError("Unexpected audio level")
    subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(video),
                    "-vf",f"fps=6/{duration:.6f},scale=360:640,tile=3x2",
                    "-an","-q:v","2","-frames:v","1",str(video.with_suffix(".jpg"))],
                   check=True,timeout=180)
    subprocess.run(["ffmpeg","-nostdin","-v","error","-i",str(video),
                    "-vn","-ac","1","-ar","24000","-b:a","96k",str(video.with_suffix(".mp3"))],
                   check=True,timeout=60)
    return dict(duration=duration, frames=picture["nb_frames"], rate=picture["avg_frame_rate"],
                rms=rms, peak=float(abs(samples).max()))


def produce(cfg, out):
    from media_bed import mix
    plan = cfg["plan"]
    row = cfg["selected"]
    if not valid(row, row.get("fans"), cfg):
        raise ValueError("Record does not meet the requirements")
    os.environ["MEDIA_FOOTER"] = cfg["footer"]
    os.environ["MEDIA_NOTICE"] = cfg["notice"]
    os.environ["MEDIA_MASK_TERMS"] = cfg["mask"]
    for line in plan["lines"]:
        if not line["keyword"] or line["keyword"] not in line["text"]:
            raise ValueError("Invalid highlight")
    source, voice, audio = [out.parent / name for name in ("input.mp4","voice.wav","mix.wav")]
    source_for(row, source)
    if plan.get("comparison"):
        sheet(source, out/"timeline.jpg")
        if cfg.get("inspect"):
            return
    cues = synthesize(plan["lines"], voice)
    mix(voice, audio, cues)
    with wave.open(str(audio),"rb") as stream:
        duration = stream.getnframes()/stream.getframerate()
    for cue in cues:
        cue["text"] = cue["text"].rstrip("，。")
    (out/"preview.srt").write_text("\n".join(
        f'{n}\n{timecode(c["start"])} --> {timecode(c["end"])}\n{mask_text(c["text"])}\n'
        for n,c in enumerate(cues,1)))
    if plan.get("comparison"):
        source = comparison(source, plan["comparison"], cues, duration, out)
    render(source, audio, out/"preview.mp4", title=plan["title"], deck=plan["deck"],
           highlights=plan["highlights"], credit=plan["credit"], cues=cues)
    summary = check(out/"preview.mp4", duration)
    sheet(out/"preview.mp4", out/"inspection.jpg", composed=True)
    subprocess.run(["ffmpeg","-v","error","-ss",str(cues[3]["start"]+.52 if len(cues)>3 else .15),
                    "-i",str(out/"preview.mp4"),"-frames:v","1","-q:v","2",str(out/"cover.jpg")],
                   check=True,timeout=40)
    (out/"details.json").write_text(json.dumps(dict(selected=row, stats=summary,
        plan=plan, cues=cues), ensure_ascii=False, indent=2))

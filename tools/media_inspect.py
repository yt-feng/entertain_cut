"""Prepare time references for editorial review."""
import json
import os
import re
import subprocess

from media_feed import account_context, fetch, request, review, tt
import httpx


def inspect(cfg,out):
    rows = cfg["accounts"]
    if any("file" not in row for row in rows):
        headers={"Authorization":"Bearer "+os.environ["TIKHUB_API_KEY"]}
        with httpx.Client(timeout=35,headers=headers) as client:
            for row in rows:
                if "file" in row or row["platform"]!="tiktok":
                    continue
                body, _ = request(client,"tiktok/app/v3/fetch_one_video_v3",aweme_id=row["id"],region="US")
                for item in tt(body):
                    if item["id"]==row["id"] and item["handle"]==row["handle"]:
                        review(item,out)
                        if "file" in item:
                            row["file"]=item["file"]
                        break
    report=account_context(rows) if os.environ.get("TIKHUB_API_KEY") else {}
    (out/"accounts.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    (out/"review.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    for row in rows:
        key=row["id"]
        if not re.fullmatch("[0-9]{10,26}",key) or "file" not in row:
            continue
        source=out.parent/f"{key}.mp4"
        meta=fetch([row["file"]["link"]],source)
        if meta.get("sha256")!=row["file"]["sha256"]:
            continue
        args=["ffmpeg","-v","error","-nostdin","-i",str(source)]
        times=cfg["frames"].get(key)
        if times:
            picks = "+".join(f"between(t\\,{t}\\,{t+.09})" for t in times)
            filt=f"fps=10,select='{picks}',scale=520:-2,tile=3x{(len(times)+2)//3}"
            subprocess.run(args+["-vf",filt,"-frames:v","1","-q:v","2",str(out/f"{key}-detail.jpg")],timeout=65)
        if key in cfg["speech"]:
            audio=out/f"{key}.wav"
            subprocess.run(args+["-vn","-ar","16000","-ac","1",str(audio)],timeout=35,check=True)
        source.unlink()
    try:
        from faster_whisper import WhisperModel
        model=WhisperModel("base.en",device="cpu", compute_type="int8",cpu_threads=3)
        for wave in out.glob("*.wav"):
            segments,_=model.transcribe(str(wave),beam_size=2,word_timestamps=True,
                                        condition_on_previous_text=False)
            words=[[round(w.start,2),round(w.end,2),w.word] for s in segments for w in s.words]
            wave.with_suffix(".json").write_text(json.dumps(words,ensure_ascii=False))
    except Exception as exc:
        (out/"asr-status.txt").write_text(type(exc).__name__)

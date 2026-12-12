"""Run an isolated preview job."""
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback


def run():
    cfg = json.loads(os.environ.pop("PREVIEW_CONFIG"))
    out = Path(os.environ["RUNNER_TEMP"]) / "results"
    out.mkdir(mode=0o700)
    success = False
    try:
        if cfg.get("mode") == "search":
            from media_feed import collect
            collect(cfg, out)
        elif "plan" in cfg:
            from media_package import produce
            produce(cfg, out)
        else:
            from media_candidates import collect
            collect(cfg, out)
        success = True
    except Exception as exc:
        frames = [(Path(frame.filename).name, frame.lineno) for frame in traceback.extract_tb(exc.__traceback__)]
        (out/"status.json").write_text(json.dumps([type(exc).__name__,frames]))
    finally:
        with subprocess.Popen(["tar", "-C", str(out), "-cf", "-", "."], stdout=subprocess.PIPE) as proc:
            subprocess.run(["age", "-r", cfg["recipient"], "-o", "result.age"], stdin=proc.stdout, check=True)
            if proc.wait():
                raise RuntimeError("Packaging failed")
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(run())

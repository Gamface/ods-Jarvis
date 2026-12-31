"""Edits made-up clips with the real Concat in a temporary folder. Run: ~/ods/data/jarvis-concat/venv/bin/python test_concat.py"""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

TMP = tempfile.TemporaryDirectory()
T = Path(TMP.name)
os.environ["JARVIS_CONCAT_PROJECTS"] = str(T / "projects")
import editor
import engine

editor.HERMES, editor.INCOMING, editor.SEND = T, [T / "in"], T / "send"
(T / "in").mkdir()
for n, src, hz in (("a", "testsrc2", 440), ("b", "smptebars", 660)):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"{src}=s=640x360:r=30:d=5", "-f", "lavfi", "-i", f"sine={hz}:d=5",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(T / f"in/{n}.mp4")], check=True)
subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=220:d=6", str(T / "in/music.mp3")], check=True)


def refuses(fn, *a, says=""):
    try:
        fn(*a)
    except Exception as e:
        assert re.search(says, str(e), re.I), f"wrong message: {e}"
        return
    raise AssertionError(f"should have refused: {a}")


def ids(text, kind):
    return re.findall(rf"- (\w+): .*?s, {kind}", text)


def length(text):
    return float(re.search(r"([\d.]+) s long", text)[1])


s = editor.create("Swing set", ["/opt/data/in/a.mp4", "/opt/data/in/b.mp4"], "9:16")
assert "1080x1920" in s and length(s) == 10, s
a, b = ids(s, "video")
refuses(editor.create, "Swing set", [], says="already")
refuses(editor.create, "Half", ["/opt/data/in/a.mp4", "/opt/data/in/none.mp4"], says="no file")
assert editor.projects() == ["Swing set"]

s = editor.edit("Swing set", [{"do": "trim", "clip": a, "cut_start": 1, "cut_end": 1}, {"do": "frame", "clip": a, "how": "fill"},
                              {"do": "title", "text": "Swing set build", "seconds": 3, "background": "#000000cc"},
                              {"do": "captions", "lines": [{"start": 0.5, "end": 2, "text": "Lay out the parts"}]},
                              {"do": "add", "file": "/opt/data/in/music.mp3", "over": True}])
assert length(s) == 8 and "Swing set build" in s and "music.mp3" in s, s
before = s
s = editor.edit("Swing set", [{"do": "sound", "clip": ids(s, "audio")[0], "volume": 0.3, "fade_out": 1}, {"do": "split", "clip": b, "at": 5},
                              {"do": "speed", "clip": a, "speed": 2}, {"do": "shape", "to": "16:9"}])
assert "1920x1080" in s and len(ids(s, "video")) == 3, s
refuses(editor.edit, "Swing set", [{"do": "remove", "clip": b}, {"do": "remove", "clip": "c999"}], says="edit 2.*none were saved")
assert editor.show("Swing set") == s                        # the good half wasn't kept either
assert editor.undo("Swing set") == before
s = editor.edit("Swing set", [{"do": "remove", "clip": ids(before, "text")[0], "close_gap": False}, {"do": "remove", "clip": a}])
assert "Swing set build" not in s, s

for bad in ("/etc/hostname", "~/.ssh/id_rsa", "/opt/data/config.yaml", "/opt/data/in/../../../etc/x.mp4", "~/Documents/x.mp4", "/opt/data/.env"):
    refuses(editor.edit, "Swing set", [{"do": "add", "file": bad}], says="isn't a|outside")
(T / "in/link.mp4").symlink_to("/etc/hostname")
refuses(editor.edit, "Swing set", [{"do": "add", "file": "/opt/data/in/link.mp4"}], says="isn't a|outside")
refuses(editor.show, "../../etc", says="no project")
inside = subprocess.run(engine.box(["sh", "-c", "ls -A ~; cat ~/.ssh/* ~/ods/data/hermes/.env ~/.config/*/* 2>/dev/null | wc -c; "
                                    f"touch ~/Videos/x ~/Music/Jarvis/x 2>/dev/null && echo WROTE; touch {engine.PROJECTS}/ok && echo ok; tail -n +3 /proc/net/dev | cut -d: -f1"]),
                        capture_output=True, text=True).stdout.split()
assert inside == ["Music", "Videos", "0", "ok", "lo"], inside

assert (T / "send" / editor.preview("Swing set", 1).rsplit("/", 1)[1]).read_bytes()[:4] == b"\x89PNG"
s = editor.export("Swing set")
assert "Finished" in s and "MEDIA:/opt/data/uploads/concat/" in s, s
out = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width:format=duration", "-of", "json",
                                 re.search(r"Finished: (.*?\.mp4)", s)[1]], capture_output=True, text=True).stdout)
assert {x["codec_type"] for x in out["streams"]} == {"video", "audio"} and float(out["format"]["duration"]) > 4, out
print("all checks passed")

"""Make new songs on another PC's graphics card through ComfyUI (ACE-Step 1.5).

Set JARVIS_COMFY_URL to the ComfyUI address in studio.env; without it, this computer is always used.
If that PC is asleep it is woken first when JARVIS_WAKE_MAC has its hardware address (Wake-on-LAN).
Anything that goes wrong raises RemoteUnavailable, and workflows.py then uses this computer.
"""

import json
import os
import random
import re
import socket
import subprocess
import time
import uuid
from pathlib import Path

import httpx

from . import audio

URL = os.environ.get("JARVIS_COMFY_URL", "").rstrip("/")
NAME = os.environ.get("JARVIS_COMFY_NAME", "GAMFace16")
TIMEOUT = float(os.environ.get("JARVIS_COMFY_TIMEOUT", "1800"))
MAC = os.environ.get("JARVIS_WAKE_MAC", "")
WAKE_WAIT = float(os.environ.get("JARVIS_WAKE_WAIT", "180"))      # for the PC to come up
APP_WAIT = float(os.environ.get("JARVIS_COMFY_WAIT", "60"))       # then for ComfyUI to answer
FILES = {"UNETLoader": ("unet_name", "acestep_v1.5_turbo.safetensors"),
         "VAELoader": ("vae_name", "ace_1.5_vae.safetensors"),
         "DualCLIPLoader": ("clip_name2", "qwen_1.7b_ace15.safetensors")}
KEYS = ["C major", "G major", "D major", "F major", "A minor", "E minor", "D minor", "C minor"]
RETRY_AFTER = 900.0                 # after a failed wake-up, don't make every job wait for another one
_gave_up = 0.0
MADE_BY: dict[str, str] = {}        # raw file -> where it was made, for the song's report


class RemoteUnavailable(RuntimeError):
    pass


def _state() -> str:
    """ready, closed (PC is on but ComfyUI isn't answering) or off (nothing answers)."""
    try:
        r = httpx.get(f"{URL}/system_stats", timeout=httpx.Timeout(15, connect=6), trust_env=False)
        return "ready" if r.status_code == 200 else "closed"
    except (httpx.ConnectTimeout, httpx.ConnectError):
        return "off"
    except httpx.HTTPError:
        return "closed"     # Tailscale on that PC picked up, but nothing is behind it


def _send_wake() -> int:
    """Send the wake-up packet on each home-network connection. Returns how many it went out on."""
    raw = bytes.fromhex(re.sub(r"[^0-9A-Fa-f]", "", MAC))
    if len(raw) != 6:
        raise RemoteUnavailable("the wake-up address is not valid")
    packet, sent = b"\xff" * 6 + raw * 16, 0
    links = json.loads(subprocess.run(["ip", "-j", "-4", "addr", "show", "up"], capture_output=True,
                                      text=True, timeout=10).stdout or "[]")
    for link in links:
        if re.match(r"lo$|docker|br-|veth|virbr|tailscale|tun|wg|zt", link.get("ifname", "")):
            continue
        for a in link.get("addr_info", []):
            if not a.get("broadcast"):
                continue
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as k:
                    k.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    k.bind((a["local"], 0))
                    for _ in range(3):
                        k.sendto(packet, (a["broadcast"], 9))
                sent += 1
            except OSError:
                continue
    return sent


def wake() -> str:
    """Make sure the other PC is on and ComfyUI answers, waking the PC if it is asleep."""
    if not URL:
        raise RemoteUnavailable("no other PC is set up: JARVIS_COMFY_URL is empty")
    state = _state()
    if state == "ready":
        return f"{NAME} is awake and ComfyUI is ready."
    if state == "off":
        if not MAC:
            raise RemoteUnavailable("it is off or asleep, and waking is switched off")
        began = last = time.monotonic()
        if not _send_wake():
            raise RemoteUnavailable("it is off or asleep, and this computer has no home-network connection to wake it on")
        while (state := _state()) == "off":
            now = time.monotonic()
            if now - began > WAKE_WAIT:
                raise RemoteUnavailable(f"it didn't wake up within {WAKE_WAIT / 60:.0f} minutes")
            if now - last > 20:
                _send_wake()
                last = now
            time.sleep(2)
        took = time.monotonic() - began
        end = time.monotonic() + APP_WAIT
        while state != "ready" and time.monotonic() < end:
            time.sleep(2)
            state = _state()
        if state == "ready":
            return f"{NAME} woke up in {took:.0f} s and ComfyUI is ready."
    raise RemoteUnavailable("it is on, but ComfyUI isn't open there")


def ready() -> str:
    """wake(), but skipped for 15 minutes after the PC failed to come up."""
    global _gave_up
    if _gave_up and time.monotonic() - _gave_up < RETRY_AFTER and _state() != "ready":
        raise RemoteUnavailable("it didn't answer a few minutes ago")
    try:
        said, _gave_up = wake(), 0.0
        return said
    except RemoteUnavailable:
        _gave_up = time.monotonic()
        raise


def _options(spec) -> list:
    return spec[0] if isinstance(spec[0], list) else (spec[1] or {}).get("options", [])


def _pick(value, allowed: list, default: str) -> str:
    """The allowed spelling of `value`, whatever its case, or the default."""
    want = str(value or "").strip().lower()
    return next((a for a in allowed if str(a).lower() == want), default)


def _workflow(c: httpx.Client, caption, lyrics, duration, bpm, key, time_signature, language, seed) -> dict:
    enc = "TextEncodeAceStepAudio1.5"
    for node, (field, name) in FILES.items():
        spec = c.get(f"/object_info/{node}").raise_for_status().json()[node]["input"]["required"][field]
        if name not in _options(spec):
            raise RemoteUnavailable(f"{name} is not installed in ComfyUI")
    spec = c.get(f"/object_info/{enc}").raise_for_status().json()[enc]["input"]["required"]
    rnd = random.Random(seed)       # ComfyUI needs a tempo and key; choose them when none is given
    if not bpm:
        m = re.search(r"\b(\d{2,3})\s*bpm\b", caption, re.I)
        bpm = int(m.group(1)) if m else rnd.randrange(84, 129, 2)
    key = _pick(key, _options(spec["keyscale"]), "") or rnd.choice(KEYS)
    return {
        "model": {"class_type": "UNETLoader", "inputs": {"unet_name": FILES["UNETLoader"][1], "weight_dtype": "default"}},
        "clip": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "qwen_0.6b_ace15.safetensors",
                 "clip_name2": FILES["DualCLIPLoader"][1], "type": "ace", "device": "default"}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": FILES["VAELoader"][1]}},
        "shift": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["model", 0], "shift": 3.0}},
        "text": {"class_type": enc, "inputs": {
            "clip": ["clip", 0], "tags": caption, "lyrics": lyrics or "[Instrumental]", "seed": seed,
            "bpm": max(10, min(300, int(bpm))), "duration": float(duration), "keyscale": key,
            "timesignature": _pick(time_signature, _options(spec["timesignature"]), "4"),
            "language": _pick(language, _options(spec["language"]), "en"),
            "generate_audio_codes": True, "cfg_scale": 2.0, "temperature": 0.85, "top_p": 0.9, "top_k": 0, "min_p": 0.0}},
        "none": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["text", 0]}},
        "empty": {"class_type": "EmptyAceStep1.5LatentAudio", "inputs": {"seconds": float(duration), "batch_size": 1}},
        "sample": {"class_type": "KSampler", "inputs": {
            "model": ["shift", 0], "positive": ["text", 0], "negative": ["none", 0], "latent_image": ["empty", 0],
            "seed": seed, "steps": 8, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "decode": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["sample", 0], "vae": ["vae", 0]}},
        "save": {"class_type": "SaveAudio", "inputs": {"audio": ["decode", 0], "filename_prefix": "jarvis-studio/song"}},
    }


def _wait(c: httpx.Client, pid: str, limit: float = TIMEOUT) -> dict:
    """The finished job's record. Rides out short network drops; cancels only our own job on timeout."""
    end, misses = time.monotonic() + limit, 0
    while time.monotonic() < end:
        time.sleep(1.5)
        try:
            rec = c.get(f"/history/{pid}").raise_for_status().json().get(pid)
            misses = 0
        except (httpx.HTTPError, ValueError):
            misses += 1
            if misses > 20:
                raise RemoteUnavailable("lost the connection") from None
            continue
        if not rec:
            continue
        status = rec.get("status") or {}
        if status.get("status_str") == "error":
            why = next((m[1].get("exception_message", "") for m in status.get("messages", [])
                        if m[0] == "execution_error"), "")
            raise RemoteUnavailable(f"ComfyUI failed: {why.strip()[:200] or 'unknown error'}")
        if status.get("completed", True):
            return rec
    try:
        c.post("/queue", json={"delete": [pid]})
        c.post("/interrupt", json={"prompt_id": pid})
    except httpx.HTTPError:
        pass
    raise RemoteUnavailable(f"not finished after {limit / 60:.0f} minutes")


def generate(caption: str, out: Path, duration: float = 30, lyrics: str | None = None, bpm: int | None = None,
             key: str | None = None, time_signature: str | None = None, language: str | None = None,
             seed: int | None = None) -> Path:
    if not URL:
        raise RemoteUnavailable("switched off")
    seed = random.randrange(2**32) if seed is None or int(seed) < 0 else int(seed)
    woke = " (woken up first)" if "woke up" in ready() else ""
    began = time.monotonic()
    try:
        with httpx.Client(base_url=URL, timeout=httpx.Timeout(60, connect=6), trust_env=False) as c:
            flow = _workflow(c, caption, lyrics, duration, bpm, key, time_signature, language, seed)
            r = c.post("/prompt", json={"prompt": flow, "client_id": uuid.uuid4().hex})
            if r.status_code != 200:
                raise RemoteUnavailable(f"ComfyUI refused the job: {r.text[:200]}")
            rec = _wait(c, r.json()["prompt_id"])
            f = next((a for o in rec.get("outputs", {}).values() for a in o.get("audio", [])), None)
            if not f:
                raise RemoteUnavailable("ComfyUI finished without a song")
            data = c.get("/view", params={k: f.get(k, "") for k in ("filename", "subfolder", "type")}).raise_for_status().content
        out.mkdir(parents=True, exist_ok=True)
        tmp, wav = out / f"remote-{uuid.uuid4().hex}.flac", out / f"remote-{uuid.uuid4().hex}.wav"
        try:
            tmp.write_bytes(data)
            audio.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp), "-c:a", "pcm_s16le", str(wav)], timeout=300)
        finally:
            tmp.unlink(missing_ok=True)
    except RemoteUnavailable:
        raise
    except Exception as e:
        raise RemoteUnavailable(f"{type(e).__name__}: {str(e)[:160]}") from None
    MADE_BY[str(wav)] = f"{NAME}'s graphics card in {time.monotonic() - began:.0f} s{woke}"
    return wav

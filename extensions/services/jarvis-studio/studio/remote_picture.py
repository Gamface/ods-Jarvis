"""Make single pictures on another PC's graphics card through ComfyUI (Z-Image Turbo).

Uses the same address, wake-up and fallback rules as remote_song.py. Book pages and explainer
scenes don't come here: they need one model for the whole project.
"""

import os
import random
import uuid

import httpx

from .remote_song import NAME, URL as _URL, RemoteUnavailable, _options, _wait, ready

URL = _URL if os.environ.get("JARVIS_REMOTE_PICTURES", "1") != "0" else ""
MODEL = "Z-Image-Turbo"
TIMEOUT = float(os.environ.get("JARVIS_PICTURE_TIMEOUT", "600"))
FILES = {"UNETLoader": ("unet_name", "z_image_turbo_bf16.safetensors"),
         "CLIPLoader": ("clip_name", "qwen_3_4b.safetensors"),
         "VAELoader": ("vae_name", "ae.safetensors")}


def _size(size: str) -> tuple[int, int]:
    """The same shape at about one megapixel, where this model draws best. Never smaller than asked."""
    w, h = (int(v) for v in size.split("x"))
    k = max(1.0, (1048576 / (w * h)) ** 0.5)
    return round(w * k / 16) * 16, round(h * k / 16) * 16


def _workflow(prompt: str, w: int, h: int, seed: int) -> dict:
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": FILES["UNETLoader"][1], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": FILES["CLIPLoader"][1], "type": "lumina2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": FILES["VAELoader"][1]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0], "seed": seed,
            "steps": 8, "cfg": 1.0, "sampler_name": "res_multistep", "scheduler": "simple", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "jarvis-studio/picture"}},
    }


def generate(prompt: str, size: str, seed: int | None = None) -> tuple[bytes, str]:
    """PNG bytes and the real size, or RemoteUnavailable."""
    if not URL:
        raise RemoteUnavailable("switched off")
    seed = random.randrange(2**32) if seed is None or int(seed) < 0 else int(seed)
    w, h = _size(size)
    try:
        ready()
        with httpx.Client(base_url=URL, timeout=httpx.Timeout(60, connect=6), trust_env=False) as c:
            for node, (field, name) in FILES.items():
                spec = c.get(f"/object_info/{node}").raise_for_status().json()[node]["input"]["required"][field]
                if name not in _options(spec):
                    raise RemoteUnavailable(f"{name} is not installed in ComfyUI")
            r = c.post("/prompt", json={"prompt": _workflow(prompt, w, h, seed), "client_id": uuid.uuid4().hex})
            if r.status_code != 200:
                raise RemoteUnavailable(f"ComfyUI refused the job: {r.text[:200]}")
            rec = _wait(c, r.json()["prompt_id"], TIMEOUT)
            f = next((i for o in rec.get("outputs", {}).values() for i in o.get("images", [])), None)
            if not f:
                raise RemoteUnavailable("ComfyUI finished without a picture")
            png = c.get("/view", params={k: f.get(k, "") for k in ("filename", "subfolder", "type")}).raise_for_status().content
        if not png.startswith(b"\x89PNG"):
            raise RemoteUnavailable("ComfyUI sent something that isn't a PNG")
    except RemoteUnavailable:
        raise
    except Exception as e:
        raise RemoteUnavailable(f"{type(e).__name__}: {str(e)[:160]}") from None
    return png, f"{w}x{h}"

"""Repurpose everything: hand each wanted output of an import to Jarvis, one at a time.

A "jarvis_draft" job runs `hermes -z` in the Hermes container with a fixed brief: read the
import, then propose the book/lead-magnet outline (import_propose) or save the show-notes /
marketing-pack draft (import_brief + import_draft). Jarvis only drafts: every part still waits
for the operator's approval, and he is told never to approve, post or send anything.

The jobs run in their own queue lane, so a long Jarvis run doesn't hold up builds and renders.
"""

import os
import subprocess

from . import importer, jobqueue

CONTAINER = os.environ.get("JARVIS_HERMES_CONTAINER", "ods-hermes")
TIMEOUT = int(os.environ.get("JARVIS_HANDOFF_TIMEOUT", "2400"))   # seconds per part

COMMON = ("Rules: only draft. Never call import_approve, never approve, post, send or publish anything; "
          "the operator approves on the dashboard. Quotes must be word for word from the source with "
          "their passage id. If a save is refused, fix what it lists and save again. When done, reply "
          "with ONE short line saying what you saved.")


def brief(name: str, out: str) -> str:
    d, pkg, meta = importer.load(name)
    label = importer.ALL_OUTPUTS[out]
    others = [f"{importer.ALL_OUTPUTS[o]}: '{p['title']}'" for o, p in meta.get("proposals", {}).items() if o != out]
    others += [f"{importer.ALL_OUTPUTS[o]}: '{t}'" for o, t in meta.get("books", {}).items() if o != out]
    if out in importer.OUTPUTS:
        lo, hi = importer.OUTPUTS[out]["chapters"]
        task = (f"Make the {label.lower()} outline for the import '{d.name}' ({pkg['title']}). "
                f"Call import_read('{d.name}') and keep reading (the reply says how to continue) until you know the "
                f"whole source. Then call import_propose('{d.name}', output='{out}', title=..., subtitle=..., "
                f"audience=..., promise=..., outline=[{{\"title\", \"summary\", \"sources\": \"s3-s9\"}}, ...]) "
                f"with {lo}-{hi} chapters, every chapter linked to the passages it uses.")
        if out == "lead_magnet":
            task += (" A lead magnet is short and practical (a guide, checklist or workbook someone gets for free) "
                     "and ends with one clear next step.")
        if others:
            task += " Give it its own title, different from: " + "; ".join(others) + "."
    else:
        task = (f"Make the {label.lower()} for the import '{d.name}' ({pkg['title']}). Call "
                f"import_brief('{d.name}', output='{out}') for the exact shape and rules, read the source with "
                f"import_read('{d.name}') (keep reading until you know it all), then save it with "
                f"import_draft('{d.name}', output='{out}', content_file=...) after writing the JSON to "
                f"/opt/data/books-inbox/{d.name[:40]}-{out}.json with write_file.")
    return task + "\n" + COMMON


def _set(name: str, out: str, **kw) -> None:
    d, pkg, meta = importer.load(name)
    meta.setdefault("handoff", {}).setdefault(out, {}).update(kw)
    importer._save_meta(d, meta)


def pending_jobs(name: str) -> dict[str, dict]:
    return {j["args"]["output"]: j for j in jobqueue.list_jobs(500)
            if j["kind"] == "jarvis_draft" and j["args"].get("name") == name and j["status"] in ("queued", "running")}


def queue(name: str, out: str, via: str = "dashboard") -> dict:
    d, pkg, meta = importer.load(name)
    out = importer._output(out)
    st = importer.part_state(meta, out)
    if st == "approved":
        raise ValueError(f"The {importer.ALL_OUTPUTS[out].lower()} is already approved.")
    busy = pending_jobs(d.name)
    if out in busy:
        return busy[out]
    if out not in meta.get("outputs", []):
        meta["outputs"].append(out)
        importer._save_meta(d, meta)
    job = jobqueue.add("jarvis_draft", f"{importer.ALL_OUTPUTS[out]}: {pkg['title'][:60]}",
                       {"name": d.name, "output": out, "seq": list(importer.ALL_OUTPUTS).index(out)}, via=via)
    _set(d.name, out, state="drafting", job=job["id"], error="")
    return job


def queue_all(name: str, via: str = "auto") -> list[dict]:
    """Queue every wanted output that isn't drafted yet (redrafts are asked for one by one)."""
    d, pkg, meta = importer.load(name)
    return [queue(d.name, r["output"], via) for r in importer.parts(meta) if r["state"] in ("todo", "failed")]


@jobqueue.handler("jarvis_draft", "Jarvis drafting")
def _job(args: dict, progress) -> str:
    name, out = args["name"], args["output"]
    label = importer.ALL_OUTPUTS[out]
    d, pkg, meta = importer.load(name)
    before = importer.part_state(meta, out)
    stamp = ((meta.get("proposals", {}).get(out) or {}).get("proposed")
             or (meta.get("drafts", {}).get(out) or {}).get("saved"))
    progress(f"Jarvis is reading the source and drafting the {label.lower()} (several minutes)", 0.1)
    try:
        r = subprocess.run(["docker", "exec", "-u", "hermes", CONTAINER, "hermes", "-z", brief(name, out)],
                           capture_output=True, text=True, timeout=TIMEOUT)
        said = (r.stdout or "").strip().splitlines()
        tail = " ".join(said[-3:])[-400:] if said else (r.stderr or "").strip()[-400:]
    except subprocess.TimeoutExpired:
        tail = f"took longer than {TIMEOUT // 60} minutes"
    d, pkg, meta = importer.load(name)
    after = importer.part_state(meta, out)
    new_stamp = ((meta.get("proposals", {}).get(out) or {}).get("proposed")
                 or (meta.get("drafts", {}).get(out) or {}).get("saved"))
    if after in ("proposed", "draft", "approved") and (new_stamp != stamp or before in ("todo", "drafting", "failed")):
        _set(name, out, state="done", error="")
        return f"{label} drafted for '{pkg['title']}': waiting for approval on the Import tab. Jarvis: {tail}"
    _set(name, out, state="failed", error=tail)
    raise RuntimeError(f"Jarvis didn't save the {label.lower()}: {tail or 'no reply'}")

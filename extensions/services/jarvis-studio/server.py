"""jarvis-studio: MCP server giving ODS Hermes the music studio on this computer.

StemDeck (stems), Guitarix (amp sim), OBS (recording), Audacity and Ardour
(sessions), ACE-Step (AI music), MOSS-TTS-Nano (voice), basic-pitch + MuseScore
(sheet music). Everything stays on this machine; outputs go to ~/Music/Jarvis.
Requests need the bearer token in JARVIS_STUDIO_TOKEN.
"""

import datetime
import functools
import hmac
import json
import os
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP

from studio import audio, guitarix, obs
from studio import stemdeck as sd
from studio import workflows as wf

TOKEN = os.environ["JARVIS_STUDIO_TOKEN"]
BIND = os.environ.get("JARVIS_STUDIO_BIND", "127.0.0.1")
PORT = int(os.environ.get("JARVIS_STUDIO_PORT", "7721"))
AUDIT = Path(os.environ.get("JARVIS_AUDIT_LOG", "~/ods/data/jarvis-studio/audit.log")).expanduser()

mcp = FastMCP("jarvis-studio", host=BIND, port=PORT, stateless_http=True)


def audit(event: str, **fields) -> None:
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": datetime.datetime.now().isoformat(timespec="seconds"), "event": event, **fields}
    with AUDIT.open("a") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def guarded(name):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            audit(name, args=kw)
            try:
                return fn(*a, **kw)
            except Exception as e:  # report, don't crash the tool call
                audit(name + "_error", error=str(e))
                return f"FAILED: {e}"
        return wrapper
    return deco


@mcp.tool()
@guarded("library")
def studio_library() -> str:
    """List songs already split in StemDeck (id, title, key, BPM)."""
    return sd.dump(sd.list_songs())


@mcp.tool()
@guarded("split")
def studio_split(source: str) -> str:
    """Split a song into stems with StemDeck. `source` is a file path on this
    computer or a YouTube/SoundCloud URL the user has the right to use. On CPU
    this takes about 1-2x the song's length."""
    job = sd.wait(sd.submit(source))
    return (f"Split '{job['title']}' ({job.get('key')}, {job.get('bpm')} BPM). "
            f"Parts: {', '.join(sd.stem_names(job))}. Sections: "
            + ", ".join(str(s.get('label')) for s in sd.sections(job)))


@mcp.tool()
@guarded("practice")
def studio_practice(song: str, mute: list[str] | None = None, solo: list[str] | None = None,
                    section: str | None = None, speed: float = 1.0, semitones: int = 0,
                    click: bool = False, count_in: int = 0, loop: bool = True,
                    guitar_preset: str | None = None) -> str:
    """Make and play a practice track. song: title, id, file path or URL.
    mute/solo: parts from vocals, drums, bass, guitar, piano, other.
    section: e.g. 'chorus' or 'verse 2'. speed: 0.5-1.0 slows down (pitch kept).
    semitones: -6..6 key change. guitar_preset: e.g. 'clean' to open Guitarix."""
    return wf.practice(song, mute, solo, section, None, None, speed, semitones, click,
                       count_in, loop, True, guitar_preset)


@mcp.tool()
@guarded("stop")
def studio_stop() -> str:
    """Stop the practice/karaoke audio Jarvis is playing."""
    return audio.stop()


@mcp.tool()
@guarded("to_daw")
def studio_to_daw(song: str, daw: str = "both") -> str:
    """Put a song's stems into a DAW: daw = 'audacity', 'ardour' or 'both'."""
    return wf.to_daw(song, daw)


@mcp.tool()
@guarded("karaoke")
def studio_karaoke(song: str, keep_backing_vocals: bool = False, semitones: int = 0,
                   record: bool = False) -> str:
    """Karaoke: vocal-free backing track, lyrics as .lrc and a FreeShow text file,
    StemDeck opened for scrolling lyrics. record=True also starts OBS recording
    (it may turn on the camera, so confirm with the user first)."""
    return wf.karaoke(song, keep_backing_vocals, semitones, record)


@mcp.tool()
@guarded("obs")
def studio_obs(action: str, scene: str | None = None) -> str:
    """Control OBS: action = start_app | record_start | record_stop | status | scene."""
    if action == "start_app":
        return obs.start()
    if action == "scene":
        return obs.set_scene(scene or "")
    return obs.record({"record_start": "start", "record_stop": "stop"}.get(action, "status"))


@mcp.tool()
@guarded("guitarix")
def studio_guitar(preset: str | None = None, list_presets: bool = False) -> str:
    """Open Guitarix (amp simulator) and optionally load a preset by name."""
    msg = guitarix.start()
    if list_presets:
        return msg + "\n" + sd.dump(guitarix.presets())
    return msg + ("\n" + guitarix.set_preset(preset) if preset else "")


@mcp.tool()
@guarded("ai_produce")
def studio_ai_produce(song: str, style: str, keep: list[str] | None = None,
                      strength: float = 0.45, intro_text: str | None = None,
                      cover_image: str | None = None) -> str:
    """Re-imagine a song: keep some parts (default vocals), have ACE-Step make a new
    backing in `style` (e.g. 'lofi hip hop, warm keys'), optionally add a spoken
    intro (MOSS-TTS), master to -14 LUFS and render a video. Slow on CPU:
    roughly 2-3x the song length."""
    return wf.ai_produce(song, style, keep, strength, intro_text, None, cover_image)


@mcp.tool()
@guarded("make_music")
def studio_make_music(caption: str, title: str | None = None, lyrics: str | None = None,
                      duration: float = 60, bpm: int | None = None, key: str | None = None,
                      language: str | None = None, seed: int | None = None,
                      add_to_library: bool = True, play: bool = False) -> str:
    """Write a new song with ACE-Step 1.5 on this computer. caption: genre, mood,
    instruments and voice (e.g. 'soulful R&B, warm Rhodes, female vocals, 90s').
    lyrics: with [verse]/[chorus]/[bridge] tags for a sung song; leave empty for an
    instrumental. bpm, key (e.g. 'A minor'), language ('en', 'es'...) are optional.
    add_to_library splits it in StemDeck so practice, karaoke and video tools can use it.
    Takes about 2x the length on CPU (plus the split): say so before starting."""
    return wf.make_song(caption, title, lyrics, duration, bpm, key, language, seed,
                        add_to_library, play)


@mcp.tool()
@guarded("make_image")
def studio_make_image(prompt: str, title: str | None = None, size: str = "512x512",
                      model: str | None = None, seed: int | None = None) -> str:
    """Make a picture (album cover, poster, thumbnail, concept art) on this computer with
    Stable Diffusion through Lemonade. prompt: subject, style, mood, colours, e.g.
    'album cover, snowy mountain town at dusk, warm lights, cinematic'. size: 512x512
    (default), 768x512, 512x768, 768x768; with SDXL-Turbo also 1024x576 / 576x1024 (video),
    768x1152 (book cover, portrait) or 1024x1024. model: SD-Turbo (default, fast) or SDXL-Turbo
    if downloaded. Takes about 20 s at 512x512 (about 50 s at 768x768) on the Intel
    graphics via Vulkan. LEAVE model EMPTY for the best result: the picture is then made with
    Z-Image-Turbo on GAMFace16's graphics card at about one megapixel in the shape of `size`
    (any size above works), and on this computer only if GAMFace16 can't be used. Name a model
    only when the user asks for it or to match earlier SD-Turbo pictures. Saved to ~/Music/Jarvis/images and shown in
    the dashboard's Studio box. Waits if a song is being made."""
    from studio import images
    return images.make_image(prompt, title, size, model, seed)


@mcp.tool()
@guarded("image_preview")
def studio_image_preview(paths: list[str], grid: bool = True, edit_boxes: list[list[int]] | None = None,
                         keep_boxes: list[list[int]] | None = None,
                         zoom_box: list[int] | None = None) -> str:
    """LOOK at pictures. One path: a copy with a labelled pixel grid (and any edit boxes in red,
    keep boxes in green) so you can read coordinates for studio_edit_image / studio_image_composite.
    Several paths (up to 12): a numbered contact sheet to compare candidates. Returns an
    /opt/data/uploads/previews/... path: open it with your vision tool and check what is really
    there before you describe or approve a picture. Paths may be host paths under ~/Music/Jarvis,
    ~/Studio, ~/Videos/Jarvis, or /opt/data/uploads/... zoom_box [x0,y0,x1,y1] (one path only):
    enlarge that area with a fine grid labelled in the original picture's coordinates, to read
    exact pixel boxes for small details and to check a box lands on them."""
    from studio import images
    return images.preview_images(paths, grid, edit_boxes, keep_boxes, zoom_box)


@mcp.tool()
@guarded("edit_image")
def studio_edit_image(image: str, prompt: str, edit_boxes: list[list[int]],
                      keep_boxes: list[list[int]] | None = None, feather: float = 6,
                      model: str = "SDXL-Turbo", seed: int | None = None, title: str | None = None) -> str:
    """Repaint parts of a picture (Lemonade masked edit). edit_boxes: [[x0,y0,x1,y1], ...] pixel
    areas to repaint; keep_boxes: areas that must not change (the hero subject). prompt describes
    what the repainted areas should show. Good at REMOVING things (paint them over as water, sky,
    grass) and at evening out patchy backgrounds with one big box. Poor at ADDING a new object
    into a small box: use studio_image_composite for that. Saves a new file (the original is
    kept) in ~/Music/Jarvis/images. About 80 s at 1024x576."""
    from studio import images
    return images.edit_image(image, prompt, edit_boxes, keep_boxes, feather, model, seed, title)


@mcp.tool()
@guarded("image_composite")
def studio_image_composite(base: str, source: str, source_box: list[int], at: list[int],
                           scale: float = 1.0, feather: float = 8, key_fuzz: float = 0,
                           match_colour: bool = True, title: str | None = None) -> str:
    """Paste an object from one picture into another with ImageMagick: source_box [x0,y0,x1,y1]
    around the object in `source`, `at` [x,y] = top-left where it goes in `base`, scale to resize.
    key_fuzz (e.g. 15-30) removes the plain background around the object by flood-filling from
    the crop's corners; match_colour shifts its colours to the target spot; feather softens edges.
    Use when generation can't produce two different objects together (e.g. car AND speedboat).
    Saves a new file in ~/Music/Jarvis/images."""
    from studio import images
    return images.composite_image(base, source, source_box, at, scale, feather, key_fuzz, match_colour, title)


@mcp.tool()
@guarded("image_text")
def studio_image_text(image: str, title: str, subtitle: str | None = None, position: str = "bottom-left",
                      title_font: str = "serif", subtitle_font: str = "sans", title_color: str = "#ffffff",
                      subtitle_color: str = "#f3d9b1", title_size: int | None = None,
                      name: str | None = None) -> str:
    """Put real, sharp text on a picture with Inkscape: a title and an optional subtitle/credit
    (e.g. 'A novel by Aldra Miller'). Image models can't spell, so ALWAYS add words this way, never
    in the image prompt. position: bottom-left (default), bottom-center, top-left, top-center,
    center. Fonts: serif (Noto Serif Display), sans (Inter), mono, or a font family name. Keeps an
    editable .svg in ~/Music/Jarvis/designs (tweak it and re-render with studio_svg_render)."""
    from studio import design
    return design.image_text(image, title, subtitle, position, title_font, subtitle_font,
                             title_color, subtitle_color, title_size, name)


@mcp.tool()
@guarded("svg_render")
def studio_svg_render(svg: str | None = None, svg_path: str | None = None, title: str | None = None,
                      width: int | None = None, fmt: str = "png") -> str:
    """Render a design you write as SVG (title cards, lower thirds, posters, cover layouts, simple
    logos) with Inkscape, or re-render an existing .svg. fmt png (to the Studio box) or pdf (for
    print). Pictures can be placed with <image xlink:href="file:///home/gamface/..."/> from the
    Studio folders; no web links. Fonts: 'Noto Serif Display', 'Inter', 'DejaVu Sans'. The SVG
    source is saved in ~/Music/Jarvis/designs."""
    from studio import design
    return design.render_svg(svg, svg_path, title, width, fmt)


@mcp.tool()
@guarded("gimp_finish")
def studio_gimp_finish(image: str, ops: list, box: list[int] | None = None,
                       cutout_color: str | None = None, title: str | None = None) -> str:
    """Finish a picture with GIMP filters, on the whole picture or only inside box [x0,y0,x1,y1]
    (soft-edged). ops is a list of names or {"op": name, "amount": n}: auto_contrast, enhance,
    warmer, cooler, exposure (stops, e.g. 0.3), saturation (e.g. 0.2 = +20%), shadows_highlights,
    denoise, sharpen, vignette, bloom. cutout_color "#rrggbb" makes a flat background transparent
    (handy before studio_image_composite). About 2 s. Saves a new PNG."""
    from studio import design
    return design.gimp_finish(image, ops, box, cutout_color, title)


@mcp.tool()
@guarded("layered_file")
def studio_layered_file(base: str, layers: list | None = None, title: str | None = None,
                        guide_boxes: list[list[int]] | None = None) -> str:
    """Make a layered OpenRaster (.ora) file for hand finishing in Krita or GIMP: the base picture
    plus each pasted element on its own layer. layers: [{"path": ..., "at": [x, y], "name": ...,
    "opacity": 0-1}]. guide_boxes [[x0,y0,x1,y1], ...] adds a top "PAINT HERE" layer outlining
    exactly where the operator should work: preview those boxes on the picture first
    (studio_image_preview with edit_boxes) to be sure they sit on the right thing. Use the picture
    BEFORE titles as base and add the titled version as a layer, so painting never touches the text.
    Use when a picture needs a human touch (masking an edge, painting out a
    detail). Then studio_open_in_app('krita', path) and, once the operator saves,
    studio_design_export."""
    from studio import design
    return design.layered_file(base, layers, title, guide_boxes)


@mcp.tool()
@guarded("design_export")
def studio_design_export(path: str, title: str | None = None) -> str:
    """Flatten a design file to PNG in ~/Music/Jarvis/images: .kra/.ora/.psd with Krita, .xcf with
    GIMP, .svg with Inkscape. Use after the operator finishes something by hand."""
    from studio import design
    return design.export_design(path, title)


@mcp.tool()
@guarded("open_in_app")
def studio_open_in_app(app: str, path: str) -> str:
    """Open a file in GIMP, Krita or Inkscape on the operator's desktop so they can finish it by
    hand. app: gimp, krita or inkscape. Only when the operator asks or agrees: it opens a window
    on their screen."""
    from studio import design
    return design.open_in_app(app, path)


@mcp.tool()
@guarded("find_files")
def studio_find_files(query: str = "", where: str = "studio", kind: str = "any", limit: int = 30) -> str:
    """FIND files on this computer by name, newest first. Your own search_files/read_file only see
    /opt/data inside your container: the Studio folders (~/Music/Jarvis, ~/Videos/Jarvis, ~/Studio,
    ~/Documents/Jarvis), Downloads, Desktop and Pictures are on the host, so search them HERE.
    where: studio (default), downloads, desktop, pictures, uploads, gdrive (the operator's WHOLE
    Google Drive, shown as ~/GoogleDrive/...; the first search takes up to ~30 s, then it's cached
    for 5 min), gdrive-jarvis (the Drive "Jarvis" folder, which you also see as /opt/data/gdrive)
    or all. kind: any, image, design, audio, video, book. query: words that must all appear in
    the path, e.g. "gemini cover". Pass the host paths it returns straight to the Studio and book
    tools (Drive files: studio_import_file first)."""
    from studio import design
    return design.find_files(query, where, kind, limit)


@mcp.tool()
@guarded("import_file")
def studio_import_file(path: str, name: str | None = None) -> str:
    """Bring a file the operator downloaded or uploaded into the Studio, so the other tools can
    use it: from ~/Downloads, ~/Desktop, ~/Pictures, ~/Documents, the Google Drive mount
    (~/GoogleDrive/...) or a dashboard upload (/opt/data/uploads/...). Pictures go to ~/Music/Jarvis/images, design files (.svg .pdf .ora
    .kra .psd .xcf) to ~/Music/Jarvis/designs, audio/video to ~/Music/Jarvis/imports. Copies;
    the original is untouched. Use it whenever a tool says a path is outside the Studio folders."""
    from studio import design
    return design.import_file(path, name)


@mcp.tool()
@guarded("convert_file")
def studio_convert_file(path: str, to: str, title: str | None = None) -> str:
    """Convert a picture or design file to another format, picking the right program: Krita for
    .kra/.psd/.ora (keeps layers), GIMP for .xcf, Inkscape for .svg/.pdf (vector), ImageMagick for
    png/jpg/webp/tiff. Reads png, jpg, webp, tiff, gif, svg, pdf (first page), ora, kra, psd, xcf.
    to: png, jpg, webp, tiff, pdf, svg, ora, kra, psd or xcf. E.g. a picture to .kra so the
    operator can paint on it in Krita, a cover to print PDF, a Krita file back to PNG. Saves a new
    file (pictures in ~/Music/Jarvis/images, design files in ~/Music/Jarvis/designs)."""
    from studio import design
    return design.convert_file(path, to, title)


@mcp.tool()
@guarded("upscale_image")
def studio_upscale_image(image: str, model: str = "RealESRGAN-x4plus", title: str | None = None) -> str:
    """Make a picture 4x larger and sharper with Real-ESRGAN (Lemonade), e.g. 896x1200 ->
    3584x4800. Use it before PRINT: a paperback cover needs about 300 dpi (5.5x8.5 in needs at
    least 1688x2625 px for the front with bleed), and book_build warns when a cover is below that. model:
    RealESRGAN-x4plus (photos, realistic art) or RealESRGAN-x4plus-anime (drawn/cartoon art).
    Takes from seconds to a few minutes; saves a new PNG in ~/Music/Jarvis/images."""
    from studio import images
    return images.upscale_image(image, model, title)


@mcp.tool()
@guarded("make_sfx")
def studio_make_sfx(prompt: str, title: str | None = None, duration: float = 5,
                    seed: int | None = None) -> str:
    """Make a sound effect from a description, on this computer (ThinkSound through Lemonade):
    e.g. 'heavy wooden door creaking open in a stone hall', 'crowd applause in a small
    theatre', 'rain on a tin roof with distant thunder'. Good for stage plays, videos and
    podcasts. duration: 1-30 seconds (default 5). Saved as WAV to ~/Music/Jarvis/sfx and shown
    in the dashboard's Studio box. Waits if a song or picture is being made."""
    from studio import sfx
    return sfx.make_sfx(prompt, title, duration, seed)


@mcp.tool()
@guarded("speak")
def studio_speak(text: str, voice_wav: str | None = None, play: bool = True) -> str:
    """Say text with MOSS-TTS-Nano (optionally cloning the voice in voice_wav)."""
    from studio.config import out_dir
    dest = out_dir("speech") / f"speech-{datetime.datetime.now():%Y%m%d-%H%M%S}.wav"
    wf.speak(text, dest, voice_wav)
    return f"Saved {dest}" + ("\n" + audio.play(dest) if play else "")


@mcp.tool()
@guarded("sheet_music")
def studio_sheet_music(song: str, parts: list[str] | None = None) -> str:
    """Transcribe parts of a song to MIDI (basic-pitch) and engrave PDFs (MuseScore)."""
    return wf.sheet_music(song, parts)


@mcp.tool()
@guarded("workspace")
def studio_workspace(action: str, path: str = "", content: str | None = None,
                     slug: str | None = None, stage: str | None = None, title: str | None = None,
                     note: str = "") -> str:
    """The ~/Studio workspace (pipeline, research, community, clients, reports).
    action: status | tree | read | write | append | new_item | move.
    path is relative to ~/Studio. new_item needs title; move needs slug and stage
    (1-ideas, 2-scripts, 3-production, 4-review, 5-published, rejected). Nothing is deleted."""
    from studio import workspace as ws
    if action == "status":
        return ws.status()
    if action == "tree":
        return ws.tree(path)
    if action == "read":
        return ws.read(path)
    if action in ("write", "append"):
        return ws.write(path, content or "", append=action == "append")
    if action == "new_item":
        return ws.new_item(title or "untitled", stage or "1-ideas")
    if action == "move":
        return ws.move(slug or "", stage or "", note)
    raise ValueError("action must be status, tree, read, write, append, new_item or move")


# --- Video studio ----------------------------------------------------------
from studio.video import workflows as vwf  # noqa: E402


@mcp.tool()
@guarded("video_music_video")
def video_music_video(song: str, style: str = "stems", aspect: str = "16:9",
                      title: str | None = None, subtitle: str | None = None,
                      background_image: str | None = None, section: str | None = None,
                      lyrics: bool = True, audio_file: str | None = None) -> str:
    """Music video for a StemDeck song. style: stems (a moving waveform lane per part),
    spectrum (bars) or waves. aspect: 16:9, 9:16 or 1:1. section: e.g. 'chorus' for part of
    the song. audio_file: use another mix as the soundtrack (e.g. an AI production master.wav).
    About 20 s per 45 s of song."""
    return vwf.music_video(song, style, aspect, title, subtitle, background_image, lyrics,
                           section, None, None, audio_file)


@mcp.tool()
@guarded("video_perform_start")
def video_perform_start(song: str, mode: str = "karaoke", semitones: int = 0,
                        scene: str | None = None) -> str:
    """Start a performance take: OBS starts recording, then the backing plays on the speakers.
    mode: karaoke (no lead vocal), full, or no-<part> (e.g. no-guitar). This records the
    camera/screen, so confirm with the user first. Finish with video_perform_finish."""
    return vwf.perform_start(song, mode, semitones, scene)


@mcp.tool()
@guarded("video_perform_finish")
def video_perform_finish(lyrics: bool = True) -> str:
    """Stop the take, then line the recording up with the studio backing, mix, add lyrics."""
    return vwf.perform_finish(lyrics)


@mcp.tool()
@guarded("video_performance")
def video_performance(recording: str, song: str, lyrics: bool = True) -> str:
    """Turn an existing recording (phone or OBS video of you playing/singing along to a song)
    into a finished video: auto-aligned studio backing, levelled audio, lyrics, title."""
    return vwf.performance(recording, song, None, lyrics)


@mcp.tool()
@guarded("video_obs_scene")
def video_obs_scene(camera: str = "/dev/video0", mic: bool = True) -> str:
    """Create an OBS 'Jarvis Performance' scene with the webcam and microphone. Turns the
    camera on: only when the user asks."""
    return obs.start() + "\n" + obs.setup_performance_scene(camera, mic)


@mcp.tool()
@guarded("video_auto_edit")
def video_auto_edit(clips: str, song: str, aspect: str = "16:9", pace: str = "medium",
                    title: str | None = None, section: str | None = None,
                    max_seconds: float | None = None, lyrics: bool = False) -> str:
    """Cut a folder (or comma-separated list) of video clips and photos to the beat of a song
    (StemDeck title or an audio file). pace: slow, medium or fast. Also writes an
    OpenTimelineIO timeline to fine-tune in Kdenlive."""
    return vwf.auto_edit(clips, song, aspect, pace, title, section, None, max_seconds, lyrics)


@mcp.tool()
@guarded("video_shorts")
def video_shorts(source: str, platforms: list[str] | None = None, seconds: float = 30,
                 start: float | None = None, caption: str = "auto", song: str | None = None,
                 title: str | None = None) -> str:
    """Social clips from a video file or a StemDeck song. platforms: shorts, reels, tiktok
    (9:16), square, instagram (1:1), youtube (16:9). Picks the chorus or loudest part unless
    start is given. caption: auto, lyrics, speech or none. Makes thumbnails too. Never posts."""
    return vwf.shorts(source, platforms, seconds, start, None, caption, song, title)


@mcp.tool()
@guarded("video_narrated")
def video_narrated(script: str, title: str, images: str | None = None,
                   voice_wav: str | None = None, music: str | None = None,
                   aspect: str = "16:9", voice_speed: float = 1.0) -> str:
    """Narrated video: script text (blank line between paragraphs) or a .txt path is read by
    MOSS-TTS; one slide per paragraph from your photos/clips folder (or generated text
    slides); captions; optional music bed (StemDeck song or audio file), ducked under the voice.
    images: a folder, or exact files comma-separated in slide order. voice_speed: 1.0 normal,
    1.15 to 1.3 for a punchy ad, 0.85 calmer (0.5 to 2.0, pitch unchanged)."""
    return vwf.narrated(script, title, images, voice_wav, music, aspect, voice_speed=voice_speed)


@mcp.tool()
@guarded("video_captions")
def video_captions(video: str, style: str = "bottom", burn: bool = True,
                   language: str | None = None) -> str:
    """Subtitles for any video with Whisper (local, via Lemonade): an .srt file, plus a copy
    with captions in the picture if burn=True. style: bottom or pop (big, short-form)."""
    return vwf.captions(video, style, burn, language)


# --- long explainers and the background queue ---------------------------------
from studio import jobqueue  # noqa: E402
from studio.video import explainer  # noqa: E402  (registers the "explainer" job)
from studio.video import styles as vstyles  # noqa: E402


def _estimate(proj: dict) -> str:
    n = len(proj["scenes"])
    pics = sum(1 for s in proj["scenes"] if not s.get("image") and (s.get("picture") or proj.get("style")))
    words = sum(len(s["say"].split()) for s in proj["scenes"])
    mins = (words / 150 * 0.7 * 60 + pics * 30 + n * 8 + words / 150 * 60 * 0.6) / 60
    return (f"{n} scenes, about {words / 150 / proj['voice_speed']:.1f} min of narration, "
            f"{pics} new pictures to make; roughly {max(1, round(mins))} min of work if nothing is cached")


@mcp.tool()
@guarded("video_explainer")
def video_explainer(title: str, script: str | None = None, scenes: list | str | None = None,
                    aspect: str = "16:9", voice: str | None = None, voice_speed: float = 1.0,
                    music: str | None = None, style: str | None = None, seed: int | None = None,
                    intro: bool = True, captions: str | None = None, transition: str | None = None,
                    motion: str | None = None, sfx: bool = True, characters: list | dict | str | None = None) -> str:
    """Long explainer video (any length), made in the background. Returns a job id at once;
    check it with studio_jobs. Best: pass scenes, a list of {"say": narration (1-3 sentences),
    "picture": what to show (subject only; the style adds the look; no text), "chapter": section
    title on its first scene (card + YouTube chapter), optional "text" (slide headline when no
    picture), "image" (existing picture/clip path), "motion" (zoom-in, zoom-out, pan-left,
    pan-right, pan-up, pan-down, still, draw), "voice" (another voice for dialogue), "pause" (extra
    seconds after), "cast" (characters in this scene: ["Bea"] or [{"name": "Bea", "at": "left" |
    "center" | "right", "flip": true, "size": 0.3-1.0}], up to 3; "picture" is then the setting)}. Or pass script: plain text, "# Heading" lines start chapters.
    style: a preset (see video_styles: cinematic, documentary, 3d-cartoon, anime, storybook,
    comic, clay, sketch, flat, retro, whiteboard, social) that sets picture look, colour grade,
    captions, transitions and motion; or free text for a custom picture look; none = text slides.
    captions: highlight (word by word), pop, box, subtle, none. transition: cut, dip, flash,
    whoosh. motion: zoom, pan, mixed, still, draw (each picture appears as if drawn by a hand with a
    marker, then holds; the default for whiteboard and sketch, best with line-art pictures).
    sfx: whoosh on chapter cards.
    voice: Kokoro (bm_george default, bf_emma, am_michael, af_heart...), "moss", or a WAV.
    music: StemDeck song, audio file, or "auto" to write a matching instrumental (slow; needs
    about 14 GB free). Same title again reuses every unchanged scene.
    characters: recurring characters that look the same in every scene, [{"name": "Bea", "look":
    "a round bumblebee with big blue eyes and a red scarf"}] or {"name", "image": a transparent PNG
    or a picture on a plain background}; add "seed" for a different drawing. Each is drawn once,
    cut out and placed into the scenes whose cast names them (same pose every time, no lip-sync).
    Leave out to keep this title's characters; [] removes them. The cut-outs are saved in the
    project's characters/ folder: look at them before a long build."""
    proj = explainer.create(title, script, scenes, aspect, voice, voice_speed, music, style, seed, intro,
                            captions, transition, motion, sfx, characters)
    job = jobqueue.add("explainer", proj["title"], {"title": proj["title"]})
    return (f"Queued explainer '{proj['title']}': {_estimate(proj)}.\n{jobqueue.summary(job)}\n"
            "Check progress with studio_jobs(job_id). It appears in the dashboards when done.")


@mcp.tool()
@guarded("video_explainer_scene")
def video_explainer_scene(title: str, scene: int | None = None, say: str | None = None,
                          picture: str | None = None, image: str | None = None, text: str | None = None,
                          chapter: str | None = None, new_picture: bool = False, remove: bool = False,
                          rebuild: bool = True, motion: str | None = None, voice: str | None = None,
                          pause: float | None = None, cast: list | str | None = None) -> str:
    """See or fix one scene of an explainer. Without scene: lists every scene (number, words,
    visual). With scene (1-based): change its say/picture/image/text/chapter ("" clears a
    field), new_picture=True for a different picture from the same prompt, remove=True to drop
    it. cast: the characters in this scene (see video_explainer; "" clears). rebuild=True queues
    a rebuild that only remakes what changed."""
    if scene is None:
        return explainer.describe(title)
    explainer.update_scene(title, scene, say, picture, image, text, chapter, new_picture, remove,
                           motion, voice, pause, cast)
    if not rebuild:
        return f"Scene {scene} updated (not rebuilt yet).\n" + explainer.describe(title)
    job = jobqueue.add("explainer", title, {"title": explainer._load(title)["title"]})
    return f"Scene {scene} updated; rebuilding only what changed.\n{jobqueue.summary(job)}"


@mcp.tool()
@guarded("video_styles")
def video_styles() -> str:
    """The video style presets for video_explainer(style=...), with their caption look,
    transitions and camera motion."""
    return vstyles.catalog()


@mcp.tool()
@guarded("jobs")
def studio_jobs(job_id: str | None = None) -> str:
    """Background job status. With job_id: that job (progress, step, result or problem).
    Without: the queue and recent jobs, newest first."""
    if job_id:
        return jobqueue.summary(jobqueue.get(job_id))
    jobs = jobqueue.list_jobs(15)
    if not jobs:
        return "No background jobs yet."
    return "\n".join(jobqueue.summary(j).split("\n")[0] for j in jobs)


@mcp.tool()
@guarded("job_cancel")
def studio_job_cancel(job_id: str, run_again: bool = False) -> str:
    """Cancel a queued or running job (a running one stops after its current step; finished
    scenes are kept). run_again=True puts a failed or cancelled job back in the queue."""
    job = jobqueue.retry(job_id) if run_again else jobqueue.cancel(job_id)
    return jobqueue.summary(job)


# --- books ----------------------------------------------------------------------
from studio.books import build as book_build_mod  # noqa: E402  (registers the "book" job)
from studio.books import project as books  # noqa: E402
from studio.books import puzzles as book_puzzles_mod  # noqa: E402


@mcp.tool()
@guarded("book_new")
def book_new(title: str, kind: str = "novel", brief: str = "", audience: str = "", author: str = "",
             trim: str | None = None, paper: str | None = None, style: str | None = None,
             target_words: int | None = None, replace: bool = False, brand_kit: str | None = None,
             template: str | None = None) -> str:
    """Start a book project. kind: novel, ebook (nonfiction), picture (children's picture book) or
    puzzle (puzzle book). brief: what it's about, in the user's words. trim: 5x8, 5.5x8.5, 6x9
    (novel/ebook default), 7x10, 8x10, 8x8, 8.5x8.5 (picture default), 8.5x11 (puzzle default).
    paper: white, cream (novels), color (picture books). style: picture look for picture books.
    target_words: words per chapter (novel 2500, ebook 1500) or per page (picture 40).
    brand_kit / template: see book_plan (only when the operator wants the book branded).
    Next: book_plan (plan + outline), then the user approves the outline."""
    b = books.create(title, kind, brief, audience, author, trim, paper, style, target_words, replace,
                     brand_kit=brand_kit, template=template)
    nxt = ("Next: add puzzles with book_puzzles." if b["kind"] == "puzzle" else
           "Next: write the plan (story bible / ebook plan / character sheet) and the outline with book_plan, "
           "then show the outline to the user for approval.")
    return f"Started '{b['title']}' ({books.KINDS[b['kind']]['label']}, {b['trim']} in). {nxt}"


@mcp.tool()
@guarded("book_plan")
def book_plan(title: str, plan: str | None = None, outline: list | str | None = None,
              characters: dict | str | None = None, style: str | None = None, cover: str | None = None,
              dedication: str | None = None, author: str | None = None, subtitle: str | None = None,
              target_words: int | None = None, approve: bool = False,
              cover_colors: list | str | None = None, cover_image: str | None = None,
              cover_has_text: bool | None = None, brand_kit: str | None = None,
              template: str | None = None) -> str:
    """Save the book's plan and outline. plan: the story bible (novel: premise, characters, setting,
    tone, ending), ebook plan (reader, promise, key ideas) or theme sheet. outline: a list of
    {"title", "summary"} per chapter (picture books: one per page, with "picture"). characters:
    {"Name": "one exact sentence of how they look"} (used in every picture). cover: what the front
    cover picture shows. cover_colors: [background, accent, text] as hex, e.g. ["#101820",
    "#f2aa4c", "#ffffff"], for the back, spine and title band of the paperback and ebook covers
    (pick colours that suit the cover picture); [] goes back to colours picked from the title.
    cover_image: a FINISHED picture to use as the front cover instead of drawing one (from
    ~/Music/Jarvis/images, a Krita export, a dashboard upload); "" goes back to drawing it.
    Artwork without text: the build adds title and author. A FINISHED cover that already shows
    the title and author: also pass cover_has_text=True and the front is used exactly as it is
    (back and spine still come from the book). Either way it must be PORTRAIT (about 5:8, e.g.
    768x1152 or larger): the front is cropped from the centre, so a wide picture loses its sides.
    The path is a HOST path (~/Music/Jarvis/..., ~/Downloads files after studio_import_file):
    the Studio reads it directly even though your own file tools can't see those folders.
    Then run book_build to remake the covers.
    brand_kit: a brand kit name (brand_kit tool) to brand the book: its fonts and colours, logo on
    the title page and back cover, About-the-author and call-to-action pages at the end; "" = none.
    template (novels/ebooks): classic (plain, black-and-white safe), modern (sans headings, open
    paragraphs), workbook (lead magnet: colour title page and chapter bands, checklists, letter
    size suits it), bold (big colour chapter openers); "" = by kind. Colour templates print in
    greys on white/cream KDP paper. Rebuild with book_build to see it.
    A changed outline needs approval again. approve=True ONLY when the user
    has said the outline is OK (they can also approve on the dashboard's Books tab)."""
    b = books.set_plan(title, plan, outline, characters, style, cover, dedication, author, subtitle,
                       target_words, approve, cover_colors=cover_colors, cover_image=cover_image,
                       cover_has_text=cover_has_text, brand_kit=brand_kit, template=template)
    rows = books.chapter_rows(b)
    head = (f"Saved. Outline ({len(rows)}):\n" + "\n".join(f"{r['n']}. {r['title']} — {r['summary']}" for r in rows)
            if rows else "Saved the plan. Add the outline next.")
    tail = ("\nApproved: write chapter 1 (book_context, then book_write)." if b["approved"] else
            "\nShow this outline to the user and ask them to approve it or ask for changes. Nothing is written "
            "until it's approved." if rows else "")
    return head + tail


@mcp.tool()
@guarded("book_context")
def book_context(title: str, chapter: int | None = None) -> str:
    """Everything needed to write the next chapter or page, trimmed to fit: plan, characters,
    outline, continuity notes, the end of the previous chapter and the task. Without chapter it
    picks the first one that isn't finished. Call it before each book_write."""
    return books.context(title, chapter)


BOOK_INBOX = Path(os.environ.get("JARVIS_BOOK_INBOX", Path.home() / "ods/data/hermes/books-inbox"))


def _book_inbox_text(text_file: str) -> str:
    """Read chapter text Jarvis saved with write_file. /opt/data is Hermes's view of
    ~/ods/data/hermes; only files in the books-inbox folder are read."""
    BOOK_INBOX.mkdir(parents=True, exist_ok=True)
    p = BOOK_INBOX / Path(text_file.strip()).name  # only the inbox; the folder part is ignored
    if not p.is_file():
        raise ValueError(f"No file {p.name} in /opt/data/books-inbox/. Write it there with write_file first.")
    if p.stat().st_size > 400_000:
        raise ValueError("text_file is too big for one chapter.")
    return p.read_text(encoding="utf-8", errors="replace")


@mcp.tool()
@guarded("book_write")
def book_write(title: str, chapter: int | None = None, text: str = "", notes: str | None = None,
               append: bool = False, chapter_title: str | None = None, picture: str | None = None,
               image: str | None = None, new_picture: bool = False, pages: list | None = None,
               text_file: str | None = None) -> str:
    """Save a chapter (or picture-book page) after the outline is approved. text: plain text,
    blank line between paragraphs, no chapter heading (## for sub-headings in ebooks). notes:
    one or two lines of continuity facts for later chapters. append=True adds to what's there
    (for long chapters written in parts); without it the text replaces the chapter. Picture
    books: picture = one sentence of what the page shows, using the characters' names (no words
    in pictures); image = an existing picture file instead; new_picture=True draws it again; or
    pages = [{"text", "picture"}, ...] for every page at once. Long chapters (lots of dialogue or
    quotes): first write the text with write_file to /opt/data/books-inbox/<name>.md, then pass
    text_file="/opt/data/books-inbox/<name>.md" instead of text, so the quotes can't break the call."""
    if text_file:
        text = _book_inbox_text(text_file)
    if pages:
        b = books.write_pages(title, pages)
        return f"Saved {len(pages)} pages.\n" + books.describe(title)
    if chapter is None:
        raise ValueError("Say which chapter (1-based).")
    b = books.write(title, chapter, text, notes, append, chapter_title, picture, image, new_picture)
    c = b["chapters"][chapter - 1]
    target = b["target_words"]
    unquoted = importer.check_quotes(b, c.get("text", "")) if b.get("source_package") else []
    left = [r["n"] for r in books.chapter_rows(b) if r["words"] < max(10, target * 0.7)]
    msg = f"Saved {'page' if b['kind'] == 'picture' else 'chapter'} {chapter}: {c['words']} words"
    if b["kind"] != "picture":
        msg += f" (target {target})"
        if c["words"] < target * 0.7:
            msg += ". It's short: call book_context and keep going with append=True"
    msg += "." + (f" Still to write: {', '.join(map(str, left[:15]))}." if left else
                  " Everything is written: book_listing for the KDP listing, then book_build.")
    if unquoted:
        msg += ("\nCHECK QUOTES: these quoted passages are not word for word in the source. Any that "
                "claim to quote the source must match it exactly (or become a paraphrase without quote "
                "marks); your own example lines and prompts are fine, leave those as they are: "
                + " | ".join(f'"{q}"' for q in unquoted[:6]))
    return msg


@mcp.tool()
@guarded("book_puzzles")
def book_puzzles(title: str, type: str | None = None, count: int = 1, difficulty: str = "medium",
                 words: list | str | None = None, names: list | None = None, categories: list | None = None,
                 suspects: list | None = None, weapons: list | None = None, rooms: list | None = None,
                 titles: list | str | None = None, story_for: int | None = None, story: str | None = None,
                 remove: int | None = None) -> str:
    """Add puzzles to a puzzle book; they're made in code with exactly one answer and an answer
    key at the back. type: wordsearch, sudoku, logic (logic grid) or whodunit (mystery case).
    difficulty: easy, medium, hard. count: how many. wordsearch needs words: one list shared by
    all (12-18 picked per puzzle) or a list of lists, one per puzzle (themes). logic: optional
    names and categories [{"name": "Pet", "values": [...], "verb": "owns the {}"}]. whodunit:
    optional suspects, weapons, rooms. titles: puzzle titles. story_for=N with story="..." adds
    a short story or case file above puzzle N (the reply shows the setup, never the answer).
    remove=N drops puzzle N."""
    b, made = books.add_puzzles(title, type, count, difficulty, words, names, categories, suspects,
                                weapons, rooms, titles, story_for, story, remove)
    lines = [f"{p['n']}. " + book_puzzles_mod.public_view(p) for p in made]
    head = (f"Added {len(made)} puzzles" if made else "Updated") + f"; the book has {len(b['puzzles'])}."
    return head + ("\n" + "\n".join(lines) if lines else "") + "\nBuild with book_build when ready."


@mcp.tool()
@guarded("book_listing")
def book_listing(title: str, description: str | None = None, keywords: list | str | None = None,
                 categories: list | str | None = None, subtitle: str | None = None,
                 back_text: str | None = None, ebook_price: float | str | None = None,
                 paperback_price: float | str | None = None) -> str:
    """The Amazon KDP listing kit. Call with ONLY the title first: it shows what's saved, what's
    MISSING, the plan and outline to write from, and the paperback's printing cost. Then save:
    description (plain text or KDP's simple HTML: b, i, u, em, strong, br, p, h4-h6, ul, ol, li;
    up to 4000 characters; open with a one-line hook, then the story's setup and stakes without
    the ending), 7 keywords (phrases buyers type, not words already in the title; no
    'bestseller', 'free' or 'Amazon'), up to 3 categories (BISAC-style paths), a subtitle (title
    + subtitle up to 200 characters), back-cover text (about 150 words for 6x9), ebook_price and
    paperback_price in US dollars (the reply says what each earns per sale; 0 clears one). Saved
    into kdp/listing.md and printed on the back cover at the next book_build. Never publish or
    upload anything to KDP yourself: the operator does that."""
    fields = (description, keywords, categories, subtitle, back_text, ebook_price, paperback_price)
    if all(v is None for v in fields):
        return books.listing_view(title)
    b, notes = books.set_listing(title, description, keywords, categories, subtitle, back_text,
                                 ebook_price, paperback_price)
    L = b["listing"]
    from studio.books.kdp import price_notes
    money = price_notes(L, (b.get("built") or {}).get("pages"), b.get("paper", "white"), b.get("trim"))
    return (f"Listing saved: {len(L.get('description', ''))} character description, "
            f"{len(L.get('keywords', []))} keywords, {len(L.get('categories', []))} categories."
            + ("\n" + "\n".join(money) if money else "")
            + ("\n" + "\n".join(notes) if notes else "")
            + "\nRun book_build so the listing kit and back cover pick this up.")


@mcp.tool()
@guarded("book_promo")
def book_promo(title: str | None = None, image: str | None = None, tagline: str | None = None,
               cta: str | None = None, music: str | None = None, teaser_seconds: float = 12,
               teaser: bool = True, name: str | None = None) -> str:
    """Promo kit from a finished cover: mockup.png (3D paperback on a transparent background),
    post-square.png (1080x1080 feed post), post-story.png (1080x1920 story/reel/TikTok),
    post-wide.png (1920x1080 YouTube/X/Facebook) and teaser.mp4 (vertical, slow push-in with
    fades, about 12 s). title: a book (uses its built kdp/ebook cover.jpg, so run book_build
    first); or image: any finished cover picture (then name names the kit). tagline: ONE
    gripping line (under ~100 characters, no spoilers); by default the bold opening line of the
    book's listing. cta: the small line under it (default "Out now in paperback and ebook"; use
    "Coming soon" before release, "" for none). music: one of the operator's tracks, e.g.
    ~/Music/Jarvis/songs/<song>.wav (starts at its loudest part). Takes about 15-40 s. Files
    go to <book folder>/promo/; the .svg next to each post can be edited in Inkscape. Preview the
    posts before showing them. Never post them anywhere yourself: the operator does that."""
    from studio.books import promo
    b = books.load(title) if title else None
    outdir, made, notes = promo.make_kit(b, image, tagline, cta, music, teaser_seconds, teaser, name)
    return (f"Promo kit in {outdir}:\n" + "\n".join(f"- {p.name}: {p}" for p in made)
            + ("\n" + "\n".join(notes) if notes else "")
            + f"\nLook before you show it: studio_image_preview({[str(p) for p in made if p.suffix == '.png']}).")


@mcp.tool()
@guarded("book_build")
def book_build(title: str, formats: str | None = None) -> str:
    """Make the book's files in the background (returns a job id; check with studio_jobs):
    epub, pdf (print-ready interior, also the KDP manuscript), kdp (wraparound paperback cover
    sized to the page count, ebook cover and listing kit). Default: novels and ebooks epub+pdf+kdp,
    picture books pdf+kdp+epub (draws the pictures first, about 30 s each), puzzle books pdf+kdp.
    Unwritten chapters make a draft build. Files appear in the dashboard's Books tab."""
    b = books.load(title)
    fm = book_build_mod.formats_for(b, formats)
    job = jobqueue.add("book", b["title"], {"title": b["title"], "formats": fm})
    return f"Queued the build of '{b['title']}' ({', '.join(fm)}).\n{jobqueue.summary(job)}"


@mcp.tool()
@guarded("book_status")
def book_status(title: str | None = None) -> str:
    """Without title: every book project (kind, status, size). With title: its plan state,
    outline/chapters with word counts (or puzzles), approval, and the files built so far."""
    if title:
        return books.describe(title)
    rows = books.list_books()
    if not rows:
        return "No books yet. Start one with book_new."
    return "\n".join(f"{r['title']} — {r['label']}, {r['status_text']}, "
                     + (f"{r['puzzles']} puzzles" if r["kind"] == "puzzle" else f"{r['chapters']} parts, {r['words']} words")
                     for r in rows)


# --- plays (daily play writing into the operator's Google Drive "Plays" folder) ---------

@mcp.tool()
@guarded("play_context")
def play_context(kind: str = "treatment", title: str | None = None) -> str:
    """Call FIRST in every play-writing run. kind="treatment": today's count (5 a day), the next
    idea from the operator's 'Play Ideas' doc (use the first unused one, else invent one in their
    style), every title already in Plays (never reuse) and your recent treatments (vary genre,
    audience and setting). kind="script": the next title the operator put under WRITE IN FULL,
    with its treatment to write from (or that none are waiting: then stop). title: only when the
    operator asks you directly (in chat) for the full script of one play."""
    from studio import plays
    return plays.context(kind, title)


@mcp.tool()
@guarded("play_save")
def play_save(title: str, kind: str = "treatment", text: str = "", text_file: str | None = None,
              idea: str | None = None, logline: str | None = None) -> str:
    """Save a play piece as a Google Doc in its own folder: Plays/<title>/Treatment or
    Plays/<title>/Full Script. kind: treatment (a NEW title; 700-1,200 words) or script (for a
    play that already has a treatment; full 2- or 3-act script). text: Markdown (# headings,
    **bold**, - bullets). Long scripts: write the Markdown with write_file to
    /opt/data/books-inbox/<name>.md and pass text_file instead of text. idea: the exact line you
    used from the ideas doc (so it isn't used twice). logline: one sentence (shown in later runs
    to keep variety). Limits: 5 treatments and 1 script a day; never overwrites or deletes."""
    from studio import plays
    if text_file:
        text = _book_inbox_text(text_file)
    return plays.save(title, kind, text, idea, logline)


@mcp.tool()
@guarded("play_kit")
def play_kit(title: str, action: str = "status", part: str | None = None, text: str = "",
             text_file: str | None = None, media: list[str] | None = None, upload: bool = True) -> str:
    """Production kit for a play that has a Full Script (what a church, school or drama group buys
    to stage it). action="status": what's written and missing. action="read" with part (or
    part="script"): the saved text, e.g. to take song lyrics. action="endcard" with media=[poster]:
    a 9:16 trailer end card that shows the whole poster. action="save" with part and text
    (Markdown) or text_file: cast_breakdown, audition_sides (3-5 short scenes from the script for
    auditions, in script layout), rehearsal_schedule (week by week), director_notes (staging,
    set, props, costumes, lights, sound, run time, cast doubling), songs (lyrics and chords of the
    play's songs), teacher_pack (youth plays: discussion questions, lesson plan, vocabulary) or
    study_guide (faith plays: 4-6 small-group sessions with scripture). action="build": prints the
    script and every part to PDF, a watermarked perusal copy, adds media (poster png, song files,
    trailer mp4 under ~/Music/Jarvis or ~/Videos/Jarvis), zips it all and copies the kit to Drive
    Plays/<title>/Production Kit/. Never sells or posts anything."""
    from studio import playkit
    a = (action or "status").lower()
    if a == "status":
        return playkit.status(title)
    if a == "save":
        if text_file:
            text = _book_inbox_text(text_file)
        return playkit.save_part(title, part or "", text)
    if a == "build":
        return playkit.build(title, media, upload)
    if a == "read":
        return playkit.read_part(title, part or "")
    if a == "endcard":
        return playkit.endcard((media or [""])[0])
    raise ValueError("action is status, read, save, endcard or build")


@mcp.tool()
@guarded("play_book_next")
def play_book_next() -> str:
    """Plays -> matching books: call FIRST in every scheduled book run. Returns exactly ONE step:
    START (plan a book from the next play with a Full Script and ask the operator to approve its
    outline), WAIT (outline not approved yet: reply [SILENT]), REMIND (once a day), WRITE (the next
    chapter, then [SILENT]), FINISH (listing, build, promo, then report) or NONE ([SILENT]). Do only
    that step. Never approve an outline yourself."""
    from studio import playbooks
    return playbooks.next_step()


@mcp.tool()
@guarded("book_series_next")
def book_series_next() -> str:
    """Book series (nonfiction, about one book a day): call FIRST in every scheduled series run.
    Returns exactly ONE step: WRITE (the next chapter, then [SILENT]), FINISH (listing + build, then
    a short report), CHECK (build status, [SILENT]), WAIT/REST/NONE ([SILENT]). Do only that step.
    Never approve an outline yourself; never publish or list anything for sale."""
    from studio import series
    return series.next_step()


# --- content to book: import a source, propose an outline, user approves ------
from studio import importer  # noqa: E402  (registers the "import" job)
from studio import clipcut  # noqa: E402,F401  (registers the "clips" job)
from studio import handoff  # noqa: E402,F401  (registers the "jarvis_draft" job)


@mcp.tool()
@guarded("import_source")
def import_source(source: str, output: str = "ebook", title: str | None = None,
                  language: str | None = None, jarvis_drafts: bool | None = None) -> str:
    """CONTENT TO BOOK, step 1: import a webpage or YouTube link, a Google Docs / Slides / Drive
    file link (the operator's own or shared with them, or 'anyone with the link'), a PDF, a Word
    file (.docx) or an audio/video recording so it can become a book. Runs in the background (recordings are
    transcribed locally with Whisper; scanned PDF pages are read with OCR, language picks the
    OCR language, e.g. 'en' or 'fr'); returns a job id: check it with studio_jobs. output:
    ebook, lead_magnet, show_notes or marketing_pack, several joined by commas, or "everything"
    (all four: REPURPOSE EVERYTHING). With more than one output, background Jarvis runs draft each
    part once the import is in (jarvis_drafts=False to do them yourself in chat); each part waits
    for the operator's approval. Any import can make the others later too (import_repurpose). Files: host paths
    from studio_find_files, or /opt/data/uploads/... for dashboard uploads. Only import material
    the operator owns or has the right to reuse. Then: import_read, and import_propose (books) or
    import_brief + import_draft (show notes, marketing pack), and WAIT for the operator to approve
    (dashboard Import tab, or import_approve after they say yes)."""
    src = importer.check_source(source)
    outs = importer.outputs_from(output)
    auto = len(outs) > 1 if jarvis_drafts is None else bool(jarvis_drafts)
    job = jobqueue.add("import", title or (src if src.startswith("http") else src.rsplit("/", 1)[-1])[:80],
                       {"source": src, "output": outs, "title": title, "language": language, "auto_draft": auto})
    tail = (" When it's in, background Jarvis runs draft: " + ", ".join(importer.ALL_OUTPUTS[o] for o in outs)
            + ". Tell the operator they'll be waiting on the Import tab." if auto else "")
    return f"Queued import of {src}.{tail}\n{jobqueue.summary(job)}\nCheck it with studio_jobs(job_id)."


@mcp.tool()
@guarded("import_list")
def import_list() -> str:
    """Imported sources (content to book) and where each wanted output stands (outline or draft
    waiting for approval, approved, Jarvis drafting, not started)."""
    rows = importer.list_imports()
    if not rows:
        return "No imports yet. Use import_source."
    return "\n".join(f"- {r['name']}: {r['kind']}, {r['words']} words, {r['images']} images — {r['status_text']}"
                     + (" (books: " + ", ".join(r["books"].values()) + ")" if r.get("books") else "")
                     for r in rows[:30])


@mcp.tool()
@guarded("import_read")
def import_read(name: str, sections: str | None = None) -> str:
    """CONTENT TO BOOK, step 2: read an imported source. Every passage has an id like [s12 p.4] or
    [s7 2:10-4:05] (page, timestamp, paragraph). Without sections you get an overview and the text
    from the start; pass sections="s40-s80" for more. Read all of it before proposing."""
    return importer.read(name, sections)


@mcp.tool()
@guarded("import_propose")
def import_propose(name: str, title: str, outline: list | str, audience: str = "", promise: str = "",
                   subtitle: str = "", output: str | None = None, author: str = "", notes: str = "") -> str:
    """CONTENT TO BOOK, step 3: propose the book. outline: a list of {"title", "summary",
    "sources": "s3-s9, s14"}: the passages each chapter draws on (every chapter should have some).
    audience: who it's for. promise: what the reader gets. notes: tone, what to cut (ads, small
    talk, repetition), anything the operator asked for. Then SHOW the proposal to the operator and
    stop: they approve it on the dashboard's Import tab or tell you to, and only then call
    import_approve. Never approve on your own. output: ebook or lead_magnet (an import can have
    one of each, with different titles); default: the import's wanted book output."""
    meta = importer.propose(name, title, outline, audience, promise, subtitle, output, author, notes)
    return (f"{importer.ALL_OUTPUTS[meta['output_proposed']]} proposal saved, waiting for the operator's approval "
            "(dashboard: Import tab).\n\n" + importer.proposal_view(meta["proposal"]))


@mcp.tool()
@guarded("import_brief")
def import_brief(name: str, output: str = "show_notes") -> str:
    """SHOW NOTES / MARKETING PACK, step 1: the exact JSON shape and rules for output=show_notes
    (summary, chapters with timestamps, takeaways, verified quotes, people, resources) or
    output=marketing_pack (hooks, social posts per platform, email, blog post, clips to cut, quote
    cards, SEO). Read the source with import_read too, then import_draft."""
    from studio import repurpose
    out = importer._output(output)
    if out not in repurpose.FOLDERS:
        return "Books use import_propose; import_brief is for show_notes and marketing_pack."
    return repurpose.brief(name, out)


@mcp.tool()
@guarded("import_draft")
def import_draft(name: str, output: str, content: dict | str | None = None,
                 content_file: str | None = None, brand_kit: str | None = None) -> str:
    """SHOW NOTES / MARKETING PACK, step 2: save the draft (JSON in import_brief's shape). Quotes
    and quote cards must be word for word from the source or the save is refused with a list to
    fix; times must exist in the recording. Renders Markdown + HTML (show notes also a YouTube
    description; marketing packs also post files, quote-card pictures and a zip). Long JSON:
    write it to /opt/data/books-inbox/<name>.json with write_file and pass content_file. Saving
    again replaces the draft. The default brand kit styles the pages and quote cards (brand_kit:
    another kit's name, or "" for none). Then show the operator and wait for their approval."""
    from studio import repurpose
    out = importer._output(output)
    if out not in repurpose.FOLDERS:
        raise ValueError("import_draft is for show_notes and marketing_pack; books use import_propose.")
    if content is None and not content_file:
        raise ValueError("Pass content (JSON) or content_file.")
    res = repurpose.draft(name, out, content, content_file, BOOK_INBOX, brand_kit=brand_kit)
    return repurpose.summary(res, out)


@mcp.tool()
@guarded("import_cut_clips")
def import_cut_clips(name: str, clips: str | None = None, aspects: str = "9:16",
                     captions: str = "highlight", hook: bool = True) -> str:
    """MARKETING PACK: cut the pack's clips into ready-to-post videos (background job; check it with
    studio_jobs). clips: "1,3" or leave out for all. aspects: "9:16" (Shorts/Reels/TikTok), "1:1",
    "16:9", or several, e.g. "9:16,1:1". captions: highlight (word by word), pop, box, subtle, none.
    hook=True puts the clip's hook as a headline at the top. Starts/ends snap to sentence edges.
    YouTube sources: only that stretch is downloaded. Audio-only sources get a waveform video.
    Saves into the import's outputs/marketing-pack/clips/. Never post them yourself."""
    from studio import clipcut
    d, pkg, meta = importer.load(name)
    if "marketing_pack" not in meta.get("drafts", {}):
        raise ValueError("No marketing pack yet: make one with import_brief + import_draft first.")
    if captions not in clipcut.CAPTION_STYLES:
        raise ValueError(f"captions must be one of {', '.join(clipcut.CAPTION_STYLES)}")
    job = jobqueue.add("clips", f"{pkg['title'][:60]} clips",
                       {"name": d.name, "clips": clips, "aspects": aspects, "captions": captions, "hook": hook})
    return f"Queued clip cutting.\n{jobqueue.summary(job)}\nCheck it with studio_jobs(job_id)."


@mcp.tool()
@guarded("import_approve")
def import_approve(name: str, title: str | None = None, author: str | None = None,
                   output: str | None = None, brand_kit: str | None = None, template: str | None = None) -> str:
    """ONLY after the operator said yes in this chat. Default (or output=ebook/lead_magnet): creates
    the book project from the proposal, outline approved, chapters linked to their source passages
    (book_context shows them while you write). output=show_notes or marketing_pack: marks that
    draft approved (final). Never post, send or publish it anywhere yourself. The book uses the
    default brand kit unless brand_kit names another ("" = unbranded); lead magnets get the
    workbook template at letter size (template overrides, see book_plan). When both an ebook and
    a lead-magnet outline are waiting, say which with output=ebook or output=lead_magnet."""
    if output:
        out = importer._output(output)
        if out in importer.DOCS:
            from studio import repurpose
            repurpose.approve(name, out)
            return f"{importer.DOCS[out]} approved. The files are in the import's outputs folder."
    b = importer.approve(name, title, author, brand_kit, template, output=output)
    from studio.books.templates import resolve
    st = resolve(b)
    look = f" Look: {st['name']} template" + (f", brand kit '{b['brand']}'." if st["kit"] else ", no brand kit.")
    return (f"Created the book '{b['title']}' ({len(b['outline'])} chapters, outline approved).{look} "
            f"Write it with book_context + book_write, chapter by chapter.")


@mcp.tool()
@guarded("import_repurpose")
def import_repurpose(name: str, outputs: str = "everything", redo: bool = False) -> str:
    """REPURPOSE EVERYTHING for an import that's already in: background Jarvis runs draft each
    output that isn't drafted yet (outputs: "everything" or e.g. "lead_magnet, marketing_pack"),
    one at a time, a few minutes each. redo=True drafts again even if a draft is waiting (not
    approved ones). Each part waits for the operator's approval on the Import tab. Use when the
    operator asks for it; to do one part yourself in chat, use import_propose / import_draft."""
    from studio import handoff
    d, pkg, meta = importer.load(name)
    want = importer.outputs_from(outputs)
    jobs, skipped = [], []
    for o in want:
        st = importer.part_state(meta, o)
        if st == "approved" or (st in ("proposed", "draft") and not redo):
            skipped.append(f"{importer.ALL_OUTPUTS[o]} ({importer.PART_TEXT[st]})")
            continue
        jobs.append(handoff.queue(d.name, o, via="hermes"))
    out = []
    if jobs:
        out.append("Jarvis runs queued: " + ", ".join(f"{j['title']} [{j['id']}]" for j in jobs)
                   + ". Each waits for approval on the Import tab when it's done.")
    if skipped:
        out.append("Skipped: " + "; ".join(skipped) + (" (redo=True to draft waiting ones again)" if not redo else ""))
    return "\n".join(out) or "Nothing to do."


@mcp.tool()
@guarded("brand_kit")
def brand_kit(name: str | None = None, colors: dict | list | str | None = None, fonts: str | None = None,
              logo: str | None = None, logo_light: str | None = None, author: str | None = None,
              tagline: str | None = None, website: str | None = None, socials: list | str | None = None,
              about: str | None = None, cta: dict | str | None = None, template: str | None = None,
              make_default: bool = False, delete: bool = False) -> str:
    """The operator's BRAND KITS for books, lead magnets, show notes and quote cards. No arguments:
    list kits, font pairs and templates. name only: show that kit. name + fields: create or update
    it (ONLY with details the operator gave you; never invent a website, bio or offer).
    colors: {"primary": "#14213d", "accent": "#fca311", "ink": text, "paper": page} (ink/paper
    optional). fonts: classic, modern, editorial, geometric, friendly, elegant or bookish.
    logo: a HOST image path (PNG/SVG/JPEG, e.g. ~/Pictures/logo.png or a dashboard upload);
    logo_light: a white/light version for dark backgrounds; "" removes. about: author bio for the
    book's About page. cta: {"heading", "text", "button", "url"} for the closing call-to-action
    page. template: the kit's usual book template (classic, modern, workbook, bold). The first kit
    becomes the default; make_default=True switches. New imports use the default kit; existing
    books change only with book_plan(brand_kit=...). delete=True removes the kit."""
    from studio import brand
    from studio.books.templates import TEMPLATES
    if delete:
        if not name:
            raise ValueError("Name the kit to delete.")
        brand.delete(name)
        return f"Deleted the brand kit '{name}'."
    fields = dict(fonts=fonts, author=author, tagline=tagline, website=website, socials=socials, about=about,
                  template=template)
    if name and (colors is not None or logo is not None or logo_light is not None or cta is not None
                 or make_default or any(v is not None for v in fields.values())):
        kit = brand.save(name, colors=colors, logo=logo, logo_light=logo_light, cta=cta, make_default=make_default,
                         **fields)
        return "Saved.\n" + brand.describe(kit) + "\nRebuild a book (book_build) to see it."
    if name:
        return brand.describe(brand.load(name))
    kits = brand.list_kits()
    out = ["Brand kits: " + (", ".join(k["name"] + (" (default)" if k["default"] else "") for k in kits) or "none yet")]
    out.append("Font pairs: " + "; ".join(f"{k}: {v[2]}" for k, v in brand.FONT_PAIRS.items()))
    out.append("Templates: " + "; ".join(f"{k}: {v[0]}" for k, v in TEMPLATES.items()))
    return "\n".join(out)


@mcp.tool()
@guarded("play_today")
def play_today() -> str:
    """What was written today (treatments and scripts) with links to the Google Docs."""
    from studio import plays
    return plays.today_summary()


@mcp.tool()
@guarded("wake_gamface16")
def studio_wake_gamface16() -> str:
    """Wake up GAMFace16 (the Windows PC with the graphics card) if it is asleep, or check that it is
    on and ComfyUI is ready. Can take up to 4 minutes. New songs wake it by themselves, so use this
    only when the user asks to wake it or check it. It cannot turn the PC off or control it."""
    from studio import remote_song
    return remote_song.wake()


class BearerAuth:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            if scope["path"] == "/health":
                await send({"type": "http.response.start", "status": 200,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": b'{"status":"ok"}'})
                return
            given = dict(scope["headers"]).get(b"authorization", b"").decode()
            if not hmac.compare_digest(given, f"Bearer {TOKEN}"):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    jobqueue.start_worker()
    uvicorn.run(BearerAuth(mcp.streamable_http_app()), host=BIND, port=PORT)

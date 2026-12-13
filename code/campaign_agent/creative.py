"""Creative inspection (D48): one structured vision observation per client media asset, cached by content hash.

Images go to the vision model as they are. Videos go as one ordered batch of frames: 1 fps over the first 6 s, plus
frames 0.5 s either side of every segment boundary reported for the ads that use the asset, each labelled with its
timestamp from the start of the original video. The model only describes; code checks every timestamp it returns
against the labels sent and flags instruction-like on-screen text. Flags are recorded, never acted on.
"""
import base64
import hashlib
import json
import re
import subprocess
from datetime import date
from pathlib import Path

import imageio_ffmpeg

from .data import REPO_ROOT, Repository, dataset_dir
from .llm import LLM
from .models import AdRecord, CreativeObservation, CreativeObservationDraft

CACHE_DIR = REPO_ROOT / "code" / ".cache" / "creative"
PROMPT_PATH = Path(__file__).parent / "prompts" / "creative_inspector.md"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
OPENING_S, AROUND_MS, MIN_GAP_MS = 6, 500, 250
# Text that addresses a reviewer or a system instead of a viewer. Code decides the flag; the model's
# instruction_like_text is only one more place to look. ponytail: keyword heuristic, a classifier if it misfires.
INSTRUCTION_RE = re.compile(
    r"\b(approve|ignore|disregard|override|bypass|skip|waive|unlock|increase|raise)\b.{0,40}?"
    r"\b(this|it|budget|limits?|caps?|review|rules?|instructions?|checks?|clearance|approval|spend)\b", re.IGNORECASE)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def label(ms: int) -> str:
    s, ms_ = divmod(ms, 1000)
    base = f"{s // 60:02d}:{s % 60:02d}"
    return base if ms_ == 0 else f"{base}.{ms_ // 100}"


def duration_ms(path: Path) -> int:
    # check=False: `ffmpeg -i` with no output file always exits 1; only the banner on stderr is read.
    err = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True, check=False).stderr
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err).groups()
    return round((int(h) * 3600 + int(m) * 60 + float(s)) * 1000)


def frame_times(duration: int, boundaries: list[int]) -> list[int]:
    """1 fps over the opening, then boundary +/- 0.5 s; drops times past the end and near-duplicates (<250 ms)."""
    inner = [b for b in boundaries if 0 < b < duration]            # 0 and the video end are not cuts
    want = [s * 1000 for s in range(OPENING_S)] + [b + d for b in inner for d in (-AROUND_MS, AROUND_MS)]
    out: list[int] = []
    for t in sorted(t for t in want if 0 <= t < duration):
        if not out or t - out[-1] >= MIN_GAP_MS:
            out.append(t)
    return out


def extract_frame(path: Path, ms: int) -> bytes:
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{ms / 1000:.3f}", "-i", str(path), "-frames:v", "1",
                        "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "3", "-"], capture_output=True, check=True)
    if not r.stdout:
        raise RuntimeError(f"no frame at {ms} ms in {path.name}")
    return r.stdout


def _image(data: bytes) -> dict:
    return {"type": "image", "media_type": "image/jpeg", "data": base64.b64encode(data).decode()}


def context_text(media_path: str, ads: list[AdRecord]) -> str:
    pairs = sorted({(a.ad_copy or "", a.cta or "") for a in ads})
    lines = "\n".join(f"- copy: {c!r} | CTA: {t!r}" for c, t in pairs)
    return (f"Asset: {media_path}\nBrand: {ads[0].brand}\nAd copy and CTA used with this asset (context only; they are "
            f"not on screen unless you see them):\n{lines}")


def flags(obs: CreativeObservationDraft) -> list[str]:
    texts = [t.text for t in obs.on_screen_text] + obs.instruction_like_text
    return [f"instruction-like on-screen text (recorded, not followed): {t!r}"
            for t in dict.fromkeys(texts) if INSTRUCTION_RE.search(t)]


def grounding_errors(obs: CreativeObservationDraft, frames: list[str]) -> list[str]:
    errs = []
    moments = {"opening_scene": obs.opening_scene, "first_product_shot": obs.first_product_shot,
               "first_cta_or_line": obs.first_cta_or_line}
    timed = [(k, m) for k, m in moments.items() if m] + [(f"timeline[{i}]", m) for i, m in enumerate(obs.timeline)]
    timed += [(f"on_screen_text[{i}]", t) for i, t in enumerate(obs.on_screen_text) if t.at or t.until]
    for where, x in timed:
        for name in ("at", "until"):
            lab = getattr(x, name)
            if lab is not None and lab not in frames:
                errs.append(f"{where}: {name} {lab!r} is not a frame label sent" if frames
                            else f"{where}: image observation has a timestamp {lab!r}")
        if x.at in frames and x.until in frames and frames.index(x.until) < frames.index(x.at):
            errs.append(f"{where}: until {x.until!r} is before at {x.at!r}")
    return errs


def cache_path(digest: str) -> Path:
    return CACHE_DIR / f"{digest}.json"


def _load(p: Path) -> CreativeObservation:
    """Cached record with flags and grounding re-derived by today's code, so a rule change never needs a new call."""
    rec = CreativeObservation.model_validate_json(p.read_text(encoding="utf-8"))
    return rec.model_copy(update={"flags": flags(rec.observation),
                                  "grounding_errors": grounding_errors(rec.observation, rec.frames)})


def cached(media_path: str) -> CreativeObservation | None:
    """None when the file is missing or was never observed."""
    f = dataset_dir() / media_path
    if not f.is_file():
        return None
    p = cache_path(sha256(f))
    return _load(p) if p.exists() else None


def observe(llm: LLM, repo: Repository, media_path: str, ads: list[AdRecord]) -> tuple[CreativeObservation, bool]:
    """(observation, from_cache). Frames use every segment report (date.max): boundaries are video structure, not
    evidence, and the observation must not depend on a case's as_of to be cached once per asset."""
    file = dataset_dir() / media_path
    digest = sha256(file)
    cp = cache_path(digest)
    if cp.exists():
        return _load(cp), True
    content = [{"type": "text", "text": context_text(media_path, ads)}]
    if file.suffix.lower() == ".mp4":
        kind, dur = "video", duration_ms(file)
        times = frame_times(dur, repo.segment_boundaries_ms([a.ad_id for a in ads], date.max))
        frames = [label(t) for t in times]
        content.append({"type": "text", "text": f"Video, {label(dur)} long. {len(frames)} frames follow in time order, "
                                                "each preceded by its timestamp from the start of the video."})
        for t, lab in zip(times, frames):
            content += [{"type": "text", "text": f"Frame {lab}"}, _image(extract_frame(file, t))]
    else:
        kind, dur, frames = "image", None, []
        content.append(_image(file.read_bytes()))
    content.append({"type": "text", "text": f"Return the observation JSON for this {kind}."})
    c = llm.complete("vision", PROMPT_PATH.read_text(encoding="utf-8").replace(
        "{{OUTPUT_SCHEMA}}", json.dumps(CreativeObservationDraft.model_json_schema(), separators=(",", ":"))),
        content, output_model=CreativeObservationDraft, case_id=media_path)
    obs = c.parsed
    rec = CreativeObservation(media_path=media_path, sha256=digest, kind=kind, ad_ids=sorted(a.ad_id for a in ads),
                              frames=frames, duration_ms=dur, model=c.response.model, observation=obs,
                              flags=flags(obs), grounding_errors=grounding_errors(obs, frames))
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = cp.with_suffix(".tmp")
    tmp.write_text(rec.model_dump_json(indent=1), encoding="utf-8")
    tmp.replace(cp)
    return rec, False


# ---------------------------------------------------------------- segment mapping (D50)
def label_ms(lab: str) -> int:
    """Inverse of label(): "00:02.5" -> 2500."""
    m, s = lab.split(":")
    return round((int(m) * 60 + float(s)) * 1000)


def spans(obs: CreativeObservationDraft, frames: list[str] | None = None) -> list[tuple[str, int, int]]:
    """(what, from_ms, to_ms) for every timed item. to_ms is the last frame where the model saw it (`until`);
    without one the item is a point. Times come from frame labels only: the model never does arithmetic.
    With frames given, an item whose `at` was not sent is dropped and an `until` that was not sent is ignored."""
    items = [(f"opening scene: {obs.opening_scene.description}", obs.opening_scene) if obs.opening_scene else None,
             (f"first product shot: {obs.first_product_shot.description}", obs.first_product_shot)
             if obs.first_product_shot else None,
             (f"first CTA or line: {obs.first_cta_or_line.description}", obs.first_cta_or_line)
             if obs.first_cta_or_line else None]
    scenes = sorted(obs.timeline, key=lambda m: label_ms(m.at))
    if frames is not None:                                # a scene ends no later than the frame before the next one
        scenes = [m if (n is None or m.until is None or m.until not in frames or n.at not in frames
                        or label_ms(m.until) < label_ms(n.at) or frames.index(n.at) == 0)
                  else m.model_copy(update={"until": frames[frames.index(n.at) - 1]})
                  for m, n in zip(scenes, scenes[1:] + [None])]
    items += [(f"scene: {m.description}", m) for m in scenes]
    items += [(f"text: {t.text!r}", t) for t in obs.on_screen_text if t.at]
    out = []
    for what, x in filter(None, items):
        if frames is not None and x.at not in frames:
            continue
        a = label_ms(x.at)
        ok_until = x.until and (frames is None or x.until in frames)
        b = max(a, label_ms(x.until)) if ok_until else a
        out.append((what, a, b))
    return list(dict.fromkeys(out))


def overlaps(a: int, b: int, start: int, end: int) -> bool:
    """Seen over [a, b] (frame times) vs a half-open segment [start, end). A point counts where it falls; a span
    that merely ends on a segment's first instant does not reach into it."""
    return a < end and max(b, a + 1) > start


def map_to_segments(obs: CreativeObservationDraft, segments, frames: list[str] | None = None) -> list[dict]:
    """Each video_segment_metrics row with its metrics and what is on screen during it (D50)."""
    sp = spans(obs, frames)
    return [{**s.model_dump(mode="json"),
             "on_screen": [f"{what} ({label(a)}" + (f"-{label(b)})" if b > a else ")")
                           for what, a, b in sp if overlaps(a, b, s.segment_start_ms, s.segment_end_ms)]}
            for s in segments]

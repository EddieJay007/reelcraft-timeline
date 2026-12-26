"""ReelCraft: declarative, non-destructive local video timelines."""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

VERSION = "0.1.0"
TRANSITIONS = {"cut", "fade", "wipeleft", "wiperight", "slideup", "slidedown", "dissolve"}
MAX_CLIPS = 100


class TimelineError(ValueError):
    pass


@dataclass(frozen=True)
class Clip:
    path: Path
    start: float
    end: float
    speed: float
    gain: float
    fit: str
    transition: str
    overlap: float
    name: str

    @property
    def duration(self):
        return (self.end - self.start) / self.speed


@dataclass(frozen=True)
class Caption:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Timeline:
    width: int
    height: int
    fps: int
    clips: tuple
    captions: tuple

    @property
    def duration(self):
        return sum(c.duration - c.overlap for c in self.clips)


def number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise TimelineError(f"{name}: expected a finite number")
    if not low <= value <= high:
        raise TimelineError(f"{name}: expected {low} to {high}")
    return float(value)


def integer(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise TimelineError(f"{name}: expected integer {low} to {high}")
    return value


def validate(data, base=Path(".")):
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise TimelineError("Expected timeline version 1")
    settings = data.get("output", {})
    if not isinstance(settings, dict):
        raise TimelineError("output must be an object")
    width = integer(settings.get("width", 1920), "width", 16, 3840)
    height = integer(settings.get("height", 1080), "height", 16, 3840)
    fps = integer(settings.get("fps", 30), "fps", 12, 60)
    if width % 2 or height % 2:
        raise TimelineError("Output dimensions must be even")
    source = data.get("clips")
    if not isinstance(source, list) or not 1 <= len(source) <= MAX_CLIPS:
        raise TimelineError(f"Timeline must have 1–{MAX_CLIPS} clips")
    clips = []
    for i, item in enumerate(source):
        prefix = f"clip {i+1}"
        if not isinstance(item, dict):
            raise TimelineError(f"{prefix}: expected object")
        path = item.get("file")
        if not isinstance(path, str) or not path.strip() or "://" in path or "\x00" in path:
            raise TimelineError(f"{prefix}: expected local file path")
        name = item.get("name", Path(path).name)
        if not isinstance(name, str) or len(name) > 200:
            raise TimelineError(f"{prefix}: invalid name")
        start = number(item.get("in", 0), f"{prefix} in", 0, 86400)
        end = number(item.get("out"), f"{prefix} out", 0, 86400)
        speed = number(item.get("speed", 1), f"{prefix} speed", .25, 4)
        gain = number(item.get("gain_db", 0), f"{prefix} gain_db", -60, 12)
        raw_length = (end - start) / speed
        if raw_length < 1 / fps:
            raise TimelineError(f"{prefix}: trim must cover at least one output frame")
        fit = item.get("fit", "contain")
        if fit not in ("contain", "cover"):
            raise TimelineError(f"{prefix}: fit must be contain or cover")
        transition = item.get("transition", {"type": "cut"})
        if not isinstance(transition, dict) or not isinstance(transition.get("type"), str):
            raise TimelineError(f"{prefix}: invalid transition")
        kind = transition["type"]
        if kind not in TRANSITIONS:
            raise TimelineError(f"{prefix}: unsupported transition")
        overlap = number(transition.get("duration", 0), f"{prefix} overlap", 0, 10)
        if kind == "cut" and overlap != 0:
            raise TimelineError(f"{prefix}: cut must have zero overlap")
        if kind != "cut":
            if not clips:
                raise TimelineError("The first clip cannot have a transition")
            if overlap < 1 / fps or overlap >= min(raw_length, clips[-1].duration - clips[-1].overlap):
                raise TimelineError(f"{prefix}: transition must fit both clips without consuming an earlier overlap")
        clips.append(Clip((base / path).resolve(), start, end, speed, gain, fit, kind, overlap, name))
    total = sum(c.duration - c.overlap for c in clips)
    raw = data.get("captions", [])
    if not isinstance(raw, list) or len(raw) > 1000:
        raise TimelineError("captions must be an array of at most 1000 entries")
    captions = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise TimelineError(f"caption {i+1}: expected object")
        start = number(item.get("start"), "caption start", 0, total)
        end = number(item.get("end"), "caption end", 0, total)
        content = item.get("text")
        if end - start < .001 or not isinstance(content, str) or not content.strip() or len(content) > 500:
            raise TimelineError(f"caption {i+1}: invalid range or text")
        # Empty lines and control characters can break SRT cue structure.
        content = "\n".join(line.strip() for line in content.replace("\r", "").split("\n") if line.strip())
        if any(ord(c) < 32 and c not in "\n\t" for c in content):
            raise TimelineError("caption contains unsupported control characters")
        captions.append(Caption(start, end, content))
    captions.sort(key=lambda c: c.start)
    if any(b.start < a.end for a, b in zip(captions, captions[1:])):
        raise TimelineError("Caption cues cannot overlap")
    return Timeline(width, height, fps, tuple(clips), tuple(captions))


def load_timeline(path):
    path = Path(path)
    try:
        if path.stat().st_size > 2_000_000:
            raise TimelineError("Timeline manifest exceeds 2 MB")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as e:
        raise TimelineError(f"Cannot read timeline: {e}") from e
    return validate(data, path.resolve().parent)


def format_seconds(value):
    return f"{value:.9f}".rstrip("0").rstrip(".") or "0"


def probe(path, binary="ffprobe"):
    if not path.is_file():
        raise TimelineError(f"Media file not found: {path}")
    cmd = [binary, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
        payload = json.loads(result.stdout)
    except FileNotFoundError as e:
        raise TimelineError("ffprobe was not found; install FFmpeg from its official distribution") from e
    except (subprocess.SubprocessError, json.JSONDecodeError) as e:
        raise TimelineError(f"Could not probe {path.name}: {e}") from e
    video = next((s for s in payload.get("streams", []) if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise TimelineError(f"No video stream: {path.name}")
    audio = next((s for s in payload.get("streams", []) if s.get("codec_type") == "audio"), None)
    try:
        duration = float(video.get("duration") or payload.get("format", {}).get("duration"))
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError
    except (ValueError, TypeError) as e:
        raise TimelineError(f"Cannot determine duration: {path.name}") from e
    return {"duration": duration, "video_index": int(video["index"]), "audio_index": int(audio["index"]) if audio else None}


def tempo_filters(speed):
    factors = []
    while speed > 2:
        factors.append(2)
        speed /= 2
    while speed < .5:
        factors.append(.5)
        speed *= 2
    factors.append(speed)
    return ",".join(f"atempo={format_seconds(f)}" for f in factors)


def timeline_layout(timeline):
    position = 0.0
    entries = []
    for i, clip in enumerate(timeline.clips):
        start = position - clip.overlap
        position = start + clip.duration
        entries.append({"index": i, "name": clip.name, "timeline_in": round(start, 6),
                        "timeline_out": round(position, 6), "source_in": clip.start,
                        "source_out": clip.end, "speed": clip.speed,
                        "transition": clip.transition, "overlap": clip.overlap})
    return {"version": 1, "duration": round(position, 6),
            "output": {"width": timeline.width, "height": timeline.height, "fps": timeline.fps},
            "clips": entries, "caption_count": len(timeline.captions)}


def build_graph(timeline, media):
    if len(media) != len(timeline.clips):
        raise TimelineError("Probe metadata count differs from clip count")
    f = format_seconds
    graph = []
    w, h, fps = timeline.width, timeline.height, timeline.fps
    for i, (clip, info) in enumerate(zip(timeline.clips, media)):
        if clip.end > info["duration"] + .001:
            raise TimelineError(f"{clip.name}: source out exceeds media duration")
        span = f(clip.duration)
        # Normalize dimensions, sample aspect ratio, clock, pixel format and audio layout.
        fit = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black") if clip.fit == "contain" else (
               f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}")
        graph.append(f"[{i}:{info['video_index']}]trim=start={f(clip.start)}:end={f(clip.end)},"
                     f"setpts=(PTS-STARTPTS)/{f(clip.speed)},{fit},setsar=1,fps={fps},"
                     f"format=yuv420p,settb=AVTB[v{i}]")
        if info["audio_index"] is None:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={span},asetpts=PTS-STARTPTS[a{i}]")
        else:
            graph.append(f"[{i}:{info['audio_index']}]atrim=start={f(clip.start)}:end={f(clip.end)},"
                         f"asetpts=PTS-STARTPTS,{tempo_filters(clip.speed)},"
                         f"volume={f(clip.gain)}dB,aresample=48000,"
                         f"aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=duration={span}[a{i}]")
    video, audio = "v0", "a0"
    elapsed = timeline.clips[0].duration
    for i, clip in enumerate(timeline.clips[1:], 1):
        out_v, out_a = f"mixv{i}", f"mixa{i}"
        if clip.transition == "cut":
            graph.append(f"[{video}][{audio}][v{i}][a{i}]concat=n=2:v=1:a=1[{out_v}][{out_a}]")
        else:
            graph.append(f"[{video}][v{i}]xfade=transition={clip.transition}:duration={f(clip.overlap)}:"
                         f"offset={f(elapsed-clip.overlap)},fps={fps},format=yuv420p,settb=AVTB[{out_v}]")
            graph.append(f"[{audio}][a{i}]acrossfade=d={f(clip.overlap)}:c1=tri:c2=tri[{out_a}]")
        video, audio = out_v, out_a
        elapsed += clip.duration - clip.overlap
    return ";".join(graph), video, audio


def srt_stamp(seconds):
    ms = round(seconds * 1000)
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def write_srt(timeline):
    return "".join(f"{i}\n{srt_stamp(c.start)} --> {srt_stamp(c.end)}\n{c.text}\n\n"
                   for i, c in enumerate(timeline.captions, 1))


def render_command(timeline, media, target, subtitle_path=None, ffmpeg="ffmpeg"):
    graph, video, audio = build_graph(timeline, media)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-n", "-filter_complex_threads", "1"]
    for clip in timeline.clips:
        cmd += ["-i", str(clip.path)]
    if subtitle_path is not None:
        cmd += ["-i", str(subtitle_path)]
    cmd += ["-filter_complex", graph, "-map", f"[{video}]", "-map", f"[{audio}]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-r", str(timeline.fps), "-c:a", "aac", "-b:a", "192k",
            "-t", format_seconds(timeline.duration), "-movflags", "+faststart"]
    if subtitle_path is not None:
        cmd += ["-map", f"{len(timeline.clips)}:s:0", "-c:s", "mov_text"]
    return cmd + [str(target)]


def render(timeline, target, overwrite=False, embed=False, ffmpeg="ffmpeg", ffprobe="ffprobe"):
    target = Path(target).resolve()
    if target.suffix.lower() != ".mp4":
        raise TimelineError("Output filename must end in .mp4")
    if target in {c.path for c in timeline.clips}:
        raise TimelineError("Output must not overwrite source media")
    if target.exists() and not overwrite:
        raise TimelineError("Output exists; use --overwrite to replace it")
    if embed and not timeline.captions:
        raise TimelineError("There are no captions to embed")
    if not target.parent.is_dir():
        raise TimelineError("Output directory does not exist")
    media = [probe(c.path, ffprobe) for c in timeline.clips]
    with tempfile.TemporaryDirectory(prefix=".reelcraft-", dir=target.parent) as temp:
        temp = Path(temp)
        output = temp / "render.mp4"
        subtitle = None
        if embed:
            subtitle = temp / "captions.srt"
            subtitle.write_text(write_srt(timeline), encoding="utf-8")
        cmd = render_command(timeline, media, output, subtitle, ffmpeg)
        try:
            subprocess.run(cmd, check=True)
        except FileNotFoundError as e:
            raise TimelineError("ffmpeg not found") from e
        except subprocess.CalledProcessError as e:
            raise TimelineError(f"FFmpeg render failed (exit {e.returncode})") from e
        if overwrite:
            os.replace(output, target)
        else:
            try:
                os.link(output, target)  # Atomic no-clobber on same filesystem.
            except FileExistsError as e:
                raise TimelineError("Output was created while rendering; existing file preserved") from e
    return target


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--version", action="version", version=VERSION)
    sub = cli.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "plan", "captions", "render"):
        p = sub.add_parser(name)
        p.add_argument("timeline", type=Path)
        if name == "render":
            p.add_argument("output", type=Path)
            p.add_argument("--overwrite", action="store_true")
            p.add_argument("--embed-captions", action="store_true")
            p.add_argument("--ffmpeg", default="ffmpeg")
            p.add_argument("--ffprobe", default="ffprobe")
        if name == "plan":
            p.add_argument("--probe", action="store_true", help="Include FFmpeg graph using local media metadata")
            p.add_argument("--ffprobe", default="ffprobe")
    args = cli.parse_args(argv)
    try:
        timeline = load_timeline(args.timeline)
        if args.cmd == "validate":
            print(f"Valid: {len(timeline.clips)} clips, {timeline.duration:.3f}s")
        elif args.cmd == "plan":
            payload = timeline_layout(timeline)
            if args.probe:
                media = [probe(c.path, args.ffprobe) for c in timeline.clips]
                payload["filter_graph"] = build_graph(timeline, media)[0]
            print(json.dumps(payload, indent=2))
        elif args.cmd == "captions":
            print(write_srt(timeline), end="")
        else:
            path = render(timeline, args.output, args.overwrite, args.embed_captions,
                          args.ffmpeg, args.ffprobe)
            print(f"Rendered {path}")
        return 0
    except (TimelineError, OSError) as e:
        print(f"ReelCraft: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

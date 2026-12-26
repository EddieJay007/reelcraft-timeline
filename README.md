# ReelCraft Timeline

A declarative, repeatable video editing pipeline for creators and small
production teams. Describe an edit in a human-readable JSON file, inspect
the timeline, and render it locally using FFmpeg without changing original media.

**Early release: 0.1.0.** No GUI or FFmpeg binaries are bundled.

## Capabilities

- Frame-rate and aspect-ratio normalization, with contain/cover framing.
- Non-destructive in/out trims and variable playback speed (0.25–4×).
- Clip audio gain, tempo adjustment, stereo conversion and silence for clips
  without an audio track.
- Cuts, crossfades, directional wipes/slides and dissolve transitions.
- Timeline validation, duration calculation, edit-plan JSON, SRT caption
  generation and optional embedded MP4 subtitles.
- H.264/AAC MP4 export with an atomic no-clobber output workflow.

## Getting started

Requirements: Python 3.9+, FFmpeg and ffprobe on your PATH. Python has no
runtime package dependencies. Install FFmpeg using your operating system's
official package source ([FFmpeg downloads](https://ffmpeg.org/download.html)).
FFmpeg needs the libx264 encoder.

```sh
git clone https://github.com/EddieJay007/reelcraft-timeline.git
cd reelcraft-timeline
python3 reelcraft.py validate examples/demo.json
python3 reelcraft.py plan examples/demo.json
python3 examples/make_demo.py
python3 reelcraft.py render examples/demo.json demo.mp4 --embed-captions
python3 reelcraft.py captions examples/demo.json > demo.srt
```

The generated example uses synthetic colored grid clips, not licensed footage.
Replace them with media you own or are authorized to edit. Media paths in
a manifest are relative to that manifest.

## Timeline format (version 1)

```json
{
  "version": 1,
  "output": {"width": 1920, "height": 1080, "fps": 30},
  "clips": [
    {"file": "intro.mp4", "in": 1, "out": 5, "fit": "cover"},
    {"file": "detail.mp4", "in": 0, "out": 6, "speed": 1.5,
     "gain_db": -3, "transition": {"type": "fade", "duration": 0.5}}
  ],
  "captions": [{"start": 0.5, "end": 2.5, "text": "Hello!"}]
}
```

All timestamps are seconds. The transition belongs to the incoming clip and
overlaps the end of the previous clip. A transition must fit both clips and
cannot consume an earlier overlap. A cut uses zero overlap. Allowed
transition types: cut, fade, wipeleft, wiperight, slideup, slidedown, dissolve.
The duration of a clip is (out − in) / speed.

Caption timestamps are relative to the resulting timeline, not the source.
Overlapping captions are rejected. Use the captions command for a standalone
SRT and embed-captions for selectable (not burned-in) MP4 subtitles.

### Commands

- `validate manifest.json`: validate structure/ranges and report duration, no media needed.
- `plan manifest.json`: explain source and timeline times as JSON.
- `plan manifest.json --probe`: inspect local media and include generated FFmpeg graph.
- `captions manifest.json`: write SRT to standard output.
- `render manifest.json output.mp4`: create local MP4.
- `render ... --embed-captions`: include subtitles when declared.
- `render ... --overwrite`: explicitly replace existing output; source media is protected.

Validation errors return exit code 2. Successful commands return 0.

## Tests

`python3 -m unittest discover -s tests -v`

Unit tests exercise timing, validation, transitions, filters and caption export.
An integration test uses FFmpeg to generate and render a synthetic mixed-audio
timeline; it skips if FFmpeg/ffprobe are unavailable. GitHub Actions installs
FFmpeg and runs the tests plus a complete demo export.

## Limitations

This is a single sequential track, not a multitrack NLE. Inputs must be local
video files; all output is re-encoded. It does not preserve HDR, color
management metadata, source timecodes, or arbitrary audio channels; it
produces SDR-oriented H.264/yuv420p video and stereo AAC. Caption output is
SRT/mov_text, not animated text. Frame rounding and codec delay can produce
minor duration differences; review the result. Some codecs/transitions depend
on the installed FFmpeg build. No uploads or outbound requests are performed
by ReelCraft itself.

See [CONTRIBUTING.md](CONTRIBUTING.md) for bug reports and improvements.

## License

MIT. Independently developed; uses FFmpeg as an external executable.

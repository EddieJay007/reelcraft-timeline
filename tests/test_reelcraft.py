import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import reelcraft as r


def sample():
    return {"version": 1, "output": {"width": 320, "height": 240, "fps": 24},
            "clips": [{"file": "one.mp4", "in": 0, "out": 2},
                      {"file": "two.mp4", "in": 0, "out": 3, "speed": 1.5,
                       "transition": {"type":"fade","duration":.5}}],
            "captions": [{"start":0,"end":1,"text":"Demo"}]}


class TimelineTests(unittest.TestCase):
    def test_duration_and_overlap(self):
        t = r.validate(sample())
        self.assertAlmostEqual(t.duration, 3.5)
        self.assertEqual(r.timeline_layout(t)["clips"][1]["timeline_in"], 1.5)

    def test_relative_media_paths(self):
        t = r.validate(sample(), Path("/tmp/project"))
        self.assertEqual(t.clips[0].path, Path("/tmp/project/one.mp4").resolve())

    def test_invalid_range(self):
        d = sample(); d["clips"][0]["out"] = -1
        with self.assertRaises(r.TimelineError): r.validate(d)

    def test_transition_too_long(self):
        d = sample(); d["clips"][1]["transition"]["duration"] = 2.1
        with self.assertRaises(r.TimelineError): r.validate(d)

    def test_no_transition_on_first(self):
        d = sample(); d["clips"][0]["transition"] = {"type":"fade","duration":.1}
        with self.assertRaises(r.TimelineError): r.validate(d)

    def test_reject_url(self):
        d = sample(); d["clips"][0]["file"] = "https://example.com/movie"
        with self.assertRaises(r.TimelineError): r.validate(d)

    def test_odd_dimensions(self):
        d = sample(); d["output"]["height"] = 241
        with self.assertRaises(r.TimelineError): r.validate(d)

    def test_caption_overlap(self):
        d = sample(); d["captions"].append({"start":.3,"end":2,"text":"Overlap"})
        with self.assertRaises(r.TimelineError): r.validate(d)

    def test_caption_timestamps(self):
        self.assertEqual(r.srt_stamp(3661.005), "01:01:01,005")
        self.assertEqual(r.write_srt(r.validate(sample())), "1\n00:00:00,000 --> 00:00:01,000\nDemo\n\n")

    def test_tempo_chain(self):
        self.assertEqual(r.tempo_filters(.25), "atempo=0.5,atempo=0.5")
        self.assertEqual(r.tempo_filters(4), "atempo=2,atempo=2")

    def test_graph_silence_crossfade_and_speed(self):
        t = r.validate(sample())
        graph, v, a = r.build_graph(t, [{"duration":2,"video_index":0,"audio_index":None},
            {"duration":3,"video_index":0,"audio_index":1}])
        self.assertIn("anullsrc", graph)
        self.assertIn("xfade=transition=fade:duration=0.5:offset=1.5", graph)
        self.assertIn("atempo=1.5", graph)
        self.assertIn("acrossfade=d=0.5", graph)
        self.assertEqual((v,a),("mixv1","mixa1"))

    def test_cut_and_cover_graph(self):
        d = sample(); d["clips"][1]["transition"] = {"type":"cut"}; d["clips"][1]["fit"]="cover"
        graph, _, _ = r.build_graph(r.validate(d), [{"duration":4,"video_index":0,"audio_index":None}]*2)
        self.assertIn("concat=n=2:v=1:a=1", graph)
        self.assertIn("crop=320:240", graph)

    def test_out_beyond_media(self):
        with self.assertRaises(r.TimelineError):
            r.build_graph(r.validate(sample()), [{"duration":1,"video_index":0,"audio_index":None}]*2)

    def test_example_manifest(self):
        t = r.load_timeline(Path(__file__).parents[1] / "examples/demo.json")
        self.assertAlmostEqual(t.duration, 7.4)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg runtime unavailable")
class RenderIntegrationTest(unittest.TestCase):
    def test_render_mixed_audio_crossfade_and_embedded_caption(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for filename, color, audio in [("one.mp4", "red", False), ("two.mp4", "blue", True)]:
                cmd = ["ffmpeg","-hide_banner","-loglevel","error","-f","lavfi","-i",
                       f"color=c={color}:s=320x240:r=24:d=4"]
                if audio:
                    cmd += ["-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-shortest","-c:a","aac"]
                subprocess.run(cmd+["-c:v","libx264","-pix_fmt","yuv420p",str(base/filename)],check=True)
            d = sample()
            t = r.validate(d, base)
            output = r.render(t, base/"output.mp4", embed=True)
            metadata = r.probe(output)
            self.assertAlmostEqual(metadata["duration"], t.duration, delta=.15)
            self.assertIsNotNone(metadata["audio_index"])
            with self.assertRaises(r.TimelineError): r.render(t, output)


if __name__ == "__main__": unittest.main()

"""Generate fictional, silent test footage (requires FFmpeg)."""
import subprocess
from pathlib import Path
out = Path(__file__).parent / "media"
out.mkdir(exist_ok=True)
for name, color, size in [("opening", "0x273B6A","640x360"), ("detail","0xD18C56","480x640"), ("closing","0x305F54","640x360")]:
    path = out / (name + ".mp4")
    if not path.exists():
        subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-n","-f","lavfi",
                        "-i",f"color=c={color}:s={size}:r=30:d=5",
                        "-vf","drawgrid=w=60:h=60:t=2:c=white@0.2",
                        "-c:v","libx264","-pix_fmt","yuv420p",str(path)], check=True)
print(f"Synthetic demo footage: {out}")

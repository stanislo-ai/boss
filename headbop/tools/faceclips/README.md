# faceclips

Picks the best face shots from a set of videos and cuts them into square 1080x1080 clips, 4 beats long (123 BPM ≈ 1.95 s), with no audio, for a beat-synced CapCut timeline.

1. `scan.py`: runs YuNet face detection over each video at 6 fps and records size, sharpness, yaw and roll.
2. `rank.py`: scores non-overlapping 4-beat windows and skips windows that have text overlays.
3. `render.py <video#> <start_s> <out.mp4>`: renders a face-tracked square crop below the text zone, with a light sharpen.

The paths at the top of each script point to the session's scratch folder. Change them before you reuse the scripts.

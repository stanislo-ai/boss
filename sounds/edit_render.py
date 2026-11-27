"""Render the Gumball x "Miss the Rage" edits in the neon/vocoder meme style.

Two cuts:
  v1  1:1 like the reference - the scene in original order and timing, drop
      on "Glosuj na Gumballa", ends on the VOTE GUMBALL sign on a bar line.
  v2  remix - every phrase re-timed so it starts on the 8th-note grid, drop on
      a bar line, then 4 bars of the best lines over the 808s, ending on the sign.

usage: python3 edit_render.py clip.mp4 song.mp3 outdir
"""
import os
import subprocess
import sys

import cv2
import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vocode_edit as ve  # noqa: E402
from neon import neon, W, H  # noqa: E402

SR = ve.SR
FPS = 30
# song analysis (user's mp3): music starts 0.14 s, drop transient 12.599 s, 8 intro bars
SONG_START, SONG_DROP = 0.14, 12.599
BAR = (SONG_DROP - SONG_START) / 8      # 1.5574 s  (~154 BPM)
BEAT = BAR / 4
LOOP = BAR * 4

# phrases of the clip (source seconds), from word timestamps + energy
P = {
    "jesli":      (0.00, 1.70),   # Jeśli zagłosujecie na mnie,
    "obiecuje":   (1.78, 5.78),   # obiecuję wam dać siedmiodniowy weekend i zupełnie darmowe elektryczne hulajnogi.
    "hulajnogi":  (4.10, 5.78),   # darmowe elektryczne hulajnogi.
    "kranow":     (5.80, 7.70),   # Z kranów wody pitnej będzie płynąć cola,
    "chodniki":   (7.76, 9.76),   # a chodniki będą się same poruszać.
    "ijeszcze":   (9.84, 10.30),  # I jeszcze?
    "dostawcy":   (10.64, 13.84), # Dostawcy pizzy będą mogli jeździć na sygnale.
    "glosuj":     (14.12, 15.12), # Głosuj na Gumballa.  (sign slams in at 14.7)
    "internet":   (15.14, 16.90), # Muszę tylko to wrzucić w Internecie.
}


def seg(src0, src1, dst, video_until=None, mute_after=None):
    """one edit: source [src0, src1) placed at output time dst.
    video keeps running (silent) until video_until (source s), then holds."""
    return dict(src0=src0, src1=src1, dst=dst, vend=video_until or src1,
                mute=mute_after or src1)


def q8(t):
    """next 8th-note grid point at or after t."""
    g = BEAT / 2
    return np.ceil(t / g - 1e-6) * g


def next_bar(t):
    return np.ceil(t / BAR - 1e-6) * BAR


# ------------------------------------------------------------------ cut lists
SLAM = 14.70  # source time the VOTE GUMBALL sign hits the screen ("na | GUM-balla")


def cut_v1():
    edl = [seg(0.0, 16.90, 0.0, video_until=16.85)]
    drop = SLAM                                   # drop on the sign + "GUM-balla"
    end = drop + 2 * BAR                          # sign holds to the bar line
    return edl, drop, end


def cut_v2():
    pick = SLAM - P["glosuj"][0]                  # "Głosuj na" pickup before the drop
    order = ["jesli", "obiecuje", "kranow", "chodniki", "ijeszcze", "dostawcy"]
    for skip in ([], ["ijeszcze"]):
        edl, t = [], 0.0
        use = [k for k in order if k not in skip]
        for i, k in enumerate(use):
            a, b = P[k]
            t = 0.0 if i == 0 else q8(t + 0.04)
            nxt = P[use[i + 1]][0] if i + 1 < len(use) else P["glosuj"][0]
            edl.append(seg(a, b, t, video_until=nxt))
            t += b - a
        drop = next_bar(t + 0.03 + pick)
        if drop - pick - t < 0.45:               # no dead air before the drop
            break
    # pickup into the drop, sign slams on the bar line
    a, b = P["glosuj"]
    edl.append(seg(a, b, drop - pick, video_until=15.60))
    # bar 2: darmowe elektryczne hulajnogi / then: a chodniki będą się same poruszać
    a, b = P["hulajnogi"]
    edl.append(seg(a, b, drop + BAR, video_until=b + 0.05))
    t = drop + BAR + (b - a)
    a, b = P["chodniki"]
    at = q8(t + 0.04)
    edl.append(seg(a, b, at, video_until=b + 0.05))
    t = at + (b - a)
    # last "Głosuj na GUM-balla": sign slams on the next free bar line, holds one bar
    slam2 = next_bar(t + 0.04 + pick)
    a, b = P["glosuj"]
    edl.append(seg(a, b, slam2 - pick, video_until=16.85))
    end = slam2 + BAR
    return edl, drop, end


# ------------------------------------------------------------------ assembly
def build_dialogue(clip, edl, n):
    out = np.zeros(n)
    f = int(0.008 * SR)
    for s in edl:
        a, b = int(s["src0"] * SR), int(min(s["src1"], s["mute"]) * SR)
        x = clip[a:b].copy()
        x[:f] *= np.linspace(0, 1, f)
        x[-f:] *= np.linspace(1, 0, f)
        d = int(s["dst"] * SR)
        m = min(len(x), n - d)
        if m > 0:
            out[d:d + m] += x[:m]
    return out


def video_map(edl, t):
    """output time -> source time (frame to show)."""
    cur = None
    for s in edl:
        if s["dst"] <= t + 1e-9:
            cur = s
    if cur is None:
        return edl[0]["src0"]
    return min(cur["src0"] + (t - cur["dst"]), cur["vend"])


def build_music(song, n, drop):
    off = drop - SONG_DROP
    st = np.arange(n) / SR - off
    reps = np.ceil(np.maximum(SONG_START - st, 0) / LOOP)
    src = st + reps * LOOP
    idx = np.clip((src * SR).astype(int), 0, len(song) - 1)
    music = song[idx]
    for sp in np.where(np.diff(reps) != 0)[0] + 1:  # 10 ms crossfades at splices
        k = int(0.01 * SR)
        w = np.linspace(0, 1, k)[:, None]
        prev = song[np.clip(((src[sp:sp + k] + LOOP * (reps[sp - 1] - reps[sp])) * SR).astype(int), 0, len(song) - 1)]
        music[sp:sp + k] = prev * (1 - w) + music[sp:sp + k] * w

    def midi_at(lead_t, lead_m):
        def curve(t):
            s = t - off
            s = np.where(s < SONG_START, s + LOOP * np.ceil((SONG_START - s) / LOOP), s)
            return np.interp(s, lead_t, lead_m)
        return curve
    return music, off, midi_at


def render(name, clip_path, song_path, outdir, edl, drop, end, dry=0.3, duck=0.5,
           music_gain=0.5, flatten=0.3):
    clip = ve.read_audio(clip_path)
    song = ve.read_audio(song_path, mono=False)
    n = int(round(end * SR))
    dlg = build_dialogue(clip, edl, n)
    music, off, midi_at = build_music(song, n, drop)
    lt, lm = ve.track_lead(song.mean(1))
    carrier = ve.make_carrier(midi_at(lt, lm), n)

    voc = ve.compress(ve.vocode(dlg, carrier, flatten), -22, 4)
    dry_v = ve.compress(sosfilt(butter(2, [180, 9000], "bp", fs=SR, output="sos"), dlg), -24, 4)
    voice = voc + dry * dry_v
    voice /= np.abs(voice).max()
    v = ve.space(voice, BEAT)
    v /= np.abs(v).max()
    env = ve.envelope(dlg, 0.01, 0.25)
    env = np.clip(env / (np.percentile(env, 95) + 1e-12), 0, 1)
    music = music * (1 - duck * env)[:, None]
    mix = v + music * music_gain / np.abs(music).max()
    mix = np.tanh(mix * 1.1) / np.tanh(1.1)
    mix *= 0.89 / np.abs(mix).max()
    k = int(0.04 * SR)
    mix[-k:] *= np.linspace(1, 0, k)[:, None]
    wav = os.path.join(outdir, f"{name}.wav")
    sf.write(wav, mix, SR, subtype="PCM_24")

    # video: decode source once, map every output frame, neon, vertical canvas
    cap = cv2.VideoCapture(clip_path)
    frames = []
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        frames.append(fr)
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30
    nf = int(round(end * FPS))
    out = os.path.join(outdir, f"{name}.mp4")
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
         "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", wav,
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", "-shortest", out],
        stdin=subprocess.PIPE)
    cache = {}
    for i in range(nf):
        st = video_map(edl, i / FPS)
        j = int(np.clip(round(st * src_fps), 0, len(frames) - 1))
        if j not in cache:
            cache[j] = neon(frames[j])
        enc.stdin.write(cache[j].tobytes())
    enc.stdin.close()
    enc.wait()
    os.remove(wav)
    print(f"{name}: {end:.2f}s, drop at {drop:.2f}s, song offset {off:.3f}s -> {out}")
    return out


if __name__ == "__main__":
    clip, song, outdir = sys.argv[1:4]
    os.makedirs(outdir, exist_ok=True)
    e, d, t = cut_v1()
    render("gumball_rage_v1_1to1", clip, song, outdir, e, d, t)
    e, d, t = cut_v2()
    for s in e:
        print(f"  {s['dst']:6.2f}s  <- src {s['src0']:.2f}-{s['src1']:.2f}")
    render("gumball_rage_v2_remix", clip, song, outdir, e, d, t)

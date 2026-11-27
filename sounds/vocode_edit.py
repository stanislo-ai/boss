"""Vocode a clip's dialogue onto a song's lead melody and lay it on the beat.

The dialogue (modulator) is imposed on a synth lead whose pitch follows the
song's own lead line (tracked from the song), so every note change and glide
lands exactly with the music. The song is positioned so its drop hits a chosen
moment of the clip; if the drop is later than the song's intro allows, the
intro is extended by repeating its 4-bar loop. Video frames are not touched.

usage:
  python3 vocode_edit.py clip.mp4 song.mp3 out.mp4 \
      --drop-video 14.70 --drop-song 12.595 --loop 6.228 --song-start 0.14
"""
import argparse
import os
import subprocess
import tempfile

import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter
from scipy.signal import butter, fftconvolve, istft, sosfilt, stft

SR = 44100
NFFT, HOP = 2048, 256
rng = np.random.default_rng(7)


def read_audio(path, mono=True):
    with tempfile.TemporaryDirectory() as d:
        w = os.path.join(d, "a.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-vn",
                        "-ac", "1" if mono else "2", "-ar", str(SR), w], check=True)
        x, _ = sf.read(w)
    return x


# ------------------------------------------------------------- pitch tracking
def track_lead(x, fmin=450, fmax=1100, hop_s=0.01):
    """f0 (Hz) of the song's lead per 10 ms using a harmonic-sum score."""
    hop = int(hop_s * SR)
    f, _, Z = stft(x, SR, nperseg=8192, noverlap=8192 - hop)
    M = np.abs(Z)
    cand = 440 * 2 ** ((np.arange(12 * np.log2(fmin / 440) * 10,
                                  12 * np.log2(fmax / 440) * 10) / 10) / 12)
    df = f[1]
    score = np.zeros((len(cand), M.shape[1]))
    for k, w in zip((1, 2, 3, 4), (1.0, 0.6, 0.45, 0.3)):
        idx = cand * k / df
        i0 = np.floor(idx).astype(int)
        fr = (idx - i0)[:, None]
        score += w * (M[i0] * (1 - fr) + M[i0 + 1] * fr)
    f0 = cand[np.argmax(score, 0)]
    m = 69 + 12 * np.log2(f0 / 440)
    m = median_filter(m, 9)
    t = np.arange(len(m)) * hop_s
    return t, m


# ------------------------------------------------------------- vocoder
EDGES = np.geomspace(100, 15000, 41)


def band_env(f, Z):
    mag = np.abs(Z)
    E = np.zeros_like(mag)
    for lo, hi in zip(EDGES[:-1], EDGES[1:]):
        b = (f >= lo) & (f < hi)
        if b.any():
            E[b] = np.sqrt((mag[b] ** 2).mean(0, keepdims=True))
    return E


def spec(x):
    f, _, Z = stft(x, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    return f, Z


def make_carrier(midi_curve, n):
    t = np.arange(n) / SR
    pitch = midi_curve(t)
    out = np.zeros(n)
    for d in (-0.07, 0.0, 0.07):
        ph = np.cumsum(440 * 2 ** ((pitch + d - 69) / 12) / SR) + rng.random()
        out += 2 * (ph % 1) - 1                                    # saw
        out += 0.6 * np.sign(np.sin(2 * np.pi * (ph + 0.25)))      # square
        for octv, g in ((-12, 0.6), (-24, 0.35)):                 # body under the lead
            p2 = np.cumsum(440 * 2 ** ((pitch + octv + d - 69) / 12) / SR) + rng.random()
            out += g * (2 * (p2 % 1) - 1)
    return out / np.abs(out).max()


def vocode(mod, carrier, flatten=0.3):
    n = len(mod)
    mod = np.append(mod[0], mod[1:] - 0.9 * mod[:-1])  # pre-emphasis
    f, Zm = spec(mod)
    _, Zc = spec(carrier)
    _, Zn = spec(rng.standard_normal(n) * 0.3)
    Em, Ec, En = band_env(f, Zm), band_env(f, Zc), band_env(f, Zn)
    hi, lo = f > 4000, f < 1500
    r = (np.abs(Zm[hi]) ** 2).sum(0) / ((np.abs(Zm[lo]) ** 2).sum(0) + 1e-12)
    U = np.clip((r - 0.4) / 1.5, 0, 1)
    for i in range(1, Em.shape[1]):  # ~35 ms release
        Em[:, i] = np.maximum(Em[:, i], Em[:, i - 1] * 0.86)
    # flatten formants a bit + bell around the lead register so the notes ring
    tot = np.sqrt((Em ** 2).sum(0, keepdims=True)) + 1e-12
    Ef = Em ** 0.7
    Ef *= tot / (np.sqrt((Ef ** 2).sum(0, keepdims=True)) + 1e-12)
    Em = (1 - flatten) * Em + flatten * Ef
    Em *= (1 + 1.2 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 800) / 0.45) ** 2))[:, None]
    Ec = np.maximum(Ec, 0.35 * Ec.max(0, keepdims=True))  # partial whitening
    Y = Zc / (Ec + 1e-9) * Em * (1 - 0.75 * U) + Zn / (En + 1e-9) * Em * (0.04 + 0.9 * U)
    _, y = istft(Y, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    y = sosfilt(butter(4, 160, "hp", fs=SR, output="sos"), y[:n])
    y += 0.35 * sosfilt(butter(2, 3500, "hp", fs=SR, output="sos"), y)
    return y / (np.abs(y).max() + 1e-12)


# ------------------------------------------------------------- dynamics
def envelope(x, att=0.005, rel=0.15):
    """peak-ish follower on a 5 ms RMS, returns per-sample envelope."""
    w = int(0.005 * SR)
    r = np.sqrt(np.convolve(x ** 2, np.ones(w) / w, "same"))
    a, b = np.exp(-1 / (att * SR)), np.exp(-1 / (rel * SR))
    out = np.empty_like(r)
    e = 0.0
    for i, v in enumerate(r):
        e = a * e + (1 - a) * v if v > e else b * e + (1 - b) * v
        out[i] = e
    return out


def compress(x, thresh_db=-24, ratio=4.0, makeup=True):
    env = envelope(x, 0.003, 0.08)
    lvl = 20 * np.log10(env + 1e-9)
    over = np.maximum(lvl - thresh_db, 0)
    g = 10 ** (-over * (1 - 1 / ratio) / 20)
    y = x * g
    return y / (np.abs(y).max() + 1e-12) if makeup else y


# ------------------------------------------------------------- fx
def mod_delay(x, base_ms, depth_ms, rate):
    i = np.arange(len(x)) - (base_ms + depth_ms * np.sin(2 * np.pi * rate * np.arange(len(x)) / SR)) * SR / 1000
    return np.interp(i, np.arange(len(x)), x, left=0)


def shift(x, sec):
    k = int(sec * SR)
    return np.concatenate([np.zeros(k), x[:len(x) - k]])


def reverb(x, seconds, seed):
    m = int(seconds * SR)
    r = np.random.default_rng(seed)
    ir = r.standard_normal(m) * np.exp(-np.arange(m) / SR * 6.9 / seconds)
    ir = sosfilt(butter(1, 5000, "lp", fs=SR, output="sos"), ir)
    ir[: int(0.02 * SR)] = 0
    return fftconvolve(x, ir / np.sqrt((ir ** 2).sum()))[: len(x)]


def space(y, beat, wet=0.22):
    L = y + 0.4 * mod_delay(y, 11, 2.5, 0.5)
    R = y + 0.4 * mod_delay(y, 16, 2.5, 0.37)
    for k, g in enumerate([0.22, 0.14, 0.08]):  # dotted-8th ping-pong, tempo-synced
        (R if k % 2 == 0 else L)[:] += g * shift(y, 0.75 * beat * (k + 1))
    L += wet * reverb(L, 2.5, 1)
    R += wet * reverb(R, 2.5, 2)
    return np.stack([L, R], 1)


# ------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("song")
    ap.add_argument("out")
    ap.add_argument("--drop-video", type=float, required=True, help="clip time where the drop should hit")
    ap.add_argument("--drop-song", type=float, required=True, help="song time of the drop")
    ap.add_argument("--loop", type=float, required=True, help="intro loop length in s (4 bars)")
    ap.add_argument("--song-start", type=float, default=0.0, help="song time where music starts")
    ap.add_argument("--music-gain", type=float, default=0.45)
    ap.add_argument("--dry", type=float, default=0.35, help="amount of the original voice under the vocoder")
    ap.add_argument("--duck", type=float, default=0.5, help="how much the music dips while he talks (0..1)")
    ap.add_argument("--flatten", type=float, default=0.3, help="0 = most intelligible, 1 = most 'synthy'")
    ap.add_argument("--wav-out", default=None)
    a = ap.parse_args()

    clip = read_audio(a.clip)
    song = read_audio(a.song, mono=False)
    n = len(clip)
    off = a.drop_video - a.drop_song  # video_t = song_t + off

    # song positioned on the clip timeline; the intro is extended backwards by
    # repeating its loop so music plays from the first frame
    vt = np.arange(n) / SR
    st = vt - off
    reps = np.ceil(np.maximum(a.song_start - st, 0) / a.loop)
    src = st + reps * a.loop
    idx = lambda s_: np.clip((s_ * SR).astype(int), 0, len(song) - 1)
    music = song[idx(src)]
    sp = int(np.argmax(reps == 0)) if (reps > 0).any() else 0
    if sp:  # 10 ms crossfade at the splice
        k = int(0.01 * SR)
        w = np.linspace(0, 1, k)[:, None]
        cont = song[idx(st[sp:sp + k] + a.loop)]
        music[sp:sp + k] = cont * (1 - w) + music[sp:sp + k] * w
    fade = int(0.35 * SR)
    music[-fade:] *= np.linspace(1, 0, fade)[:, None]

    # lead pitch of the song, mapped onto the clip timeline
    mono = song.mean(1)
    t_s, m_s = track_lead(mono)

    def midi_curve(t_video):
        s = t_video - off
        s = np.where(s < a.song_start, s + a.loop * np.ceil((a.song_start - s) / a.loop), s)
        return np.interp(s, t_s, m_s)

    carrier = make_carrier(midi_curve, n)
    voc = compress(vocode(clip, carrier, a.flatten), -22, 4)
    # original voice, band-limited + compressed, tucked under the vocoder
    dry = sosfilt(butter(2, [180, 9000], "bp", fs=SR, output="sos"), clip)
    dry = compress(dry, -24, 4)
    voice = voc + a.dry * dry
    voice /= np.abs(voice).max()
    beat = a.loop / 16
    v = space(voice, beat)
    v /= np.abs(v).max()

    # duck the music while he talks so the words come through
    env = envelope(clip, 0.01, 0.25)
    env = np.clip(env / (np.percentile(env, 95) + 1e-12), 0, 1)
    music = music * (1 - a.duck * env)[:, None]

    mix = v * 1.0 + music * a.music_gain / np.abs(music).max()
    mix = np.tanh(mix * 1.1) / np.tanh(1.1)
    mix *= 0.89 / np.abs(mix).max()
    mix[-fade:] *= np.linspace(1, 0, fade)[:, None]

    with tempfile.TemporaryDirectory() as d:
        w = a.wav_out or os.path.join(d, "mix.wav")
        sf.write(w, mix, SR, subtype="PCM_24")
        # video copied bit-for-bit, only audio replaced
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", a.clip, "-i", w,
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-tag:v", "hvc1",
                        "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart",
                        a.out], check=True)
    print("wrote", a.out, "offset", round(off, 3), "s")


if __name__ == "__main__":
    main()

"""Vocoded "miss the rage" tag in the rage / pluggnb style.

Speech (espeak-ng words) -> band envelopes -> imposed on a bright mono lead
(+ quiet pad an octave lower) with glides. 150 BPM, G# minor.

usage: python3 rage_vocoder.py <dir with miss.wav the.wav rage.wav> <out dir>
words were made with:
  espeak-ng -v en-us -s 140 -p 35 -w miss.wav "miss"
  espeak-ng -v en-us -s 140 -p 35 -w the.wav  "the"
  espeak-ng -v en-us -s 75  -p 35 -w rage.wav "rage"
"""
import sys
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly, stft, istft, butter, sosfilt, fftconvolve

SR = 44100
BPM = 150
BEAT = 60 / BPM
NFFT, HOP = 2048, 256
WORDS_DIR, OUT = sys.argv[1], sys.argv[2]
rng = np.random.default_rng(7)


def midi(m):
    return 440 * 2 ** ((np.asarray(m, float) - 69) / 12)


def load(name):
    x, sr = sf.read(f"{WORDS_DIR}/{name}.wav")
    x = resample_poly(x, SR, sr)
    i = np.where(np.abs(x) > np.abs(x).max() * 0.02)[0]
    x = x[max(i[0] - 300, 0): i[-1] + 300]
    x = np.append(x[0], x[1:] - 0.9 * x[:-1])  # pre-emphasis
    return x / np.abs(x).max()


def spec(x):
    f, _, Z = stft(x, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    return f, Z


EDGES = np.geomspace(100, 15000, 41)


def band_env(f, Z):
    mag = np.abs(Z)
    E = np.zeros_like(mag)
    for lo, hi in zip(EDGES[:-1], EDGES[1:]):
        b = (f >= lo) & (f < hi)
        if b.any():
            E[b] = np.sqrt((mag[b] ** 2).mean(0, keepdims=True))
    return E


def word_env(name):
    f, Z = spec(load(name))
    E = band_env(f, Z)
    hi, lo = f > 4000, f < 1500
    r = (np.abs(Z[hi]) ** 2).sum(0) / ((np.abs(Z[lo]) ** 2).sum(0) + 1e-9)
    unv = np.clip((r - 0.4) / 1.5, 0, 1)
    return E, unv


def stretch(E, unv, target, keep_a=0.0, keep_b=0.0):
    """time-stretch envelope frames to `target` frames, keeping the first
    keep_a and last keep_b fraction unstretched (consonants stay crisp)."""
    n = E.shape[1]
    a, b = int(n * keep_a), int(n * keep_b)
    mid_t = max(target - a - b, 1)
    src = np.concatenate([np.arange(a), np.linspace(a, n - b - 1, mid_t), np.arange(n - b, n)])
    i0 = np.floor(src).astype(int)
    i1 = np.minimum(i0 + 1, n - 1)
    w = src - i0
    return E[:, i0] * (1 - w) + E[:, i1] * w, unv[i0] * (1 - w) + unv[i1] * w


def frames(sec):
    return int(round(sec * SR / HOP))


# ------------------------------------------------------------------ tag layout
# (word, start beat, length beats, keep_a, keep_b, gain)
LAYOUT = [
    ("miss", 0.0, 1.0, 0.25, 0.45, 1.0),
    ("the", 1.0, 0.75, 0.3, 0.3, 0.85),
    ("rage", 2.0, 3.5, 0.18, 0.22, 1.0),
]
# lead notes: (start beat, midi) — glides between consecutive notes
LEAD = [(0.0, 75), (1.0, 75), (1.85, 80), (4.6, 83)]  # D#5 D#5 -> G#5 ... -> B5
PAD = [(0.0, [52, 59, 63, 68]), (1.85, [49, 56, 61, 64])]  # E maj7 -> C#m


def build_tag(tail_beats=4.0):
    total_beats = max(s + l for _, s, l, *_ in LAYOUT) + tail_beats
    n = int(total_beats * BEAT * SR)
    f, Zn = spec(rng.standard_normal(n) * 0.3)
    nfr = Zn.shape[1]
    Em = np.zeros((len(f), nfr))
    U = np.zeros(nfr)
    for name, s, l, ka, kb, g in LAYOUT:
        E, u = word_env(name)
        E, u = stretch(E, u, frames(l * BEAT), ka, kb)
        i = frames(s * BEAT)
        m = min(E.shape[1], nfr - i)
        Em[:, i:i + m] += g * E[:, :m]
        U[i:i + m] = np.maximum(U[i:i + m], u[:m])
    # release smoothing
    for i in range(1, nfr):
        Em[:, i] = np.maximum(Em[:, i], Em[:, i - 1] * 0.86)

    t = np.arange(n) / SR
    # lead pitch curve with portamento
    pitch = np.full(n, float(LEAD[0][1]))
    for (s0, m0), (s1, m1) in zip(LEAD, LEAD[1:]):
        g0 = s1 * BEAT
        glide = 0.09 if m1 != m0 else 0.0
        if glide:
            sw = np.clip((t - g0 + glide) / glide, 0, 1)
            sw = sw * sw * (3 - 2 * sw)
        else:
            sw = (t >= g0).astype(float)
        pitch = np.where(t >= g0 - glide, m0 + (m1 - m0) * sw, pitch)
    vib = 0.12 * np.sin(2 * np.pi * 5.2 * t) * np.clip((t - 2.6 * BEAT) / 0.5, 0, 1)
    lead = np.zeros(n)
    for d in (-0.07, 0.0, 0.07):
        ph = np.cumsum(midi(pitch + vib + d) / SR) + rng.random()
        lead += 2 * (ph % 1) - 1                                   # saw
        lead += 0.6 * np.sign(np.sin(2 * np.pi * (ph + 0.25)))     # square
        ph2 = np.cumsum(midi(pitch + vib - 12 + d) / SR) + rng.random()
        lead += 0.25 * (2 * (ph2 % 1) - 1)                         # octave-down body
    pad = np.zeros(n)
    for k, (s, notes) in enumerate(PAD):
        e = PAD[k + 1][0] * BEAT if k + 1 < len(PAD) else 1e9
        gate = ((t >= s * BEAT - 0.06) & (t < e - 0.06)).astype(float)
        for m in notes:
            for d in (-0.12, 0.0, 0.12):
                ph = np.cumsum(np.full(n, midi(m + d)) / SR) + rng.random()
                pad += gate * (2 * (ph % 1) - 1)
    carrier = lead / np.abs(lead).max() + 0.07 * pad / np.abs(pad).max()

    _, Zc = spec(carrier)
    Ec, En = band_env(f, Zc), band_env(f, Zn)
    # partial whitening: bands where the carrier is weak (below the lead) stay weak
    Ec = np.maximum(Ec, 0.35 * Ec.max(0, keepdims=True))
    # flatten formants a bit so the lead line rings through (like the ref)
    tot = np.sqrt((Em ** 2).sum(0, keepdims=True)) + 1e-9
    Ef = Em ** 0.7
    Ef *= tot / (np.sqrt((Ef ** 2).sum(0, keepdims=True)) + 1e-9)
    Em = 0.35 * Em + 0.65 * Ef
    # bell boost around the lead register (D#5..B5)
    bell = 1 + 2.2 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 800) / 0.45) ** 2)
    Em = Em * bell[:, None]
    Y = Zc / (Ec + 1e-6) * Em * (1 - 0.75 * U) + Zn / (En + 1e-6) * Em * (0.04 + 0.9 * U)
    _, y = istft(Y, SR, nperseg=NFFT, noverlap=NFFT - HOP)
    y = sosfilt(butter(4, 160, "hp", fs=SR, output="sos"), y[:n])
    y[: int(0.01 * SR)] *= np.linspace(0, 1, int(0.01 * SR))
    # presence/air
    y += 0.35 * sosfilt(butter(2, 3500, "hp", fs=SR, output="sos"), y)
    return y / np.abs(y).max()


# ------------------------------------------------------------------ fx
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
    ir[: int(0.02 * SR)] = 0  # predelay
    return fftconvolve(x, ir / np.sqrt((ir ** 2).sum()))[: len(x)]


def space(y, wet=0.3):
    L = y + 0.45 * mod_delay(y, 11, 2.5, 0.5)
    R = y + 0.45 * mod_delay(y, 16, 2.5, 0.37)
    for k, g in enumerate([0.3, 0.2, 0.12]):  # dotted-8th ping-pong
        (R if k % 2 == 0 else L)[:] += g * shift(y, 0.75 * BEAT * (k + 1))
    L += wet * reverb(L, 3.0, 1)
    R += wet * reverb(R, 3.0, 2)
    return np.stack([L, R], 1)


def master(st, drive=1.3):
    st = st / np.abs(st).max()
    st = np.tanh(st * drive) / np.tanh(drive)
    return st * 0.89


# ------------------------------------------------------------------ beat
def kick808(note, length):
    n = int(length * SR)
    t = np.arange(n) / SR
    f = midi(note) * (1 + 3.0 * np.exp(-t * 38))
    ph = np.cumsum(f / SR)
    x = np.sin(2 * np.pi * ph) * np.exp(-t * 1.1) * np.clip(t / 0.003, 0, 1)
    x[-int(0.01 * SR):] *= np.linspace(1, 0, int(0.01 * SR))
    return np.tanh(x * 1.5) / np.tanh(1.5)


def hat(length=0.05, open_=False):
    n = int((0.25 if open_ else length) * SR)
    t = np.arange(n) / SR
    x = sosfilt(butter(4, 8000, "hp", fs=SR, output="sos"), rng.standard_normal(n))
    return x * np.exp(-t * (14 if open_ else 70)) * 0.35


def clap():
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    x = sosfilt(butter(2, [900, 5000], "bp", fs=SR, output="sos"), rng.standard_normal(n))
    env = np.exp(-t * 18)
    for d in (0.0, 0.011, 0.023):
        env += 0.6 * np.exp(-np.clip(t - d, 0, None) * 160) * (t >= d)
    return x * env * 0.6


def add(buf, x, t, g=1.0):
    i = int(t * SR)
    m = min(len(x), len(buf) - i)
    buf[i:i + m] += g * x[:m]


def beat(bars=4):
    n = int((bars * 4 + 4) * BEAT * SR)
    drums = np.zeros(n)
    sub = np.zeros(n)
    bass = [28, 37, 32, 32]  # E1, C#2, G#1, G#1
    pat = [0, 1.5, 2.5, 3.25]  # syncopated 808 hits per bar
    for b in range(bars):
        o = b * 4 * BEAT
        hits = pat if b % 2 == 0 else [0, 0.75, 2.5]
        for j, h in enumerate(hits):
            nxt = hits[j + 1] if j + 1 < len(hits) else 4
            add(sub, kick808(bass[b % 4], (nxt - h) * BEAT), o + h * BEAT)
        add(drums, clap(), o + 2 * BEAT)
        for s in range(8):
            add(drums, hat(), o + s * 0.5 * BEAT, 0.8 if s % 2 == 0 else 0.55)
        if b % 2 == 1:  # 1/16 triplet roll at bar end
            for r in range(6):
                add(drums, hat(0.03), o + 3 * BEAT + r * BEAT / 6, 0.4 + 0.08 * r)
        add(drums, hat(open_=True), o + 3.5 * BEAT, 0.5)
    return sub, drums


if __name__ == "__main__":
    tag = build_tag()
    sf.write(f"{OUT}/miss_the_rage_vocoded_dry.wav", tag * 0.89, SR, subtype="PCM_24")
    wet = master(space(tag))
    fade = int(0.6 * SR)
    wet[-fade:] *= np.linspace(1, 0, fade)[:, None]
    sf.write(f"{OUT}/miss_the_rage_vocoded.wav", wet, SR, subtype="PCM_24")

    # 4 bars with beat; tag on bar 1 and bar 3
    sub, drums = beat(4)
    n = len(sub)
    voc = np.zeros(n)
    add(voc, tag, 0.0)
    add(voc, tag, 8 * BEAT, 0.95)
    v = space(voc, 0.28)
    v /= np.abs(v).max()
    mix = 1.0 * v + 0.42 * sub[:, None] / np.abs(sub).max() + 0.4 * drums[:, None] / np.abs(drums).max()
    out = master(mix, 1.15)
    out[-fade:] *= np.linspace(1, 0, fade)[:, None]
    sf.write(f"{OUT}/miss_the_rage_vocoded_beat.wav", out, SR, subtype="PCM_24")
    print("done")

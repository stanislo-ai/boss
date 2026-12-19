#!/usr/bin/env python3
"""
Beat w klimacie Nettspenda (underground / plugg / rage, "glassy" i rozmyty)
zbudowany wokół sampla z nagranego głosu.

Wszystkie instrumenty są syntetyzowane w numpy. Jedyny zewnętrzny materiał
to plik z głosem, który jest:
  * odszumiany (spectral gating),
  * cięty na sylaby (chopy),
  * mocno autotune'owany vocoderem WORLD (chopy śpiewają melodię hooka),
  * odtwarzany jak w samplerze (stuttery w górę, "demon" chopy w dół, reverse).

Użycie:
    python make_beat.py [ścieżka/do/glosu.mp3]

Wyniki lądują w ./output/
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import librosa
import numpy as np
import pyloudnorm as pyln
import pyworld as pw
import scipy.signal as ss
import soundfile as sf
from scipy.ndimage import maximum_filter1d, minimum_filter1d, uniform_filter, uniform_filter1d

# --------------------------------------------------------------------------
# Globalne ustawienia
# --------------------------------------------------------------------------
SR = 44100
BPM = 150
BEAT = 60.0 / BPM          # 0.4 s
STEP = BEAT / 4            # 1/16 = 0.1 s
BAR = BEAT * 4             # 1.6 s
N_BARS = 44
TAIL = 3.0
TOTAL = int(round((N_BARS * BAR + TAIL) * SR))
FP = 5.0                   # WORLD frame period [ms]

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
rng = np.random.default_rng(1337)

# Tonacja: D-moll. Progresja i - VI - III - v  ->  Dm7 | Bbmaj7 | Fmaj7 | Am7
ROOT_808 = [38, 34, 29, 33]                       # D2, Bb1, F1, A1
PAD_CHORDS = [[50, 57, 60, 65, 69],               # Dm7
              [46, 53, 57, 62, 65],               # Bbmaj7
              [41, 53, 57, 60, 64],               # Fmaj7
              [45, 52, 55, 60, 64]]               # Am7
BELL_CHORDS = [[74, 77, 81, 84, 86],
               [70, 74, 77, 81, 82],
               [72, 76, 77, 81, 84],
               [69, 72, 76, 79, 81]]
D_MINOR = [2, 4, 5, 7, 9, 10, 0]
D_MINOR_PENTA = [2, 5, 7, 9, 0]

# Aranżacja (nazwa, pierwszy takt, liczba taktów)
SECTIONS = [("intro", 0, 4), ("hook", 4, 8), ("verse", 12, 8), ("hook2", 20, 8),
            ("bridge", 28, 4), ("hook3", 32, 8), ("outro", 40, 4)]


def section(bar: int) -> str:
    for name, b0, n in SECTIONS:
        if b0 <= bar < b0 + n:
            return name
    return "end"


# --------------------------------------------------------------------------
# Narzędzia DSP
# --------------------------------------------------------------------------
def mtof(m):
    return 440.0 * 2.0 ** ((np.asarray(m, float) - 69.0) / 12.0)


def ftom(f):
    return 69.0 + 12.0 * np.log2(np.asarray(f, float) / 440.0)


def s(t: float) -> int:
    return int(round(t * SR))


def tb(bar: float, step: float = 0.0) -> float:
    return bar * BAR + step * STEP


def stereo(x, pan: float = 0.0):
    x = np.asarray(x, float)
    if x.ndim == 2:
        return x
    a = (pan + 1.0) * np.pi / 4.0
    return np.stack([x * np.cos(a), x * np.sin(a)], 1) * np.sqrt(2.0)


def fades(x, fin=0.002, fout=0.01):
    x = np.array(x, float, copy=True)
    n = len(x)
    a, b = min(s(fin), n), min(s(fout), n)
    shape = (-1, 1) if x.ndim == 2 else (-1,)
    if a > 0:
        x[:a] *= np.linspace(0, 1, a).reshape(shape)
    if b > 0:
        x[n - b:] *= np.linspace(1, 0, b).reshape(shape)
    return x


def _sos(kind, fc, order):
    nyq = SR / 2
    if kind == "bandpass":
        fc = [max(15.0, fc[0]), min(nyq * 0.97, fc[1])]
    else:
        fc = float(np.clip(fc, 15.0, nyq * 0.97))
    return ss.butter(order, fc, btype=kind, fs=SR, output="sos")


def lp(x, fc, order=2):
    return ss.sosfilt(_sos("lowpass", fc, order), x, axis=0)


def hp(x, fc, order=2):
    return ss.sosfilt(_sos("highpass", fc, order), x, axis=0)


def bp(x, lo, hi, order=2):
    return ss.sosfilt(_sos("bandpass", (lo, hi), order), x, axis=0)


def sweep(x, kind, f0, f1, order=2, block=512):
    """Filtr z wykładniczo przestrajaną częstotliwością (blokowo, ze stanem)."""
    x = np.asarray(x, float)
    out = np.empty_like(x)
    nb = int(np.ceil(len(x) / block))
    zi = None
    for k in range(nb):
        fc = f0 * (f1 / f0) ** (k / max(1, nb - 1))
        sos = _sos(kind, fc, order)
        if zi is None:
            zi = np.zeros((sos.shape[0], 2) + x.shape[1:])
        y, zi = ss.sosfilt(sos, x[k * block:(k + 1) * block], axis=0, zi=zi)
        out[k * block:(k + 1) * block] = y
    return out


def make_ir(rt60=2.2, pre=0.015, dark=5000.0, seed=0):
    """Syntetyczna odpowiedź impulsowa pogłosu (stereo, ciemniejący ogon)."""
    r = np.random.default_rng(seed)
    n = s(rt60 * 1.3)
    t = np.arange(n) / SR
    env = 10.0 ** (-3.0 * t / rt60)
    noise = r.standard_normal((n, 2))
    bright = noise * env[:, None]
    darkn = lp(noise, dark, 1) * env[:, None] * 2.0
    w = np.clip(t / rt60, 0, 1)[:, None]
    ir = bright * (1 - w) + darkn * w
    ir = hp(ir, 170)
    a = s(0.012)
    ir[:a] *= np.linspace(0, 1, a)[:, None]
    ir = np.vstack([np.zeros((s(pre), 2)), ir])
    ir /= np.sqrt((ir ** 2).sum(0, keepdims=True))
    return ir


def conv(x, ir):
    x = stereo(x)
    y = np.stack([ss.oaconvolve(x[:, c], ir[:, c]) for c in range(2)], 1)
    return y[: len(x)]


def delay(x, dt, fb=0.4, taps=6, tone=3500.0, pingpong=True):
    x = stereo(x)
    y = np.zeros_like(x)
    d = s(dt)
    w = hp(lp(x, tone), 250)
    mono = w.mean(1)
    for k in range(1, taps + 1):
        off = k * d
        if off >= len(x):
            break
        g = fb ** (k - 1)
        if pingpong:
            y[off:, (k - 1) % 2] += mono[: len(x) - off] * g * 1.3
        else:
            y[off:] += w[: len(x) - off] * g
    return y


def wobble(x, depth_ms=1.3, rate=0.55, flutter_ms=0.12, frate=6.3):
    """Taśmowe wow & flutter (zmienne opóźnienie)."""
    x = stereo(x)
    n = len(x)
    t = np.arange(n) / SR
    d = (depth_ms * (1 + np.sin(2 * np.pi * rate * t)) / 2
         + flutter_ms * (1 + np.sin(2 * np.pi * frate * t + 1.3)) / 2) * SR / 1000.0
    idx = np.arange(n) - d - 2
    base = np.arange(n)
    return np.stack([np.interp(idx, base, x[:, c], left=0) for c in range(2)], 1)


def crush(x, bits=10, down=3):
    idx = (np.arange(len(x)) // down) * down
    q = 2.0 ** (bits - 1)
    return np.round(x[idx] * q) / q


def compress(x, thr_db=-18.0, ratio=4.0, tau=0.06, makeup_db=0.0):
    x = stereo(x)
    a = np.exp(-1.0 / (tau * SR))
    lvl = np.abs(x).max(1) ** 2
    env = np.sqrt(np.maximum(ss.lfilter([1 - a], [1, -a], lvl), 1e-12))
    db = 20 * np.log10(env)
    gr = -np.maximum(db - thr_db, 0) * (1 - 1 / ratio) + makeup_db
    return x * (10 ** (gr / 20))[:, None]


def limiter(x, ceil_db=-1.0, look=0.006):
    """Prosty limiter z look-ahead (min-hold + wygładzanie => bez przekroczeń)."""
    c = 10 ** (ceil_db / 20)
    a = np.abs(x).max(1)
    L = s(look)
    g = np.minimum(1.0, c / np.maximum(maximum_filter1d(a, 2 * L + 1), 1e-9))
    g = minimum_filter1d(g, 2 * L + 1)
    g = uniform_filter1d(g, 2 * L + 1)
    return np.clip(x * g[:, None], -c, c)


def tape_stop(x, t0, dur):
    x = stereo(x).copy()
    i0, n = s(t0), s(dur)
    r = (1 - np.arange(n) / n) ** 1.6
    pos = i0 + np.cumsum(r)
    base = np.arange(len(x))
    for c in range(2):
        x[i0:i0 + n, c] = np.interp(pos, base, x[:, c])
    x[i0:i0 + n] *= np.linspace(1, 0.0, n)[:, None] ** 0.3
    x[i0 + n:] = 0
    return x


class Bus:
    def __init__(self, name):
        self.name = name
        self.x = np.zeros((TOTAL, 2))

    def add(self, sig, t, gain=1.0, pan=0.0):
        sig = stereo(sig, pan) * gain
        i = s(t)
        if i >= TOTAL or i + len(sig) <= 0:
            return
        if i < 0:
            sig, i = sig[-i:], 0
        n = min(len(sig), TOTAL - i)
        self.x[i:i + n] += sig[:n]


# --------------------------------------------------------------------------
# Instrumenty
# --------------------------------------------------------------------------
def saw(f, n, ph0=0.0):
    """Piła z polyBLEP (bez aliasingu)."""
    dt = np.broadcast_to(np.asarray(f, float) / SR, (n,))
    ph = (ph0 + np.cumsum(dt)) % 1.0
    y = 2 * ph - 1
    m = ph < dt
    u = ph[m] / dt[m]
    y[m] -= u + u - u * u - 1
    m = ph > 1 - dt
    u = (ph[m] - 1) / dt[m]
    y[m] -= u * u + u + u + 1
    return y


def pad_note(m, dur, att=0.35, rel=0.9, voices=6, det=16.0):
    n = s(dur + rel)
    t = np.arange(n) / SR
    out = np.zeros((n, 2))
    f = float(mtof(m))
    for v in range(voices):
        c = (v / (voices - 1) - 0.5) * 2 * det
        y = saw(f * 2 ** (c / 1200), n, rng.random())
        out += stereo(y, (v / (voices - 1) - 0.5) * 1.5)
    env = np.minimum(1.0, t / att)
    rs = s(dur)
    env[rs:] *= np.exp(-(t[rs:] - dur) / (rel / 4))
    return lp(out * env[:, None] / voices, 2300, 2)


def bell(m, dur=1.5, vel=1.0, bright=1.0):
    """Szklany FM-dzwonek / e-piano."""
    n = s(dur)
    t = np.arange(n) / SR
    f = float(mtof(m))
    out = np.zeros((n, 2))
    for ch, d in enumerate((1.0015, 0.9985)):
        fc = f * d
        i1 = 1.3 * bright * np.exp(-t * 9)
        tone = np.sin(2 * np.pi * fc * t + i1 * np.sin(2 * np.pi * fc * t))
        i2 = 1.8 * bright * np.exp(-t * 12)
        shimmer = np.sin(2 * np.pi * fc * t + i2 * np.sin(2 * np.pi * fc * 3.51 * t))
        y = 0.65 * tone * np.exp(-t * 2.6) + 0.35 * shimmer * np.exp(-t * 4.5)
        y += 0.12 * np.sin(2 * np.pi * fc * 4.0 * t) * np.exp(-t * 14)
        out[:, ch] = y
    return fades(out, 0.002, 0.05) * vel


def lead_note(m, dur, m_prev=None, glide=0.05):
    """Gwizdany lead (sinus + trójkąt) z portamento i opóźnionym vibrato."""
    n = s(dur + 0.25)
    t = np.arange(n) / SR
    ft = float(mtof(m))
    if m_prev is not None:
        fp = float(mtof(m_prev))
        f = fp * (ft / fp) ** np.clip(t / glide, 0, 1)
    else:
        f = np.full(n, ft)
    vib = 1 + 0.006 * np.sin(2 * np.pi * 5.5 * t) * np.clip((t - 0.15) / 0.2, 0, 1)
    ph = 2 * np.pi * np.cumsum(f * vib) / SR
    y = 0.7 * np.sin(ph) + 0.3 * (2 / np.pi) * np.arcsin(np.sin(ph))
    y += 0.03 * bp(rng.standard_normal(n), 2000, 6000)
    env = np.minimum(1, t / 0.015)
    rs = s(dur)
    env[rs:] *= np.exp(-(t[rs:] - dur) / 0.06)
    return y * env


def b808(m, dur, glide_to=None, drive=2.4):
    n = s(dur + 0.03)
    t = np.arange(n) / SR
    f = np.full(n, float(mtof(m)))
    if glide_to is not None:
        gs = max(0.0, dur - 0.15)
        f *= (float(mtof(glide_to)) / float(mtof(m))) ** np.clip((t - gs) / 0.12, 0, 1)
    f *= 1 + 1.6 * np.exp(-t / 0.010)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR)
    amp = np.exp(-t / max(0.35, dur * 1.8)) * np.minimum(1, t / 0.0015)
    rs = s(dur)
    amp[rs:] *= np.linspace(1, 0, n - rs)
    y = y * amp
    y = np.tanh(drive * y + 0.18 * y * y) / np.tanh(drive)
    return hp(lp(y, 3800), 28)


def kick():
    n = s(0.32)
    t = np.arange(n) / SR
    f = 48 + 170 * np.exp(-t / 0.028)
    y = np.tanh(2.0 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.13))
    y += hp(rng.standard_normal(n), 2500) * np.exp(-t / 0.003) * 0.35
    return fades(y, 0.0005, 0.02)


def snare():
    n = s(0.38)
    t = np.arange(n) / SR
    body = bp(rng.standard_normal(n), 1200, 9000) * np.exp(-t / 0.085)
    tone = np.sin(2 * np.pi * np.cumsum(185 + 60 * np.exp(-t / 0.01)) / SR) * np.exp(-t / 0.05)
    cl = np.zeros(n)
    for o in (0.0, 0.009, 0.019, 0.03):
        cl += np.exp(-np.maximum(t - o, 0) / 0.0045) * (t >= o)
    clap = bp(rng.standard_normal(n), 900, 6000) * (0.8 * cl + 0.5 * np.exp(-t / 0.11))
    y = np.tanh(1.4 * (0.55 * body + 0.45 * tone + 0.7 * clap))
    return fades(y, 0.0005, 0.03)


HAT_F = np.array([205.3, 304.4, 369.6, 522.7, 540.0, 800.0])
_hat_cache: dict = {}


def hat(pitch=1.0, open_=False):
    key = (round(pitch, 2), open_)
    if key in _hat_cache:
        return _hat_cache[key]
    length, decay = (0.5, 0.16) if open_ else (0.15, 0.028)
    n = s(length)
    t = np.arange(n) / SR
    r = np.random.default_rng(7)
    y = sum(np.sign(np.sin(2 * np.pi * f * 2.2 * pitch * t + r.random() * 6.28)) for f in HAT_F)
    y = hp(y, 7000, 4) + 0.35 * hp(r.standard_normal(n), 9000, 2)
    y = fades(y * np.exp(-t / decay), 0.0004, 0.01) * 0.3
    _hat_cache[key] = y
    return y


def rim():
    n = s(0.08)
    t = np.arange(n) / SR
    y = np.sin(2 * np.pi * 1700 * t) * np.exp(-t / 0.012) + 0.5 * bp(rng.standard_normal(n), 2000, 7000) * np.exp(-t / 0.006)
    return fades(y, 0.0003, 0.01)


def riser(dur):
    n = s(dur)
    t = np.arange(n) / SR
    y = sweep(rng.standard_normal((n, 2)), "lowpass", 300, 13000, 2)
    y = hp(y, 250) * ((t / dur) ** 2.2)[:, None]
    tone = np.sin(2 * np.pi * np.cumsum(220 * 2 ** (2.5 * t / dur)) / SR) * (t / dur) ** 3 * 0.15
    return fades(y + stereo(tone), 0.01, 0.01)


def impact():
    n = s(2.8)
    t = np.arange(n) / SR
    crash = hp(rng.standard_normal((n, 2)), 3500) * np.exp(-t / 0.65)[:, None] * 0.6
    boom = np.sin(2 * np.pi * np.cumsum(38 + 70 * np.exp(-t / 0.05)) / SR) * np.exp(-t / 0.7)
    return fades(crash + stereo(np.tanh(1.5 * boom)), 0.0005, 0.2)


def vinyl(n):
    y = np.zeros(n)
    k = rng.poisson(14 * n / SR)
    y[rng.integers(0, n, k)] = rng.exponential(0.35, k) * rng.choice([-1, 1], k)
    y = bp(y, 700, 7000) * 3.0
    hiss = lp(rng.standard_normal(n), 6000) * 0.02
    return stereo(y + hiss) * np.array([1.0, 0.92])


# --------------------------------------------------------------------------
# Głos: odszumianie, chopy, WORLD autotune, sampler
# --------------------------------------------------------------------------
def denoise(y, t0, t1, strength=1.6, floor=0.12):
    n_fft, hop = 2048, 256
    S = librosa.stft(y, n_fft=n_fft, hop_length=hop)
    mag = np.abs(S)
    prof = mag[:, int(t0 * SR / hop):int(t1 * SR / hop)].mean(1, keepdims=True)
    g = np.clip(1.0 - strength * prof / (mag + 1e-10), floor, 1.0)
    g = uniform_filter(g, size=(3, 5))
    return librosa.istft(S * g, hop_length=hop, length=len(y))


def quantize(m, pcs):
    cands = np.arange(24, 108)
    cands = cands[np.isin(cands % 12, pcs)]
    return cands[np.abs(np.asarray(m)[:, None] - cands[None, :]).argmin(1)]


class Voice:
    # Przybliżone granice sylab (z analizy energii/onsetów), potem przyciągane
    # do lokalnego minimum energii.
    CHOPS = {"a": (0.22, 0.47), "b": (0.47, 0.70), "c": (1.20, 1.50),
             "d": (2.55, 2.87), "e": (3.18, 3.47), "f": (3.76, 4.24)}
    PHRASES = {"p1": (0.20, 1.86), "p2": (2.44, 4.24)}

    def __init__(self, path):
        y, _ = librosa.load(str(path), sr=SR, mono=True)
        y = y / (np.abs(y).max() + 1e-9) * 0.9
        quiet = self._quietest(y, 0.5)
        y = denoise(y, *quiet)
        y = hp(y, 90, 2)
        # koniec pliku jest ucięty w trakcie dźwięku -> miękkie wyciszenie
        y[-s(0.06):] *= np.linspace(1, 0, s(0.06))
        self.y = y
        self.dur = len(y) / SR
        x64 = np.ascontiguousarray(y.astype(np.float64))
        f0, tt = pw.harvest(x64, SR, f0_floor=55.0, f0_ceil=600.0, frame_period=FP)
        self.f0 = f0
        self.sp = pw.cheaptrick(x64, f0, tt, SR)
        self.ap = pw.d4c(x64, f0, tt, SR)
        self.chops = {k: (self._snap(a), self._snap(b)) for k, (a, b) in self.CHOPS.items()}
        self._cache: dict = {}

    def _quietest(self, y, win):
        """Najcichszy fragment (z sygnałem) do profilu szumu."""
        hop = s(0.05)
        rms = np.array([np.sqrt(np.mean(y[i:i + s(win)] ** 2) + 1e-12)
                        for i in range(0, len(y) - s(win), hop)])
        # pomijamy cyfrową ciszę na początku
        rms[rms < 1e-5] = np.inf
        i = int(np.argmin(rms)) * hop
        return i / SR, i / SR + win

    def _snap(self, t, win=0.03):
        i, w = s(t), s(win)
        a, b = max(0, i - w), min(len(self.y), i + w)
        if b - a < 10:
            return t
        e = np.convolve(self.y[a:b] ** 2, np.ones(s(0.004)), "same")
        return (a + int(np.argmin(e))) / SR

    def raw(self, name):
        t0, t1 = self.chops.get(name) or self.PHRASES[name]
        return fades(self.y[s(t0):s(t1)], 0.003, 0.015)

    def _frames(self, name):
        t0, t1 = self.chops.get(name) or self.PHRASES[name]
        a, b = int(round(t0 * 1000 / FP)), int(round(t1 * 1000 / FP))
        return self.f0[a:b].copy(), self.sp[a:b], self.ap[a:b]

    @staticmethod
    def _synth(f0, sp, ap, formant=1.0):
        if formant != 1.0:
            k = np.arange(sp.shape[1])
            sp = np.stack([np.interp(k / formant, k, row) for row in sp])
        y = pw.synthesize(np.ascontiguousarray(f0), np.ascontiguousarray(sp),
                          np.ascontiguousarray(ap), SR, FP)
        return y

    @staticmethod
    def _norm(y, rms_target=0.12):
        """Wyrównanie głośności (RMS liczone tylko z głośnych fragmentów)."""
        e = np.abs(y)
        loud = y[e > 0.1 * e.max()] if e.max() > 0 else y
        r = np.sqrt(np.mean(loud ** 2) + 1e-12)
        return y * (rms_target / r)

    def voiced_frac(self, name):
        f0, _, _ = self._frames(name)
        return float(np.mean(f0 > 0))

    def native_midi(self, name):
        f0, _, _ = self._frames(name)
        v = f0[f0 > 0]
        return float(np.median(ftom(v))) if len(v) else 50.0

    def tuned(self, name, midi, formant=1.15):
        """Chop z twardym autotune na jedną nutę (śpiewający chop)."""
        key = ("t", name, midi, formant)
        if key not in self._cache:
            f0, sp, ap = self._frames(name)
            vib = 1 + 0.004 * np.sin(2 * np.pi * 5.0 * np.arange(len(f0)) * FP / 1000)
            f0n = np.where(f0 > 0, float(mtof(midi)) * vib, 0.0)
            self._cache[key] = self._norm(fades(self._synth(f0n, sp, ap, formant), 0.003, 0.02))
        return self._cache[key]

    def tuned_phrase(self, name, shift=12, expand=1.8, formant=1.1, stretch=1.0,
                     pcs=D_MINOR_PENTA, lo=43, hi=64):
        """Cała fraza z twardym autotune: kontur mowy rozciągnięty i
        skwantowany do pentatoniki D-moll -> mowa zamienia się w melodię."""
        key = ("p", name, shift, expand, formant, stretch)
        if key in self._cache:
            return self._cache[key]
        f0, sp, ap = self._frames(name)
        voiced = f0 > 0
        m = np.full(len(f0), np.nan)
        m[voiced] = ftom(f0[voiced])
        idx = np.arange(len(m))
        m = np.interp(idx, idx[voiced], m[voiced])
        m = ss.medfilt(m, 11)
        m = 50 + (m - 50) * expand + shift
        m = np.clip(quantize(m, pcs), lo + shift, hi + shift)
        f0n = np.where(voiced, mtof(m), 0.0)
        if stretch != 1.0:
            j = np.minimum((np.arange(int(len(f0n) * stretch)) / stretch).astype(int), len(f0n) - 1)
            f0n, sp, ap = f0n[j], sp[j], ap[j]
        y = fades(self._synth(f0n, sp, ap, formant), 0.005, 0.05)
        y = self._norm(y)
        self._cache[key] = y
        return y

    def sampler(self, name, semis, maxlen=None):
        """Klasyczny sampler: zmiana wysokości = zmiana prędkości."""
        x = self.raw(name)
        rate = 2 ** (semis / 12)
        if rate > 1:
            x = lp(x, 0.45 * SR / rate, 4)
        n = int(len(x) / rate)
        y = np.interp(np.arange(n) * rate, np.arange(len(x)), x)
        if maxlen is not None:
            y = y[: s(maxlen)]
        return self._norm(fades(y, 0.002, 0.012))


# --------------------------------------------------------------------------
# Wzory
# --------------------------------------------------------------------------
# Hook z chopów: (takt w pętli 4-taktowej, krok 1/16, chop, nuta MIDI)
HOOK_VOX = [
    (0, 0, "d", 69), (0, 3, "d", 69), (0, 6, "e", 72), (0, 10, "b", 69), (0, 12, "c", 65),
    (1, 0, "d", 65), (1, 3, "d", 65), (1, 6, "e", 69), (1, 10, "b", 65), (1, 12, "c", 62),
    (2, 0, "d", 72), (2, 3, "d", 72), (2, 6, "e", 76), (2, 10, "b", 72), (2, 12, "c", 69),
    (3, 0, "d", 64), (3, 3, "d", 64), (3, 6, "e", 67), (3, 10, "b", 64),
]
BELL_PATS = [[4, -1, 2, -1, 3, 1, -1, 2, 0, -1, 2, -1, 3, -1, 1, 2],
             [3, -1, 1, -1, 4, 2, -1, 1, 2, -1, 0, -1, 1, -1, 3, 4]]
# Lead: (takt w pętli, krok, długość w krokach, nuta)
LEAD = [(0, 0, 6, 81), (0, 6, 2, 84), (0, 8, 8, 86),
        (1, 0, 10, 86), (1, 10, 2, 84), (1, 12, 4, 81),
        (2, 0, 8, 84), (2, 8, 4, 81), (2, 12, 4, 79),
        (3, 0, 8, 76), (3, 8, 8, 79)]
HOOKS = ("hook", "hook2", "hook3")


def render_hook_vox(V, bus, bar0, n_bars, gain=1.0, octave_double=0.0, stutter_extra=False):
    events = []
    for b in range(bar0, bar0 + n_bars):
        for (bb, st, ch, m) in HOOK_VOX:
            if bb == (b - bar0) % 4:
                events.append((tb(b, st), ch, m))
    events.sort()
    for i, (t, ch, m) in enumerate(events):
        nxt = events[i + 1][0] if i + 1 < len(events) else t + BAR
        y = V.tuned(ch, m)
        y = fades(y[: s(nxt - t)], 0.002, 0.012)
        bus.add(y, t, gain)
        if octave_double:
            y2 = V.tuned(ch, m - 12, formant=1.0)
            bus.add(fades(y2[: s(nxt - t)], 0.002, 0.012), t, gain * octave_double)
    # stuttery (1/32, rosnąca wysokość) na końcu co 4. taktu
    for b in range(bar0, bar0 + n_bars):
        k = (b - bar0) % 4
        if k == 3 or (stutter_extra and k == 1):
            n_hits = 8 if k == 3 else 4
            st0 = 12 if k == 3 else 14
            for j in range(n_hits):
                y = V.sampler("a", 3 + j, maxlen=STEP / 2 * 0.9)
                bus.add(y, tb(b, st0 + j * 0.5), gain * (0.55 + 0.06 * j), pan=(-0.25 if j % 2 else 0.25))


def reverse_swell(V, bus, t_end, ir, length=2 * BEAT, gain=1.0):
    x = stereo(np.concatenate([V.tuned("d", 69), np.zeros(s(3.0))]))
    wet = conv(x, ir)[: s(length + 0.4)]
    rev = wet[::-1][-s(length):]
    rev = fades(rev, 0.05, 0.01)
    bus.add(rev, t_end - length, gain)


# --------------------------------------------------------------------------
# Render
# --------------------------------------------------------------------------
def build(voice_path):
    V = Voice(voice_path)
    info = {k: (round(a, 3), round(b, 3), round(V.native_midi(k), 1), round(V.voiced_frac(k), 2))
            for k, (a, b) in V.chops.items()}
    print("chopy (start, koniec, natywna nuta MIDI, % dźwięczności):", info)

    names = ["kick", "snare", "hats", "perc", "b808", "pad", "bells", "lead", "vox", "voxfx", "fx", "vinyl"]
    B = {n: Bus(n) for n in names}
    kick_times = []

    # ---------------- PAD ----------------
    pad_gain = {"intro": 1.0, "hook": 0.85, "verse": 0.75, "hook2": 0.85, "bridge": 1.0, "hook3": 0.9, "outro": 1.0}
    for bar in range(N_BARS):
        sec = section(bar)
        for m in PAD_CHORDS[bar % 4]:
            B["pad"].add(pad_note(m, BAR), tb(bar), pad_gain[sec])

    # ---------------- DZWONKI ----------------
    for bar in range(N_BARS):
        sec = section(bar)
        chord = BELL_CHORDS[bar % 4]
        pat = BELL_PATS[bar % 2]
        for st, ix in enumerate(pat):
            if ix < 0:
                continue
            if sec == "verse" and (bar % 2 == 1 or st >= 8):
                continue
            if sec == "bridge" and st % 2 == 1:
                continue
            vel = (1.0 if st % 8 == 0 else 0.72) * (1 + rng.uniform(-0.08, 0.08))
            g = {"verse": 0.75, "bridge": 0.6}.get(sec, 1.0)
            pan = 0.35 if st % 2 == 0 else -0.35
            B["bells"].add(bell(chord[ix], vel=vel), tb(bar, st), g, pan)
            if sec == "hook3" and st % 4 == 0:
                B["bells"].add(bell(chord[ix] + 12, vel=vel * 0.5, bright=0.7), tb(bar, st), g * 0.5, -pan)

    # ---------------- LEAD ----------------
    for sec_name, b0, nb in SECTIONS:
        if sec_name not in ("hook2", "hook3"):
            continue
        prev = None
        for b in range(b0, b0 + nb):
            for (bb, st, ln, m) in LEAD:
                if bb == (b - b0) % 4:
                    B["lead"].add(lead_note(m, ln * STEP, prev), tb(b, st), 1.0, 0.1)
                    prev = m

    # ---------------- 808 + KICK ----------------
    KICK = kick()
    ev808 = []
    for bar in range(N_BARS):
        sec = section(bar)
        root = ROOT_808[bar % 4]
        if sec in HOOKS or sec == "outro":
            pat = [(0, 0), (7, 0), (10, 0)] if bar % 2 == 0 else [(0, 0), (3, 0), (8, 12), (10, 0), (14, 0)]
        elif sec == "verse":
            pat = [(0, 0), (6, 0), (10, 0), (13, 0)] if bar % 2 == 0 else [(0, 0), (10, 0), (12, 12)]
        else:
            pat = []
        for st, o in pat:
            if bar == 19 and st >= 14:      # przerwa przed hookiem
                continue
            ev808.append((tb(bar, st), root + o, o, bar))
    ev808.append((tb(44), None, 0, 44))      # wartownik: koniec utworu
    for i, (t, m, o, bar) in enumerate(ev808[:-1]):
        nt, nm, _, nbar = ev808[i + 1]
        dur = min(nt - t, 1.4)
        if section(bar + 1) == "bridge":
            dur = min(dur, tb(bar + 1) - t)
        glide = None
        if o == 12:
            glide = m - 12
        elif bar % 4 == 3 and nbar == bar + 1 and nm is not None and abs(nt - t - dur) < 1e-6:
            glide = nm
        B["b808"].add(b808(m, dur, glide), t)
        if o == 0:
            B["kick"].add(KICK, t)
            kick_times.append(t)

    # ---------------- SNARE ----------------
    SN = snare()
    for bar in range(N_BARS):
        sec = section(bar)
        if sec in HOOKS or sec in ("verse", "outro"):
            B["snare"].add(SN, tb(bar, 8))
            if sec in HOOKS and bar % 8 == 7:
                B["snare"].add(SN, tb(bar, 14), 0.45)
                B["snare"].add(SN, tb(bar, 15), 0.7)
    # werbel-roll w ostatnim takcie bridge'u
    hits = [h * 2 for h in range(4)] + list(range(8, 12)) + [12 + 0.5 * k for k in range(8)]
    for j, st in enumerate(hits):
        B["snare"].add(SN, tb(31, st), 0.25 + 0.75 * j / len(hits))

    # ---------------- HI-HATY ----------------
    for bar in range(N_BARS):
        sec = section(bar)
        ev = []   # (krok, pitch, vel, open)
        if sec in HOOKS or sec == "outro":
            ev = [(st, 1.0, 1.0 if st % 4 == 0 else 0.75, False) for st in range(0, 16, 2)]
            if bar % 2 == 0:
                ev = [e for e in ev if e[0] != 14] + [(14, 1.0, 0.8, True)]
            if bar % 4 == 1:
                ev = [e for e in ev if e[0] < 12] + [(12 + k * 4 / 6, 1.0, 0.6 + 0.06 * k, False) for k in range(6)]
            if bar % 4 == 3:
                ev = [e for e in ev if e[0] < 8] + [(st, 1.0, 0.7, False) for st in range(8, 12)]
                ev += [(12 + 0.5 * k, 1.0 + 0.08 * k, 0.55 + 0.06 * k, False) for k in range(8)]
        elif sec == "verse":
            acc = [1.0, 0.5, 0.75, 0.5]
            ev = [(st, 1.0, acc[st % 4], False) for st in range(16)]
            if bar % 2 == 1:
                ev = [e for e in ev if e[0] < 14] + [(14 + 0.5 * k, 1.0 + 0.05 * k, 0.6, False) for k in range(4)]
            if bar % 4 == 3:
                ev = [e for e in ev if e[0] < 12] + [(12 + k * 4 / 6, 1.3 - 0.06 * k, 0.65, False) for k in range(6)]
            if bar == 19:
                ev = [e for e in ev if e[0] < 14]
        elif sec == "intro" and bar >= 2:
            ev = [(st, 1.0, 0.45, False) for st in range(0, 16, 2) if not (bar == 3 and st >= 12)]
        elif sec == "bridge" and bar >= 30:
            ev = [(st, 1.0, 0.5, False) for st in range(0, 16, 2)]
        for st, p, v, op in ev:
            B["hats"].add(hat(p, op), tb(bar, st), v, pan=float(rng.uniform(-0.25, 0.25)))

    # ---------------- PERKUSJONALIA ----------------
    for bar in range(N_BARS):
        sec = section(bar)
        if sec == "verse" and bar != 19:
            for st in (5, 13):
                B["perc"].add(rim(), tb(bar, st), 0.8, -0.3)
        if sec in ("hook2", "hook3") and bar % 2 == 1:
            B["perc"].add(rim(), tb(bar, 6), 0.7, 0.3)

    # ---------------- FX ----------------
    IR_BIG = make_ir(4.5, 0.04, 3500, seed=12)
    IR_VOX = make_ir(2.6, 0.03, 4500, seed=11)
    IR_PAD = make_ir(3.0, 0.02, 4000, seed=14)
    IR_ROOM = make_ir(0.9, 0.008, 6000, seed=13)
    for b in (4, 20, 32):
        B["fx"].add(impact(), tb(b), 1.0)
    B["fx"].add(riser(2 * BAR), tb(2), 0.8)
    B["fx"].add(riser(2 * BAR), tb(30), 0.9)
    rc = impact()[::-1][-s(2 * BEAT):]
    B["fx"].add(fades(rc, 0.05, 0.005), tb(19, 8), 0.7)
    B["vinyl"].add(vinyl(s(N_BARS * BAR)), 0.0)

    # ---------------- WOKAL ----------------
    # intro: cała fraza zamieniona w melodię
    B["voxfx"].add(V.tuned_phrase("p1"), tb(0), 1.0)
    B["voxfx"].add(V.tuned_phrase("p2"), tb(2), 1.0)
    for t_end in (tb(4), tb(20), tb(32)):
        reverse_swell(V, B["voxfx"], t_end, IR_BIG, gain=1.2)
    # hooki z chopów
    render_hook_vox(V, B["vox"], 4, 8)
    render_hook_vox(V, B["vox"], 20, 8, stutter_extra=True)
    render_hook_vox(V, B["vox"], 32, 8, octave_double=0.45, stutter_extra=True)
    # zwrotka: tag + "demon" chopy w dół
    B["voxfx"].add(V.tuned_phrase("p2", shift=0, formant=1.0), tb(12), 0.7)
    for b in (14, 16, 18):
        B["vox"].add(V.sampler("f", -7), tb(b), 0.9)
        B["vox"].add(V.sampler("d", 5, maxlen=STEP * 0.9), tb(b + 1, 14), 0.5, 0.3)
        B["vox"].add(V.sampler("d", 7, maxlen=STEP * 0.9), tb(b + 1, 15), 0.55, -0.3)
    # bridge: zwolnione frazy (slowed) w dużym pogłosie
    B["voxfx"].add(V.tuned_phrase("p1", stretch=1.6), tb(28), 1.0)
    B["voxfx"].add(V.tuned_phrase("p2", stretch=1.6), tb(30), 1.0)
    # outro
    B["voxfx"].add(V.tuned_phrase("p1"), tb(40), 0.9)
    B["voxfx"].add(V.tuned_phrase("p2", shift=0, formant=1.0, stretch=1.3), tb(42), 0.8)

    # ---------------- Przetwarzanie szyn ----------------
    # sidechain od stopy
    duck = np.ones(TOTAL)
    for t in kick_times:
        i = s(t)
        n = min(s(0.6), TOTAL - i)
        tt = np.arange(n) / SR
        seg = 1 - 0.35 * np.exp(-tt / 0.13) * np.minimum(1, tt / 0.003 + 0.2)
        duck[i:i + n] = np.minimum(duck[i:i + n], seg)
    duck_light = 1 - (1 - duck) * 0.5

    # przerwy przed dropami (wyciszenie melodii)
    gap = np.ones(TOTAL)
    for t0, t1 in ((tb(3, 12), tb(4)), (tb(19, 14), tb(20))):
        a, b = s(t0), s(t1)
        gap[a:b] = 0
        gap[a - s(0.02):a] = np.linspace(1, 0, s(0.02))
        gap[b:b + s(0.01)] = np.linspace(0, 1, s(0.01))

    x = B["pad"].x
    x = hp(x, 180)
    x = x + conv(x, IR_PAD) * 0.35
    x = wobble(x)
    B["pad"].x = x * (duck * gap)[:, None]

    x = B["bells"].x
    x = x * 0.75 + crush(x, 10, 3) * 0.25
    x = x + delay(x, 3 * STEP, fb=0.35) * 0.25
    x = x + conv(x, IR_BIG) * 0.45
    x = wobble(x, 0.8, 0.5, 0.1, 5.7)
    B["bells"].x = x * (duck * gap)[:, None]

    x = B["lead"].x
    x = x + delay(x, 2 * STEP, fb=0.4) * 0.3
    B["lead"].x = (x + conv(x, IR_BIG) * 0.4) * duck_light[:, None]

    x = compress(hp(B["vox"].x, 160), -20, 3.0)
    x = np.tanh(1.3 * x) / 1.3
    x = x + hp(x, 3500) * 0.25
    x = x + delay(x, 3 * STEP, fb=0.35) * 0.22
    x = x + conv(x, IR_VOX) * 0.35
    B["vox"].x = x * duck_light[:, None]

    x = compress(hp(B["voxfx"].x, 160), -22, 2.5)
    x = x * 0.8 + crush(x, 11, 2) * 0.2
    x = x + delay(x, 3 * STEP, fb=0.45) * 0.3
    x = x + conv(x, IR_BIG) * 0.7
    B["voxfx"].x = x   # bez "gap": reverse swelle grają właśnie w przerwie

    B["snare"].x = B["snare"].x + conv(B["snare"].x, IR_ROOM) * 0.25
    B["fx"].x = B["fx"].x + conv(B["fx"].x, IR_BIG) * 0.3

    # filtr w intro (otwiera się) i outro (zamyka się)
    for n in ("pad", "bells"):
        a, b = s(tb(0)), s(tb(4))
        B[n].x[a:b] = sweep(B[n].x[a:b], "lowpass", 350, 16000)
        a, b = s(tb(40)), TOTAL
        B[n].x[a:b] = sweep(B[n].x[a:b], "lowpass", 16000, 600)

    # ---------------- Głośności (LUFS na szynę) ----------------
    TARGET = {"b808": -14.0, "kick": -18.0, "snare": -17.5, "hats": -21.5, "perc": -28.0,
              "pad": -21.0, "bells": -19.0, "lead": -23.0, "vox": -15.5, "voxfx": -18.5,
              "fx": -24.0, "vinyl": -40.0}
    meter = pyln.Meter(SR)
    for n, b in B.items():
        L = meter.integrated_loudness(b.x)
        b.x *= 10 ** ((TARGET[n] - L) / 20)
        print(f"  {n:6s}: {L:7.2f} LUFS -> {TARGET[n]:6.1f}")

    STEMS = {"drums": ["kick", "snare", "hats", "perc"], "808": ["b808"],
             "melody": ["pad", "bells", "lead"], "vocals": ["vox", "voxfx"], "fx": ["fx", "vinyl"]}
    stems = {k: sum(B[n].x for n in v) for k, v in STEMS.items()}
    end = tb(43, 8)
    stems = {k: tape_stop(v, end, 2 * BEAT) for k, v in stems.items()}
    L_END = s(N_BARS * BAR + 0.3)
    stems = {k: v[:L_END] for k, v in stems.items()}
    return V, stems


def master(stems, include=None, target_lufs=-9.0):
    x = sum(v for k, v in stems.items() if include is None or k in include)
    x = hp(x, 22)
    meter = pyln.Meter(SR)
    g = 10 ** ((target_lufs - 2 - meter.integrated_loudness(x)) / 20)
    y = x
    for _ in range(4):
        y = x * g
        y = np.tanh(y * 1.1) / 1.1        # glue / lekki przester
        y = limiter(y, -1.0)
        L = meter.integrated_loudness(y)
        g *= 10 ** ((target_lufs - L) / 20)
    y = fades(y, 0.0, 0.25)
    return y, meter.integrated_loudness(y)


def write_mp3(wav_path, mp3_path):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                    "-codec:a", "libmp3lame", "-b:a", "320k", str(mp3_path)], check=True)


def main():
    voice = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "input" / "voice.mp3"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "stems").mkdir(exist_ok=True)
    (OUT / "chops").mkdir(exist_ok=True)

    V, stems = build(voice)

    full, L = master(stems)
    name = f"nettspend_type_beat_{BPM}bpm_Dmin"
    sf.write(OUT / f"{name}.wav", full, SR, subtype="PCM_24")
    write_mp3(OUT / f"{name}.wav", OUT / f"{name}.mp3")
    print(f"master: {L:.2f} LUFS, peak {20*np.log10(np.abs(full).max()):.2f} dBFS")

    inst, L2 = master(stems, include={"drums", "808", "melody", "fx"})
    sf.write(OUT / f"{name}_bez_wokalu.wav", inst, SR, subtype="PCM_24")
    write_mp3(OUT / f"{name}_bez_wokalu.wav", OUT / f"{name}_bez_wokalu.mp3")
    (OUT / f"{name}_bez_wokalu.wav").unlink()

    # stemy (wspólne skalowanie, bez limitera)
    peak = np.abs(sum(stems.values())).max()
    k = 10 ** (-1 / 20) / peak
    for n, v in stems.items():
        sf.write(OUT / "stems" / f"{n}.flac", v * k, SR, subtype="PCM_24")

    # ---- SAMPLE: pętla 4 takty z samych chopów (bezszwowa: ogony z poprzedniego obiegu)
    loop_bus = Bus("loop")
    render_hook_vox(V, loop_bus, 0, 8)
    x = compress(hp(loop_bus.x, 160), -20, 3.0)
    x = np.tanh(1.3 * x) / 1.3
    x = x + delay(x, 3 * STEP, fb=0.35) * 0.22
    x = x + conv(x, make_ir(2.6, 0.03, 4500, seed=11)) * 0.35
    loop = x[s(tb(4)):s(tb(8))]
    loop = loop / np.abs(loop).max() * 10 ** (-1 / 20)
    sf.write(OUT / f"vocal_sample_loop_{BPM}bpm_Dmin.wav", loop, SR, subtype="PCM_24")

    # ---- SAMPLE: fraza zamieniona w melodię (autotune), z pogłosem
    ph = np.concatenate([V.tuned_phrase("p1"), np.zeros(s(0.25)), V.tuned_phrase("p2"), np.zeros(s(3.0))])
    ph = stereo(hp(ph, 140))
    ph = ph + conv(ph, make_ir(3.5, 0.03, 4000, seed=5)) * 0.5 + delay(ph, 3 * STEP, fb=0.4) * 0.25
    ph = ph / np.abs(ph).max() * 10 ** (-1 / 20)
    sf.write(OUT / f"vocal_sample_autotune_Dmin.wav", ph, SR, subtype="PCM_24")

    # ---- one-shoty
    for c in V.chops:
        raw = V.raw(c)
        sf.write(OUT / "chops" / f"chop_{c}_raw.wav", raw / np.abs(raw).max() * 0.89, SR, subtype="PCM_24")
        tun = V.tuned(c, 62)
        sf.write(OUT / "chops" / f"chop_{c}_tuned_D4.wav", tun / np.abs(tun).max() * 0.89, SR, subtype="PCM_24")
    print("gotowe ->", OUT)


if __name__ == "__main__":
    main()

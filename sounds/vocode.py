import numpy as np, soundfile as sf, sys
from scipy.signal import resample_poly, stft, istft, butter, sosfilt

SR = 44100
D = sys.argv[1]
OUT = sys.argv[2]

def load(name):
    x, sr = sf.read(f"{D}/{name}.wav")
    x = resample_poly(x, SR, sr)
    env = np.abs(x)
    thr = env.max() * 0.02
    idx = np.where(env > thr)[0]
    return x[max(idx[0] - 200, 0): idx[-1] + 200]

def place(buf, x, t):
    i = int(t * SR)
    buf[i:i + len(x)] += x

# --- modulator: "miss ... the ... raaage" with our own timing
miss, the, rage = load("miss"), load("the"), load("rage")
# stretch "rage" a bit so the vowel sings
rage = resample_poly(rage, 5, 4)  # slower + lower (pitch irrelevant after vocoding)
T_MISS, T_THE, T_RAGE = 0.10, 0.10 + len(miss) / SR + 0.02, None
T_RAGE = T_THE + len(the) / SR + 0.03
total = T_RAGE + len(rage) / SR + 2.5
mod = np.zeros(int(total * SR))
place(mod, miss / np.abs(miss).max(), T_MISS)
place(mod, the / np.abs(the).max() * 0.8, T_THE)
place(mod, rage / np.abs(rage).max(), T_RAGE)
# pre-emphasis so consonants come through
mod = np.append(mod[0], mod[1:] - 0.9 * mod[:-1])

# --- carrier: detuned supersaw chord (Ab minor-ish, dark & airy)
def note(m):
    return 440 * 2 ** ((m - 69) / 12)

def supersaw(freqs_fn, n, voices=7, detune=0.18):
    t = np.arange(n) / SR
    out = np.zeros(n)
    rng = np.random.default_rng(1)
    for f_fn in freqs_fn:
        f = f_fn(t)
        for v in range(voices):
            d = 2 ** ((detune * (v - voices // 2) / (voices // 2)) / 12)
            ph = np.cumsum(f * d / SR) + rng.random()
            out += 2 * (ph % 1) - 1
    return out

n = len(mod)
t = np.arange(n) / SR
def seg(a, b):  # pitch helper: midi a during "miss the", glide to b on "rage"
    sw = np.clip((t - T_RAGE + 0.03) / 0.06, 0, 1)
    return lambda tt: note(a + (b - a) * sw)

# chord tones: root, m3, 5th, octave, 10th — first chord, then "rage" chord
chord_a = [56, 59, 63, 68, 71]   # Ab minor
chord_b = [52, 59, 64, 68, 71]   # E maj7 colour on "rage"
carrier = supersaw([seg(a, b) for a, b in zip(chord_a, chord_b)], n)
carrier += supersaw([seg(44, 40)], n, voices=3, detune=0.05) * 0.8  # sub-ish bass voice
carrier /= np.abs(carrier).max()
noise = np.random.default_rng(2).standard_normal(n) * 0.3

# --- channel vocoder (STFT, log-spaced bands)
NFFT, HOP = 2048, 256
f, _, M = stft(mod, SR, nperseg=NFFT, noverlap=NFFT - HOP)
_, _, C = stft(carrier, SR, nperseg=NFFT, noverlap=NFFT - HOP)
_, _, N = stft(noise, SR, nperseg=NFFT, noverlap=NFFT - HOP)

edges = np.geomspace(90, 14000, 33)
def band_env(S):
    mag = np.abs(S)
    E = np.zeros_like(mag)
    for lo, hi in zip(edges[:-1], edges[1:]):
        b = (f >= lo) & (f < hi)
        if b.any():
            E[b] = np.sqrt((mag[b] ** 2).mean(axis=0, keepdims=True))
    return E

Em, Ec, En = band_env(M), band_env(C), band_env(N)
# smooth modulator envelope in time a little (attack fast, release slower)
for i in range(1, Em.shape[1]):
    Em[:, i] = np.maximum(Em[:, i], Em[:, i - 1] * 0.82)

# voiced/unvoiced: high-band vs low-band energy -> blend noise for "ss"
hi = (f > 4000)
lo = (f < 1500)
ratio = (np.abs(M[hi]) ** 2).sum(0) / ((np.abs(M[lo]) ** 2).sum(0) + 1e-9)
unv = np.clip((ratio - 0.5) / 2.0, 0, 1)

Y = C / (Ec + 1e-6) * Em * (1 - 0.7 * unv) + N / (En + 1e-6) * Em * (0.25 + 0.9 * unv)
_, y = istft(Y, SR, nperseg=NFFT, noverlap=NFFT - HOP)
y = y[:n]
y = sosfilt(butter(2, 70, "hp", fs=SR, output="sos"), y)
y /= np.abs(y).max()

# --- FX: stereo chorus, ping-pong delay, big reverb
def delay(x, ms):
    k = int(ms * SR / 1000)
    return np.concatenate([np.zeros(k), x[:len(x) - k]])

def mod_delay(x, base_ms, depth_ms, rate):
    idx = np.arange(len(x)) - (base_ms + depth_ms * np.sin(2 * np.pi * rate * np.arange(len(x)) / SR)) * SR / 1000
    return np.interp(idx, np.arange(len(x)), x, left=0)

L = y + 0.5 * mod_delay(y, 12, 3, 0.6)
R = y + 0.5 * mod_delay(y, 17, 3, 0.45)

# ping-pong echo (3/16 at ~150bpm)
d = 300
for k, g in enumerate([0.35, 0.25, 0.17, 0.11]):
    tgt = L if k % 2 else R
    tgt += g * delay(y, d * (k + 1))

def reverb_ir(seconds, seed):
    m = int(seconds * SR)
    rng = np.random.default_rng(seed)
    ir = rng.standard_normal(m) * np.exp(-np.arange(m) / SR * 6.9 / seconds)
    ir = sosfilt(butter(1, 6000, "lp", fs=SR, output="sos"), ir)
    return ir / np.sqrt((ir ** 2).sum())

from scipy.signal import fftconvolve
wet = 0.32
L = L + wet * fftconvolve(L, reverb_ir(2.8, 3))[:n]
R = R + wet * fftconvolve(R, reverb_ir(2.8, 4))[:n]

st = np.stack([L, R], 1)
st = np.tanh(st / np.abs(st).max() * 1.4) / np.tanh(1.4)  # soft saturation
st *= 0.89
# fade tail
fade = int(0.5 * SR)
st[-fade:] *= np.linspace(1, 0, fade)[:, None]
sf.write(OUT, st, SR, subtype="PCM_24")

# dry version too
dry = y / np.abs(y).max() * 0.89
sf.write(OUT.replace(".wav", "_dry.wav"), dry, SR, subtype="PCM_24")
print("ok", st.shape[0] / SR, "s")

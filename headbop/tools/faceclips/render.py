"""render.py v start out.mp4 [preview.jpg]  -> 1080x1080 face-tracked clip, 4 beats @123bpm, no audio"""
import sys, json, subprocess, numpy as np, cv2
from scipy.ndimage import gaussian_filter1d
D = '/tmp/claude-0/s/242466094322/scratchpad/clips/'
L = 4 * 60 / 122.99; FPS = 30
text_top = {4: 300 / 1280, 6: 620 / 1920}
v, s, out = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
zoom = float(sys.argv[4]) if len(sys.argv) > 4 else 2.8
r = np.load(D + f'scan/v{v}.npy'); meta = json.load(open(D + f'scan/v{v}.npy.json')); W, H = meta['W'], meta['H']
m = (r[:, 0] >= s - 0.5) & (r[:, 0] < s + L + 0.5) & (r[:, 5] > 0.6); w = r[m]
tt = w[:, 0]; cx = w[:, 1] + w[:, 3] / 2; cy = w[:, 2] + w[:, 4] / 2; fw = np.median(w[:, 3])
side = W if fw / W >= 0.3 else float(np.clip(fw * zoom, 0.45 * W, W))
side = int(side)
sm = 1.2 if side < W else 3.0  # follow moving selfies, nearly static for talking heads
cxs = gaussian_filter1d(cx, sm * 6 / 2); cys = gaussian_filter1d(cy, sm * 6 / 2)
cap = cv2.VideoCapture(D + f'v{v}.mp4')
ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "1080x1080", "-r", str(FPS), "-i", "-",
                       "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], stdin=subprocess.PIPE)
n = int(round(L * FPS)); prev = []
for i in range(n):
    t = s + i / FPS
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000) if i == 0 else None
    while True:
        ok, f = cap.read(); ft = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        if not ok or ft >= t - 1e-3: break
    if not ok: f = prev
    x = np.interp(t, tt, cxs); y = np.interp(t, tt, cys)
    x0 = int(np.clip(x - side / 2, 0, W - side)); y0 = int(np.clip(y - 0.48 * side, text_top.get(v, 0) * H, H - side))
    fr = cv2.resize(f[y0:y0 + side, x0:x0 + side], (1080, 1080), interpolation=cv2.INTER_LANCZOS4 if side < 1080 else cv2.INTER_AREA)
    if side < 1080: fr = cv2.addWeighted(fr, 1.35, cv2.GaussianBlur(fr, (0, 0), 1.2), -0.35, 0)  # light sharpen after upscale
    ff.stdin.write(fr.tobytes()); prev = f
ff.stdin.close(); ff.wait()
print(out, 'side', side, 'frames', n)

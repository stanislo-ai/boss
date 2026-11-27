"""Neon outline look (blue glowing edges on black), vertical 576x1024 canvas."""
import cv2
import numpy as np

W, H = 576, 1024


def neon(frame_bgr, low=35, high=100, core=(1.0, 0.72, 0.32), glow=(1.0, 0.30, 0.04),
         fill=(0.75, 0.20, 0.04), band_h=None):
    """frame -> 576x1024 BGR uint8. colours are (B, G, R) weights."""
    frame_bgr = frame_bgr[6:-6, 6:-6]  # drop border lines of the source
    h, w = frame_bgr.shape[:2]
    bh = band_h or int(round(W * h / w / 2) * 2)
    img = cv2.resize(frame_bgr, (W, bh), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    smooth = cv2.bilateralFilter(gray, 7, 40, 7)
    e = cv2.Canny(smooth, low, high).astype(np.float32) / 255
    e = cv2.dilate(e, np.ones((2, 2), np.uint8))
    c = cv2.GaussianBlur(e, (0, 0), 0.8) * 1.6                       # crisp core
    g = cv2.GaussianBlur(e, (0, 0), 3.5) * 2.2 + cv2.GaussianBlur(e, (0, 0), 9) * 1.6
    f = (gray.astype(np.float32) / 255) ** 1.5 * 0.42                 # dim interior
    out = np.zeros((bh, W, 3), np.float32)
    for k in range(3):
        out[..., k] = fill[k] * f + glow[k] * g + core[k] * c
    out = np.clip(out * 255, 0, 255).astype(np.uint8)
    canvas = np.zeros((H, W, 3), np.uint8)
    y0 = (H - bh) // 2
    canvas[y0:y0 + bh] = out
    return canvas


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        cv2.imwrite(p.replace(".png", "_neon.png"), neon(cv2.imread(p)))

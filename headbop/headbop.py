"""Headbop animation from a single image.

Usage: python3 headbop.py projects/<name>/config.json

Rig (same idea as the Alight Motion recipe):
  - head+hair rotate 0 -> rot_deg around a neck pivot, cyclic sine, one cycle per beat
  - whole character squash/stretch (X up, Y down) 100% -> 100+squash%, same cycle
  - subtle wave warp on the hair
  - a "front" band (collar etc.) is redrawn over the head so the neck seam stays hidden
"""
import json, os, subprocess, sys, math
import cv2, numpy as np, onnxruntime as ort, librosa
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- models
def segment(img):
    s = ort.InferenceSession(f"{HERE}/models/isnet.onnx", providers=["CPUExecutionProvider"])
    h, w = img.shape[:2]; S = 1024; r = S / max(h, w); nh, nw = int(h * r), int(w * r)
    x = np.zeros((S, S, 3), np.float32); ph, pw = (S - nh) // 2, (S - nw) // 2
    x[ph:ph + nh, pw:pw + nw] = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2RGB), (nw, nh)) / 255.
    o = s.run(None, {s.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0, 0]
    return np.clip(cv2.resize(o[ph:ph + nh, pw:pw + nw], (w, h)), 0, 1)


def lama(img, mask):
    """Inpaint mask>0 regions. Runs at 512 on the bbox of the mask, pastes back only inside mask."""
    s = ort.InferenceSession(f"{HERE}/models/lama.onnx", providers=["CPUExecutionProvider"])
    H, W = img.shape[:2]
    ys, xs = np.where(mask > 0)
    pad = 64
    x0, x1 = max(xs.min() - pad, 0), min(xs.max() + pad, W)
    y0, y1 = max(ys.min() - pad, 0), min(ys.max() + pad, H)
    side = max(x1 - x0, y1 - y0)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    x0, y0 = max(min(cx - side // 2, W - side), 0), max(min(cy - side // 2, H - side), 0)
    x1, y1 = min(x0 + side, W), min(y0 + side, H)
    crop, mcrop = img[y0:y1, x0:x1], mask[y0:y1, x0:x1]
    ci = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB), (512, 512), interpolation=cv2.INTER_AREA) / 255.
    cm = (cv2.resize(mcrop, (512, 512)) > 0).astype(np.float32)
    o = s.run(None, {"image": ci.transpose(2, 0, 1)[None].astype(np.float32), "mask": cm[None, None]})[0][0]
    o = o.transpose(1, 2, 0)
    if o.max() <= 1.5: o = o * 255
    o = cv2.cvtColor(np.clip(o, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    o = cv2.resize(o, (x1 - x0, y1 - y0), interpolation=cv2.INTER_CUBIC)
    out = img.copy()
    m = cv2.GaussianBlur((mcrop > 0).astype(np.float32), (0, 0), 2)[..., None]
    out[y0:y1, x0:x1] = (o * m + crop * (1 - m)).astype(np.uint8)
    return out


# ---------------------------------------------------------------- helpers
def poly_mask(shape, pts, blur=1.2):
    m = np.zeros(shape[:2], np.uint8)
    cv2.fillPoly(m, [np.array(pts, np.int32)], 255)
    m = m.astype(np.float32) / 255
    return cv2.GaussianBlur(m, (0, 0), blur) if blur else m


def warp_rgba(rgb, a, M, size):
    """Premultiplied affine warp. rgb float32 HxWx3, a HxW."""
    pre = np.dstack([rgb * a[..., None], a])
    w = cv2.warpAffine(pre, M, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return w[..., :3], w[..., 3]


def over(dst, rgb_pre, a):
    return rgb_pre + dst * (1 - a[..., None])


def aff(M):  # 2x3 -> 3x3
    return np.vstack([M, [0, 0, 1]])


def beat_grid(audio, cfg):
    y, sr = librosa.load(audio, sr=22050)
    tempo, beats = librosa.beat.beat_track(y=y, sr=sr, units="time")
    beats = np.asarray(beats)
    if cfg.get("bpm"):
        period = 60.0 / cfg["bpm"]
    else:
        k = np.arange(len(beats)); period = np.polyfit(k, beats, 1)[0]
    if cfg.get("half_time"): period *= 2
    # offset: least squares on detected beats given period
    offset = np.median((beats - beats[0]) % period - (period / 2)) + period / 2 + beats[0]
    offset = offset % period
    return period, offset, len(y) / sr


# ---------------------------------------------------------------- text card
def text_layer(W, H, lines, t, font_path):
    """lines: list of dict(text, color, size, y, t). Pop-in with overshoot."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for ln in lines:
        dt = t - ln["t"]
        if dt < 0: continue
        k = min(dt / 0.22, 1.0)
        sc = 1 + 0.35 * math.sin(k * math.pi) * (1 - k) + (0 if k >= 1 else 0)  # overshoot pop
        sc = (0.4 + 0.6 * (1 - (1 - k) ** 3)) * sc
        alpha = int(255 * min(dt / 0.1, 1))
        f = ImageFont.truetype(font_path, max(int(ln["size"] * sc), 4))
        tmp = Image.new("RGBA", (W, ln["size"] * 3), (0, 0, 0, 0))
        d = ImageDraw.Draw(tmp)
        bb = d.textbbox((0, 0), ln["text"], font=f, stroke_width=int(f.size * 0.09))
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        x = (W - tw) // 2 - bb[0]; yy = (tmp.height - th) // 2 - bb[1]
        # drop shadow + outline
        d.text((x + 4, yy + 6), ln["text"], font=f, fill=(0, 0, 0, 180), stroke_width=int(f.size * 0.09), stroke_fill=(0, 0, 0, 180))
        d.text((x, yy), ln["text"], font=f, fill=tuple(ln["color"]) + (255,),
               stroke_width=int(f.size * 0.09), stroke_fill=tuple(ln.get("stroke", [20, 20, 20])) + (255,))
        if alpha < 255:
            tmp.putalpha(tmp.getchannel("A").point(lambda v: v * alpha // 255))
        img.alpha_composite(tmp, (0, int(ln["y"] - tmp.height / 2)))
    a = np.asarray(img).astype(np.float32) / 255
    return a[..., 2::-1].copy() * 255 * a[..., 3:4], a[..., 3]  # premultiplied BGR, alpha


# ---------------------------------------------------------------- main
def main(cfg_path):
    cfg = json.load(open(cfg_path))
    pdir = os.path.dirname(os.path.abspath(cfg_path))
    work = os.path.join(pdir, "work"); os.makedirs(work, exist_ok=True)
    W = H = cfg.get("size", 1080); FPS = cfg.get("fps", 60)

    img = cv2.imread(cfg["image"])
    pad_top = cfg.get("pad_top", 0)
    # ---- character mask
    mpath = f"{work}/char_mask.png"
    if not os.path.exists(mpath):
        cv2.imwrite(mpath, (segment(img) * 255).astype(np.uint8))
    char = cv2.imread(mpath, 0).astype(np.float32) / 255
    char = np.clip((char - 0.08) / 0.84, 0, 1)  # firm up semi-transparent bits
    for poly in cfg.get("char_add", []):  # manual fixes
        char = np.maximum(char, poly_mask(img.shape, poly))

    # ---- head / front masks (original coords)
    head_vis = poly_mask(img.shape, cfg["head_poly"]) * char
    head_ext = poly_mask(img.shape, cfg["head_poly_ext"]) * char
    front = np.clip(head_ext - poly_mask(img.shape, cfg["head_poly"], blur=0.8), 0, 1) * char
    if cfg.get("front_color"):  # e.g. fur collar colour: everything of that colour inside ext stays in front
        col = np.array(cfg["front_color"][::-1], np.float32)  # RGB -> BGR
        dist = np.linalg.norm(img.astype(np.float32) - col, axis=2)
        fm = (dist < cfg.get("front_color_tol", 40)).astype(np.uint8)
        fm = cv2.morphologyEx(fm, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        fm = cv2.dilate(fm, np.ones((5, 5), np.uint8)).astype(np.float32)
        region = np.zeros(img.shape[:2], np.float32)
        for poly in cfg.get("front_color_polys", [cfg["head_poly_ext"]]):
            region = np.maximum(region, poly_mask(img.shape, poly, blur=0))
        fm = cv2.GaussianBlur(fm, (0, 0), 0.8) * region
        front = np.clip(np.maximum(front, fm * char), 0, 1)
        # head layer must not carry its own copy of the collar: fill it with surrounding skin/hair
        hole = (cv2.dilate((fm > 0.2).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0).astype(np.uint8)
        if cfg.get("head_fill_color"):  # flat skin tone behind the collar (what a tilt reveals is neck)
            head_img = img.copy(); head_img[hole > 0] = cfg["head_fill_color"][::-1]
        else:
            hp = f"{work}/head_fill.png"
            if not os.path.exists(hp):
                cv2.imwrite(hp, lama(img, hole))
            head_img = cv2.imread(hp)
    else:
        head_img = img
    body = char * (1 - poly_mask(img.shape, cfg["head_poly"]))

    # ---- background plate (character removed, top padded)
    bpath = f"{work}/bg_plate.png"
    big = cv2.copyMakeBorder(img, pad_top, 0, 0, 0, cv2.BORDER_REPLICATE)
    if not os.path.exists(bpath):
        hole = cv2.dilate((char > 0.05).astype(np.uint8), np.ones((25, 25), np.uint8))
        hole = cv2.copyMakeBorder(hole, pad_top, 0, 0, 0, cv2.BORDER_CONSTANT, value=0)
        if pad_top: hole[:pad_top + 4] = 1
        cv2.imwrite(bpath, lama(big, hole))
    bg = cv2.imread(bpath)

    def to_canvas(a):
        a = cv2.copyMakeBorder(a, pad_top, 0, 0, 0, cv2.BORDER_CONSTANT, value=0) if a.ndim == 2 else a
        x0, y0, s = cfg["crop"]  # in padded coords
        a = a[y0:y0 + s, x0:x0 + s]
        return cv2.resize(a, (W, H), interpolation=cv2.INTER_LANCZOS4 if a.ndim == 3 else cv2.INTER_LINEAR)

    x0, y0, s = cfg["crop"]; k = W / s
    def pt(p):  # original coords -> canvas
        return ((p[0] - x0) * k, (p[1] + pad_top - y0) * k)

    src = to_canvas(cv2.copyMakeBorder(img, pad_top, 0, 0, 0, cv2.BORDER_REPLICATE)).astype(np.float32)
    hsrc = to_canvas(cv2.copyMakeBorder(head_img, pad_top, 0, 0, 0, cv2.BORDER_REPLICATE)).astype(np.float32)
    bgc = to_canvas(bg).astype(np.float32)
    A_body, A_head, A_front = [np.clip(to_canvas(m), 0, 1) for m in (body, head_ext, front)]
    pivot = pt(cfg["pivot"]); anchor = pt(cfg["anchor"])

    # ---- timing
    audio = cfg["audio"]
    period, offset, dur = beat_grid(audio, cfg)
    dur = cfg.get("duration", dur)
    intro = cfg.get("intro_end", 0.0)
    print(f"period {period:.3f}s ({60/period:.1f} bpm) offset {offset:.3f} dur {dur:.2f}")

    rot = cfg.get("rot_deg", 6.0); sq = cfg.get("squash", 0.03)
    wave_amp = cfg.get("wave_px", 1.6) * k
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float32)
    head_h = max(pivot[1], 1)
    wave_w = np.clip((pivot[1] - ys) / head_h, 0, 1) ** 1.5

    font = os.path.join(HERE, "fonts", cfg.get("font", "LilitaOne-Regular.ttf"))
    green = cfg.get("green_screen", False)

    def scene(t, bg_img):
        p = ((t - offset) / period) % 1.0
        c = 0.5 + 0.5 * math.cos(2 * math.pi * p)  # 1 on the beat
        ang = rot * c * cfg.get("rot_sign", 1)
        sx, sy = 1 + sq * c, 1 - sq * c
        S = np.array([[sx, 0, anchor[0] * (1 - sx)], [0, sy, anchor[1] * (1 - sy)]], np.float32)
        R = cv2.getRotationMatrix2D(pivot, ang, 1.0)
        SR = (aff(S) @ aff(R))[:2]
        # hair wave
        ph = 2 * math.pi * (t / (period * 2))
        dx = wave_amp * wave_w * np.sin(ys / (16.1 * k) * 2 * math.pi * 0.25 + ph)
        mx = (xs + dx).astype(np.float32)
        head_src = cv2.remap(hsrc, mx, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        head_a = cv2.remap(A_head, mx, ys, cv2.INTER_LINEAR)
        out = bg_img.copy()
        for rgb, a, M in ((src, A_body, S), (head_src, head_a, SR), (src, A_front, S)):
            r, al = warp_rgba(rgb, a, M, (W, H)); out = over(out, r, al)
        return out, c

    if os.environ.get("DEBUG_C"):
        # dump stills at given beat-cycle values (1 = on beat / max tilt)
        for cv in map(float, os.environ["DEBUG_C"].split(",")):
            pp = math.acos(2 * cv - 1) / (2 * math.pi)
            fr, _ = scene(offset + period * (10 + pp), bgc)
            cv2.imwrite(f"{work}/debug_c{cv:.2f}.png", np.clip(fr, 0, 255).astype(np.uint8))
        return
    lines = cfg.get("title_lines", [])
    outs = [(cfg.get("output", "out.mp4"), False)]
    if cfg.get("green_output"): outs.append((cfg["green_output"], True))
    for out_name, is_green in outs:
        out_path = os.path.join(pdir, out_name)
        start = 0.0 if not is_green else intro
        args = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS),
                "-i", "-", "-ss", str(start), "-i", audio, "-t", str(dur - start), "-map", "0:v", "-map", "1:a",
                "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                "-shortest", "-movflags", "+faststart", out_path]
        ff = subprocess.Popen(args, stdin=subprocess.PIPE)
        green_bg = np.zeros((H, W, 3), np.float32); green_bg[:] = (0, 255, 0)
        n = int(round((dur - start) * FPS))
        for i in range(n):
            t = start + i / FPS
            if is_green:
                frame, _ = scene(t, green_bg)
            elif t < intro:
                frame = np.zeros((H, W, 3), np.float32)
                # character whooshes in during the last part of the intro
                whoosh = cfg.get("whoosh", 0.35)
                if t > intro - whoosh:
                    u = (t - (intro - whoosh)) / whoosh
                    sc, f2 = 0.55 + 0.45 * u ** 2, None
                    fr, _ = scene(t, np.zeros_like(green_bg))
                    a = np.clip(A_body + A_head, 0, 1)
                    M = np.array([[sc, 0, (1 - sc) * W / 2 + (1 - u) * W * 0.7], [0, sc, (1 - sc) * H]], np.float32)
                    r, al = warp_rgba(fr, a, M, (W, H))
                tr, ta = text_layer(W, H, lines, t, font)
                frame = over(frame, tr, ta)
                if t > intro - whoosh:
                    frame = over(frame, r * 0.999, al)
            else:
                frame, c = scene(t, bgc)
                # entry: white flash + settle zoom
                u = t - intro
                if u < 0.5:
                    z = 1 + 0.08 * (1 - u / 0.5) ** 2
                    M = np.array([[z, 0, (1 - z) * W / 2], [0, z, (1 - z) * H / 2]], np.float32)
                    frame = cv2.warpAffine(frame, M, (W, H), borderMode=cv2.BORDER_REFLECT)
                    fl = max(0, 1 - u / 0.25)
                    frame = frame * (1 - fl) + 255 * fl
            ff.stdin.write(np.clip(frame, 0, 255).astype(np.uint8).tobytes())
            if i % 120 == 0: print(f"{out_name}: {i}/{n}", flush=True)
        ff.stdin.close(); ff.wait()
        print("wrote", out_path)


if __name__ == "__main__":
    main(sys.argv[1])

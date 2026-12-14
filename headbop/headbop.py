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
    if cfg.get("beat_offset") is not None:  # a known kick time anchors the grid
        offset = cfg["beat_offset"] % period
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
        head_vis = head_vis * (1 - cv2.GaussianBlur(hole.astype(np.float32), (0, 0), 0.8))
    else:
        head_img = img
    head_poly = poly_mask(img.shape, cfg["head_poly"])
    body = char * (1 - head_poly)
    # ---- limbs (arms): rotate around their own pivot, opposite to the head
    limb_masks = []; keep_hole = np.zeros(img.shape[:2], np.uint8)
    for L in cfg.get("limbs", []):
        lp = poly_mask(img.shape, L["poly"])
        la = lp * char * (1 - head_poly)
        cut = poly_mask(img.shape, L["cut"]) * lp
        if L.get("keep"):  # part of the body hidden behind the limb: keep it, repainted, so a moving limb uncovers torso not sky
            kp = poly_mask(img.shape, L["keep"]) * cut * char
            keep_hole |= (kp > 0.3).astype(np.uint8)
            cut = cut * (1 - poly_mask(img.shape, L["keep"]))
        body = body * (1 - cut)  # far part leaves the body; near-shoulder part stays as backing
        limb_masks.append(la)
    if keep_hole.any():
        fp = f"{work}/body_fill.png"
        if not os.path.exists(fp):
            cv2.imwrite(fp, lama(img, cv2.dilate(keep_hole, np.ones((5, 5), np.uint8))))
        body_img = cv2.imread(fp)
    else:
        body_img = img
    # ---- neck backing: flat skin drawn under the head, shows only when a big tilt uncovers the neck
    backing = np.zeros(img.shape[:2], np.float32)
    if cfg.get("neck_backing"):
        backing = poly_mask(img.shape, cfg["neck_backing"]["poly"], blur=1.5) * char
    back_col = np.array(cfg.get("neck_backing", {}).get("color", [0, 0, 0])[::-1], np.float32)

    # ---- background plate (character removed, top padded)
    bpath = f"{work}/bg_plate.png"
    big = cv2.copyMakeBorder(img, pad_top, 0, 0, 0, cv2.BORDER_REPLICATE)
    if not os.path.exists(bpath):
        hole = cv2.dilate((char > 0.05).astype(np.uint8), np.ones((25, 25), np.uint8))
        for cx_, cy_, r_ in cfg.get("bg_clear_circles", []):  # e.g. glow that should move with a limb
            cv2.circle(hole, (cx_, cy_), r_, 1, -1)
        hole = cv2.copyMakeBorder(hole, pad_top, 0, 0, 0, cv2.BORDER_CONSTANT, value=0)
        if pad_top: hole[:pad_top + 4] = 1
        plate = lama(big, hole)
        for bx0, by0, bx1, by1 in cfg.get("bg_hq_boxes", []):  # sharper fill where reveals are likely (around the head)
            by0 += pad_top; by1 += pad_top
            sub = plate.copy(); sub_hole = np.zeros_like(hole); sub_hole[by0:by1, bx0:bx1] = hole[by0:by1, bx0:bx1]
            sub[sub_hole > 0] = 0
            crop_img = big.copy(); crop_img[:by0] = plate[:by0]; crop_img[by1:] = plate[by1:]
            crop_img[:, :bx0] = plate[:, :bx0]; crop_img[:, bx1:] = plate[:, bx1:]
            hq = lama(crop_img, sub_hole)
            wgt = np.zeros(hole.shape, np.float32); wgt[by0:by1, bx0:bx1] = 1
            wgt = cv2.GaussianBlur(cv2.erode(wgt, np.ones((61, 61), np.uint8)), (0, 0), 15)[..., None]
            plate = np.where(sub_hole[..., None] > 0, hq * wgt + plate * (1 - wgt), plate).astype(np.uint8)
        cv2.imwrite(bpath, plate)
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
    bsrc = to_canvas(cv2.copyMakeBorder(body_img, pad_top, 0, 0, 0, cv2.BORDER_REPLICATE)).astype(np.float32)
    hsrc = to_canvas(cv2.copyMakeBorder(head_img, pad_top, 0, 0, 0, cv2.BORDER_REPLICATE)).astype(np.float32)
    bgc = to_canvas(bg).astype(np.float32)
    A_body, A_head, A_front, A_back = [np.clip(to_canvas(m), 0, 1) for m in (body, head_vis if cfg.get("neck_backing") else head_ext, front, backing)]
    A_limbs = [np.clip(to_canvas(m), 0, 1) for m in limb_masks]
    pivot = pt(cfg["pivot"]); anchor = pt(cfg["anchor"])
    limb_cfg = cfg.get("limbs", [])
    limb_piv = [pt(L["pivot"]) for L in limb_cfg]
    back_rgb = np.ones((H, W, 3), np.float32) * back_col
    if cfg.get("neck_backing", {}).get("outline", True):  # anime-style contour so an uncovered neck reads as a neck
        hb = (A_back > 0.5).astype(np.uint8)
        edge = hb - cv2.erode(hb, np.ones((5, 5), np.uint8))
        edge = cv2.GaussianBlur(edge.astype(np.float32), (0, 0), 0.7)[..., None]
        back_rgb = back_rgb * (1 - edge) + np.array([45, 35, 50], np.float32) * edge

    # ---- timing
    audio = cfg["audio"]
    period, offset, dur = beat_grid(audio, cfg)
    dur = cfg.get("duration", dur)
    intro = cfg.get("intro_end", 0.0)
    print(f"period {period:.3f}s ({60/period:.1f} bpm) offset {offset:.3f} dur {dur:.2f}")

    rot = cfg.get("rot_deg", 6.0); sq = cfg.get("squash", 0.03)
    arm_deg = cfg.get("arm_deg", 0.0); snap = cfg.get("snap", 0.3)
    alternate = cfg.get("alternate", True)
    wave_amp = cfg.get("wave_px", 1.6) * k
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float32)
    head_h = max(pivot[1], 1)
    wave_w = np.clip((pivot[1] - ys) / head_h, 0, 1) ** 1.5

    font = os.path.join(HERE, "fonts", cfg.get("font", "LilitaOne-Regular.ttf"))

    def ease_out_back(x, c1=cfg.get("overshoot", 1.70158)):
        return 1 + (c1 + 1) * (x - 1) ** 3 + c1 * (x - 1) ** 2

    def motion(t):
        q = (t - offset) / period; kb = math.floor(q); p = q - kb
        e = ease_out_back(min(p / snap, 1.0))
        if cfg.get("motion", "snap") == "bop":
            # measured on the reference edits: sharp peak exactly on the kick, rounded rest between beats
            d = ((t - offset + cfg.get("lead", 0.0)) / period + 0.5) % 1.0 - 0.5
            b = (1 - abs(math.sin(math.pi * d))) ** cfg.get("bop_gamma", 1.4)
            sgn = (1 if kb % 2 == 0 else -1) if alternate else 1
            return sgn * b, b, kb, p
        if cfg.get("motion", "snap") == "smooth":  # clean sine sway: one side on even beats, other on odd
            hn = math.cos(math.pi * q) if alternate else 0.5 + 0.5 * math.cos(2 * math.pi * p)
            return hn, 0.5 + 0.5 * math.cos(2 * math.pi * p), kb, p
        if alternate:  # snap side to side: left on even beats, right on odd ones
            sgn = 1 if kb % 2 == 0 else -1
            hn = sgn * (2 * e - 1)
        else:          # one-sided bop, back to neutral between beats
            hn = 1 - e if p > snap else e
        return hn, (1 - p) ** 3, kb, p

    glows = []
    for G in cfg.get("glows", []):
        r = G["radius"] * k; R = int(r * 2.2)
        yy, xx = np.mgrid[-R:R + 1, -R:R + 1].astype(np.float32)
        d = np.sqrt(xx ** 2 + yy ** 2) / r
        prof = np.exp(-d ** 2 * 1.6) * (d < 2.2)
        glows.append((pt(G["center"]), R, prof[..., None] * np.array(G["color"][::-1], np.float32), G))

    # ---- animated background: slow camera pan across the full plate + beat pulse + drifting particles
    BA = cfg.get("bg_anim")
    if BA:
        bg_full = cv2.resize(bg, (int(round(bg.shape[1] * k)), int(round(bg.shape[0] * k))),
                             interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
        rng = np.random.default_rng(7)
        NP = BA.get("particles", 0)
        P = dict(x=rng.uniform(0, W, NP), y=rng.uniform(0, H, NP), r=rng.uniform(2.0, 6.0, NP),
                 a=rng.uniform(0.25, 0.9, NP), vx=rng.uniform(0.6, 1.4, NP), vy=rng.uniform(-1.4, -0.4, NP),
                 ph=rng.uniform(0, 2 * math.pi, NP), fw=rng.uniform(0.3, 0.9, NP))
        pcol = np.array(BA.get("particle_color", [150, 210, 255])[::-1], np.float32)

    def bg_at(t):
        if not BA: return bgc
        tr = max(t - intro, 0) + BA.get("pre_roll", 0.0)
        vx = BA.get("pan_px_per_s", 30) * k
        xw = x0 * k - vx * tr  # window moves left => clouds slide right
        xw = float(np.clip(xw, 0, bg_full.shape[1] - W))
        _, b, _, _ = motion(t)
        z = BA.get("zoom", 1.0) + BA.get("pulse", 0.02) * b
        drift_y = BA.get("bob_px", 0) * k * math.sin(2 * math.pi * tr / (period * 8))
        Mi = np.array([[1 / z, 0, xw + W / 2 - W / 2 / z], [0, 1 / z, H / 2 - H / 2 / z + drift_y]], np.float32)
        out = cv2.warpAffine(bg_full, Mi, (W, H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)
        if NP:
            sc = 0.5; lay = np.zeros((int(H * sc), int(W * sc)), np.float32)
            sp = BA.get("particle_speed", 60) * k
            px = (P["x"] + P["vx"] * sp * tr + 12 * np.sin(P["ph"] + tr * P["fw"] * 2)) % (W + 40) - 20
            py = (P["y"] + P["vy"] * sp * tr) % (H + 40) - 20
            tw = 0.6 + 0.4 * np.sin(P["ph"] + tr * 3 * P["fw"])
            for xx, yy, rr, aa in zip(px, py, P["r"], P["a"] * tw * (1 + 0.6 * b)):
                cv2.circle(lay, (int(xx * sc), int(yy * sc)), max(int(rr * sc * k), 1), float(aa), -1, cv2.LINE_AA)
            lay = cv2.GaussianBlur(lay, (0, 0), 2.0)
            lay = cv2.resize(lay, (W, H))[..., None]
            out = out + lay * pcol * BA.get("particle_strength", 1.0)
        return out

    def scene(t, bg_img, shake=True):
        hn, punch, kb, p = motion(t)
        ang = rot * hn * cfg.get("rot_sign", 1)
        sx, sy = 1 + sq * punch, 1 - sq * punch
        S = np.array([[sx, 0, anchor[0] * (1 - sx)], [0, sy, anchor[1] * (1 - sy)]], np.float32)
        SR = (aff(S) @ aff(cv2.getRotationMatrix2D(pivot, ang, 1.0)))[:2]
        # hair wave
        ph = 2 * math.pi * (t / (period * 2))
        dx = wave_amp * wave_w * np.sin(ys / (16.1 * k) * 2 * math.pi * 0.25 + ph)
        mx = (xs + dx).astype(np.float32)
        head_src = cv2.remap(hsrc, mx, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        head_a = cv2.remap(A_head, mx, ys, cv2.INTER_LINEAR)
        layers = [(back_rgb, A_back, S), (bsrc, A_body, S), (head_src, head_a, SR), (src, A_front, S)]
        limb_M = []
        for L, A_l, lpv in zip(limb_cfg, A_limbs, limb_piv):
            la = -arm_deg * hn * L.get("sign", 1) * cfg.get("rot_sign", 1)
            M = (aff(S) @ aff(cv2.getRotationMatrix2D(lpv, la, 1.0)))[:2]
            layers.append((src, A_l, M)); limb_M.append(M)
        out = bg_img.copy(); alpha = np.zeros((H, W), np.float32)
        for rgb, a, M in layers:
            r, al = warp_rgba(rgb, a, M, (W, H)); out = over(out, r, al); alpha = al + alpha * (1 - al)
        for (c0, R, img_g, G) in glows:  # additive glow that follows its limb
            M = limb_M[G["limb"]] if G.get("limb") is not None else S
            cx_ = int(M[0, 0] * c0[0] + M[0, 1] * c0[1] + M[0, 2]); cy_ = int(M[1, 0] * c0[0] + M[1, 1] * c0[1] + M[1, 2])
            st = G.get("strength", 1.0) * (0.75 + 0.5 * punch)
            ya, yb, xa, xb = max(cy_ - R, 0), min(cy_ + R + 1, H), max(cx_ - R, 0), min(cx_ + R + 1, W)
            if ya < yb and xa < xb:
                out[ya:yb, xa:xb] += st * img_g[ya - (cy_ - R):yb - (cy_ - R), xa - (cx_ - R):xb - (cx_ - R)]
        if shake and cfg.get("shake_style") == "steps" and cfg.get("shake_px", 0):
            # stepped corner-jump shake measured on the reference (positions held ~4 frames @60fps)
            pat = [(1, -1), (0.85, 0.95), (-1, 0.85), (-0.85, -0.65), (0, 0), (-0.55, -0.33), (-0.43, 0.3), (-0.06, 0.12)]
            q = (t - offset) / period; kb2 = math.floor(q + 0.02)
            since = t - (offset + kb2 * period)
            every = cfg.get("shake_every", 1)
            step = int(since * cfg.get("shake_steps_per_s", 15))
            if kb2 % every == 0 and 0 <= step < len(pat) and t >= intro:
                within = since * cfg.get("shake_steps_per_s", 15) - step
                dx_, dy_ = pat[step]; mir = -1 if (kb2 // every) % 2 else 1
                a_ = cfg["shake_px"] * (W / 1080) * (1 - 0.12 * within)
                M = cv2.getRotationMatrix2D((W / 2, H / 2), 0, cfg.get("overscan", 1.04))
                M[0, 2] += a_ * dx_ * mir; M[1, 2] += a_ * dy_
                out = cv2.warpAffine(out, M, (W, H), borderMode=cv2.BORDER_REFLECT)
            elif cfg.get("overscan", 1.0) != 1.0:
                M = cv2.getRotationMatrix2D((W / 2, H / 2), 0, cfg.get("overscan", 1.04))
                out = cv2.warpAffine(out, M, (W, H), borderMode=cv2.BORDER_REFLECT)
        elif shake and cfg.get("shake_px", 0):
            amp = (1 - p) ** 4  # short hit right after each beat, then still
            f = cfg.get("shake_hz", 9.0)
            nx = math.sin(t * 2 * math.pi * f + kb * 1.7) * 0.6 + math.sin(t * 2 * math.pi * f * 1.6 + kb * 4.1) * 0.4
            ny = math.sin(t * 2 * math.pi * f * 0.9 + kb * 2.9) * 0.6 + math.sin(t * 2 * math.pi * f * 1.4 + kb * 0.7) * 0.4
            nr = math.sin(t * 2 * math.pi * f * 0.7 + kb * 3.3)
            z = cfg.get("overscan", 1.04) + cfg.get("zoom_punch", 0.03) * amp
            M = cv2.getRotationMatrix2D((W / 2, H / 2), cfg.get("shake_rot", 1.0) * amp * nr, z)
            M[0, 2] += cfg["shake_px"] * amp * nx; M[1, 2] += cfg["shake_px"] * amp * ny
            out = cv2.warpAffine(out, M, (W, H), borderMode=cv2.BORDER_REFLECT)
        return out, alpha

    if os.environ.get("DEBUG_T"):
        # stills at beat-relative times: e.g. 10.3 = beat 10, 30% into it
        for bt in map(float, os.environ["DEBUG_T"].split(",")):
            fr, _ = scene(offset + period * bt, bg_at(offset + period * bt), shake=False)
            cv2.imwrite(f"{work}/debug_{bt:.2f}.png", np.clip(fr, 0, 255).astype(np.uint8))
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
                frame, _ = scene(t, green_bg, shake=False)
            elif t < intro:
                frame = np.zeros((H, W, 3), np.float32)
                # character whooshes in during the last part of the intro
                whoosh = cfg.get("whoosh", 0.35)
                if t > intro - whoosh:
                    u = (t - (intro - whoosh)) / whoosh
                    sc, f2 = 0.55 + 0.45 * u ** 2, None
                    fr, a = scene(t, np.zeros_like(green_bg), shake=False)
                    fr = fr / np.maximum(a[..., None], 1e-3)
                    M = np.array([[sc, 0, (1 - sc) * W / 2 + (1 - u) * W * 0.7], [0, sc, (1 - sc) * H]], np.float32)
                    r, al = warp_rgba(fr, a, M, (W, H))
                tr, ta = text_layer(W, H, lines, t, font)
                frame = over(frame, tr, ta)
                if t > intro - whoosh:
                    frame = over(frame, r * 0.999, al)
            else:
                frame, c = scene(t, bg_at(t))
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

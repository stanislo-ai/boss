"""Headbop for an image with several characters; every head gets its own pivot and tilt direction.

Usage: python3 headbop_group.py projects/<name>/config.json [debug]

Coordinates in the config are in pixels of the original image. Per character, back to front:
back (flat patches under the head) -> body -> head (rotates on the pivot) -> front (collar).
rot > 0 tilts to the viewer's left, rot < 0 to the right.
"""
import importlib.util, json, math, os, subprocess, sys
from multiprocessing import Pool
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont
from headbop import HERE, lama, segment

cv2.setNumThreads(1)


def aff(M): return np.vstack([M, [0, 0, 1]])


class Rig:
    def __init__(s, path):
        s.cfg = c = json.load(open(path)); s.dir = os.path.dirname(os.path.abspath(path))
        s.work = f"{s.dir}/work"; os.makedirs(s.work, exist_ok=True)
        s.OW, s.OH = c["size"]  # output frame; the view [x, y, width] says which part of the image it shows
        vx, vy, vw = c.get("view", [0, 0, c["orig_width"]]); s.k = s.OW / vw
        im = cv2.imread(c["image"]); s.W = round(c["orig_width"] * s.k); s.H = round(im.shape[0] * s.W / im.shape[1])
        s.src = cv2.resize(im, (s.W, s.H), interpolation=cv2.INTER_AREA); s.V = np.array([[1, 0, -vx * s.k], [0, 1, -vy * s.k], [0, 0, 1.]])
        s.period = 60 / c["bpm"]; s.off = c["beat_offset"]; s.intro = c["intro_end"]
        s.lum = cv2.cvtColor(s.src, cv2.COLOR_BGR2GRAY).astype(np.float32)
        s.chars = [s.build(ch) for ch in c["chars"]]
        s.plate = s.make_plate()
        if c.get("extend_bg"):  # project hook that paints the scenery beyond the edges of the source image
            f = f"{s.work}/plate_ext.png"
            if not os.path.exists(f):
                sp = importlib.util.spec_from_file_location("ext", c["extend_bg"]); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
                cv2.imwrite(f, m.extend(s))
            s.plate = cv2.imread(f)
        s.plate = s.plate.astype(np.float32)
        r = np.random.default_rng(5); n = c.get("particles", 0)
        s.P = [r.uniform(0, s.OW, n), r.uniform(0, s.OH, n), r.uniform(1.5, 4.5, n), r.uniform(.25, .8, n), r.uniform(-14, 14, n), r.uniform(-60, -18, n), r.uniform(0, 6.28, n)]
        s.fonts = {}
        s.cards = [s.card(cd) for cd in c.get("cards", [])]

    def poly(s, p, blur=.9):
        m = np.zeros((s.H, s.W), np.uint8)
        cv2.fillPoly(m, [np.round(np.array(p, float) * s.k * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
        m = m.astype(np.float32) / 255
        return cv2.GaussianBlur(m, (0, 0), blur) if blur else m

    def stroke(s, p):
        m = np.zeros((s.H, s.W), np.uint8)
        cv2.polylines(m, [np.round(np.array(p["line"], float) * s.k * 16).astype(np.int32)], False, 255, round(p["w"] * s.k), cv2.LINE_AA, 4)
        return cv2.GaussianBlur(m.astype(np.float32) / 255, (0, 0), .8)

    def seg(s, ch):
        f = f"{s.work}/seg_{ch['name']}.png"
        if not os.path.exists(f):
            x0, y0, x1, y1 = [int(v * s.k) for v in ch["seg"]]; m = np.zeros((s.H, s.W), np.float32)
            y1 = min(y1, s.H); m[y0:y1, x0:x1] = segment(s.src[y0:y1, x0:x1]); cv2.imwrite(f, (m * 255).astype(np.uint8))
        return np.clip((cv2.imread(f, 0).astype(np.float32) / 255 - .15) / .7, 0, 1)

    def layer(s, img, a, pad=3):
        ys, xs = np.where(a > .004)
        x0, x1, y0, y1 = max(xs.min() - pad, 0), min(xs.max() + pad, s.W), max(ys.min() - pad, 0), min(ys.max() + pad, s.H)
        a = a[y0:y1, x0:x1]
        return np.dstack([img[y0:y1, x0:x1].astype(np.float32) * a[..., None], a]).astype(np.float32), x0, y0

    def build(s, ch):
        sg = s.seg(ch) if "seg" in ch else None
        def mask(d):
            m = np.zeros((s.H, s.W), np.float32)
            if "clip" in d:
                g = np.maximum(sg, s.poly(d["noseg"], 0)) if "noseg" in d else sg
                m = s.poly(d["clip"]) * g
            for p in d.get("add", []): m = np.maximum(m, s.poly(p))
            for p in d.get("dark_only", []):  # inside this area only ink belongs to the layer (gaps between strands)
                m *= 1 - s.poly(p, 0) * np.clip((s.lum - 60) / 40, 0, 1)
            for p in d.get("cut", []): m *= 1 - s.poly(p)
            return m
        head, body = mask(ch["head"]), mask(ch["body"])
        img = s.src.copy().astype(np.float32)
        for p in ch.get("paint", []): a = s.poly(p["poly"])[..., None]; img = img * (1 - a) + p["gray"] * a
        def patches(ps):
            col, al = np.zeros_like(img), np.zeros((s.H, s.W), np.float32)
            for p in ps:
                a = s.stroke(p) if "line" in p else s.poly(p["poly"], 1.2); col = col * (1 - a[..., None]) + p["gray"] * a[..., None]; al = a + al * (1 - a)
            return col / np.maximum(al, 1e-3)[..., None], al
        L = []
        if ch.get("back"): L.append((*s.layer(*patches(ch["back"])), "body"))
        keep = 1 if ch.get("paint") else 1 - np.clip(cv2.dilate(head, np.ones((ch.get("keep_px", 3),) * 2)), 0, 1)
        L.append((*s.layer(img, body * keep), "body"))
        def add_head():
            if ch["head"].get("under"): L.append((*s.layer(*patches(ch["head"]["under"])), "head"))
            L.append((*s.layer(s.src, head), "head"))
        def add_front():
            if ch.get("front"): L.append((*s.layer(s.src, np.max([s.poly(p, .7) for p in ch["front"]], 0) * np.maximum(body, .0)), "body"))
            if ch.get("front_lines"): L.append((*s.layer(*patches(ch["front_lines"])), "body"))
        # a turtleneck hides the chin; an open collar goes under it so the whole jaw line stays visible
        for step in ((add_front, add_head) if ch.get("front_under_head") else (add_head, add_front)): step()
        return dict(layers=L, full=np.maximum(head, body), piv=np.array(ch["pivot"]) * s.k, anc=np.array(ch["anchor"]) * s.k, rot=ch["rot"], name=ch["name"], shift=np.array(ch.get("shift", [0, 0])) * s.k)

    def make_plate(s):
        f = f"{s.work}/plate.png"
        if os.path.exists(f): return cv2.imread(f)
        hole = cv2.dilate((np.max([c["full"] for c in s.chars], 0) > .05).astype(np.uint8), np.ones((13, 13)))
        for p in s.cfg.get("erase", []): hole |= (s.poly(p, 0) > .5).astype(np.uint8)
        out = lama(s.src, hole)
        for b in s.cfg["plate_boxes"]:  # sharper local fills where a moving head uncovers the wall
            x0, y0, x1, y1 = [int(v * s.k) for v in b]; sub = out[y0:y1, x0:x1].copy(); h = hole[y0:y1, x0:x1]
            # context right next to the hole is real; the deep interior keeps the global fill
            near = (h > 0) & (cv2.distanceTransform(h, cv2.DIST_L2, 5) < 75)
            if not near.any(): continue
            r = lama(sub, near.astype(np.uint8)); w = np.zeros(h.shape, np.float32); w[12:-12, 12:-12] = 1
            w = cv2.GaussianBlur(w, (0, 0), 6)[..., None]; out[y0:y1, x0:x1] = (r * w + sub * (1 - w)).astype(np.uint8)
        cv2.imwrite(f, out)
        return out

    # ------------------------------------------------ motion: sharp peak on the kick, rounded rest in between
    def bop(s, t):
        d = ((t - s.off + s.cfg.get("lead", 0)) / s.period + .5) % 1 - .5
        return (1 - abs(math.sin(math.pi * d))) ** s.cfg["bop_gamma"]

    def scene(s, t, green=False):
        b = s.bop(t)
        if green: out = np.zeros((s.OH, s.OW, 3), np.float32); out[:] = (0, 255, 0)
        else:
            z = 1 + s.cfg["bg_pulse"] * b
            out = cv2.warpAffine(s.plate, np.float32([[z, 0, (1 - z) * s.cfg["bg_center"][0] * s.OW], [0, z, (1 - z) * s.cfg["bg_center"][1] * s.OH]]), (s.OW, s.OH), borderMode=cv2.BORDER_REFLECT)
        if not green and len(s.P[0]):
            tr = max(t - s.intro, 0); lay = np.zeros((s.OH // 2, s.OW // 2), np.float32); X, Y, R, A, VX, VY, PH = s.P
            for x, y, r, a, vx, vy, ph in zip(X, Y, R, A, VX, VY, PH):
                x = (x + vx * tr + 14 * math.sin(ph + tr)) % s.OW; y = (y + vy * tr) % s.OH
                cv2.circle(lay, (int(x * 8), int(y * 8)), int(r * 8), a * (.6 + .4 * math.sin(ph + 3 * tr)), -1, cv2.LINE_AA, 4)
            out += cv2.resize(cv2.GaussianBlur(lay, (0, 0), 1.3), (s.OW, s.OH))[..., None] * 190
        q = s.cfg["squash"] * b
        for c in s.chars:
            ax, ay = c["anc"]; Sq = np.array([[1 + q, 0, -ax * q], [0, 1 - q, ay * q], [0, 0, 1]])
            for rgba, x0, y0, kind in c["layers"]:
                M = Sq @ aff(cv2.getRotationMatrix2D(tuple(map(float, c["piv"])), c["rot"] * b, 1)) if kind == "head" else Sq
                M = s.V @ np.array([[1, 0, c["shift"][0]], [0, 1, c["shift"][1]], [0, 0, 1.]]) @ M @ np.array([[1, 0, x0], [0, 1, y0], [0, 0, 1.]])
                h, w = rgba.shape[:2]; P = M @ np.array([[0, w, 0, w], [0, 0, h, h], [1, 1, 1, 1]])
                X0, Y0 = np.maximum(np.floor(P[:2].min(1)).astype(int) - 1, 0); X1, Y1 = np.ceil(P[:2].max(1)).astype(int) + 2
                X1, Y1 = min(X1, s.OW), min(Y1, s.OH)
                M[0, 2] -= X0; M[1, 2] -= Y0
                r = cv2.warpAffine(rgba, M[:2], (X1 - X0, Y1 - Y0), flags=cv2.INTER_CUBIC if kind == "head" else cv2.INTER_LINEAR)
                a = np.clip(r[..., 3:], 0, 1); out[Y0:Y1, X0:X1] = r[..., :3] + out[Y0:Y1, X0:X1] * (1 - a)
        return np.clip(out, 0, 255)

    # ------------------------------------------------ intro
    def card(s, cd):
        if cd.get("scene"): return None
        x0, y0, x1, y1 = [int(v * s.k) for v in cd["crop"]]
        return cv2.resize(s.src[y0:y1, x0:x1], (cd["w"], round(cd["w"] * (y1 - y0) / (x1 - x0))), interpolation=cv2.INTER_CUBIC).astype(np.float32)

    def paste(s, dst, img, cx, cy, w, rot, bend, border=7):
        """Draw img centred at cx,cy, width w; bend pulls the corners out like a bent photo."""
        h0, w0 = img.shape[:2]
        if border: img = img.copy(); cv2.rectangle(img, (0, 0), (w0 - 1, h0 - 1), (245, 245, 245), max(1, round(border * w0 / w)) * 2)
        h = w * h0 / w0; R = int(math.hypot(w, h) * .62) + 4
        X0, X1, Y0, Y1 = max(int(cx - R), 0), min(int(cx + R), s.OW), max(int(cy - R), 0), min(int(cy + R), s.OH)
        ys, xs = np.mgrid[Y0:Y1, X0:X1].astype(np.float32); a = math.radians(rot); dx, dy = xs - cx, ys - cy
        u = (dx * math.cos(a) + dy * math.sin(a)) / (w / 2); v = (-dx * math.sin(a) + dy * math.cos(a)) / (h / 2)
        uu = u / (1 + bend * (v * v - .3) * .5); vv = v / (1 + bend * (u * u - .3) * .5)
        r = cv2.remap(img, ((uu + 1) * w0 / 2 - .5).astype(np.float32), ((vv + 1) * h0 / 2 - .5).astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        al = (np.clip((1 - np.abs(uu)) * w / 2 + .5, 0, 1) * np.clip((1 - np.abs(vv)) * h / 2 + .5, 0, 1))[..., None]
        dst[Y0:Y1, X0:X1] = r * al + dst[Y0:Y1, X0:X1] * (1 - al)

    def intro_frame(s, t):
        c = s.cfg; out = np.zeros((s.OH, s.OW, 3), np.float32)
        hits = sorted({x["t"] for x in c["texts"] + c["cards"]}); last = max([h for h in hits if h <= t], default=None)
        ox = oy = 0; jr = 0
        if last is not None and t - last < .24:  # stepped shake on every hit, as measured on the reference
            i = int((t - last) * 28); pat = [(1, -1), (.8, .9), (-.9, .7), (-.6, -.6), (.4, -.2), (-.2, .2), (0, 0)][min(i, 6)]
            ox, oy = pat[0] * 13, pat[1] * 13; jr = pat[0] * .8
        im = Image.new("L", (s.OW, s.OH), 0); d = ImageDraw.Draw(im)
        for x in c["texts"]:
            if t < x["t"]: continue
            u = min((t - x["t"]) / .14, 1); sz = int(x["size"] * (1 + .35 * (1 - u) ** 2)); f = s.fonts.setdefault(sz, ImageFont.truetype(f"{HERE}/fonts/{c['font']}", sz))
            d.text((x["x"], x["y"]), x["text"], font=f, fill=255, anchor="mm")
        tx = np.asarray(im).astype(np.float32); M = cv2.getRotationMatrix2D((s.OW / 2, s.OH / 2), jr, 1); M[0, 2] += ox; M[1, 2] += oy
        out[:] = cv2.warpAffine(tx, M, (s.OW, s.OH))[..., None]
        for x, img in zip(c["cards"], s.cards):
            if t < x["t"]: continue
            u = min((t - x["t"]) / .16, 1); pop = 1 + .22 * (1 - u) ** 2; w, cx, cy, rot, bend, bo = x["w"] * pop, x["x"] + ox, x["y"] + oy, x["rot"] + jr * 2, .09 + .1 * (1 - u), 7
            if x.get("scene"):
                e = np.clip((t - (s.intro - .32)) / .32, 0, 1) ** 4  # last card grows into the full shot on the drop
                img = s.scene(t); w = w + (s.OW * 1.02 - w) * e; cx += (s.OW / 2 - cx) * e; cy += (s.OH / 2 - cy) * e; bend *= (1 - e)
            s.paste(out, img, cx, cy, w, rot, bend, bo)
        return out

    def frame(s, t, green):
        if green: return s.scene(t, True)
        if t < s.intro: return s.intro_frame(t)
        f = s.scene(t); u = t - s.intro
        if u < .4:
            z = 1 + .06 * (1 - u / .4) ** 3; f = cv2.warpAffine(f, np.float32([[z, 0, (1 - z) * s.OW / 2], [0, z, (1 - z) * s.OH / 2]]), (s.OW, s.OH))
            fl = .8 * max(0, 1 - u / .16); f = f * (1 - fl) + 255 * fl
        end = s.cfg["duration"] - t
        return f * min(1, max(end, 0) / .25)


def run(a):
    path, green, i0, i1, out = a; r = Rig(path); fps = r.cfg["fps"]; st = r.intro if green else 0
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{r.OW}x{r.OH}", "-r", str(fps), "-i", "-", "-threads", "1",
                           "-c:v", "libx264", "-preset", "fast", "-crf", "15", "-pix_fmt", "yuv420p", out], stdin=subprocess.PIPE)
    for i in range(i0, i1): ff.stdin.write(np.clip(r.frame(st + i / fps, green), 0, 255).astype(np.uint8).tobytes())
    ff.stdin.close(); assert ff.wait() == 0
    return out


def main():
    path = sys.argv[1]; r = Rig(path); c = r.cfg  # builds the cached masks and plate once, before the workers start
    if len(sys.argv) > 2:
        cv2.imwrite(f"{r.work}/dbg_plate.jpg", r.plate)
        for n, t, g in [("rest", r.off + 8.5 * r.period, 0), ("peak", r.off + 8 * r.period, 0), ("green", r.off + 8 * r.period, 1), ("i1", 2.3, 0), ("i2", 3.3, 0), ("i3", 3.7, 0), ("i4", 4.0, 0)]:
            cv2.imwrite(f"{r.work}/dbg_{n}.png", r.frame(t, bool(g)))
        return
    for green, name in ((False, c["output"]), (True, c["green_output"])):
        st = r.intro if green else 0; n = round((c["duration"] - st) * c["fps"]); N = os.cpu_count(); e = np.linspace(0, n, N + 1).astype(int)
        with Pool(N) as p: parts = p.map(run, [(path, green, int(e[i]), int(e[i + 1]), f"{r.work}/part{i}.mp4") for i in range(N)])
        open(f"{r.work}/parts.txt", "w").write("".join(f"file '{x}'\n" for x in parts))
        dur = c["duration"] - st
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{r.work}/parts.txt", "-ss", str(st), "-i", c["audio"], "-t", str(dur), "-map", "0:v", "-map", "1:a",
                        "-af", f"afade=t=out:st={dur - .25}:d=0.25", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", f"{r.dir}/{name}"], check=True)
        print("wrote", name)


if __name__ == "__main__": main()

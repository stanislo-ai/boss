"""Paints the tunnel above the source panel so the frame can be square: brick courses are continued in
perspective on the right, a dark beamed ceiling fills the upper left, and the chapter title moves to the new corner."""
import cv2, numpy as np


def extend(r):
    K = r.k * 1079 / 1920; rng = np.random.default_rng(3)  # K: geometry below was measured on a 1920 px wide plate
    vx, vy, vw = r.cfg["view"]; E = int(round(-vy * r.k)); pl = r.plate.astype(np.float32); W = r.W; H = pl.shape[0]
    big = np.zeros((E + H, W, 3), np.float32); big[E:] = pl
    n = E + 90; ys, xs = np.mgrid[0:n, 0:W].astype(np.float32); X, Y = xs / K, (ys - E) / K
    h = 40 + (X - 1100) * .0224; top = 14.0  # height of one brick course at column X
    # register the wall against itself two courses lower, column by column, so the copy lands on the real joints
    g = cv2.GaussianBlur(cv2.cvtColor(r.plate, cv2.COLOR_BGR2GRAY), (0, 0), 1.5).astype(np.float32); C, DX, DY, Q = [], [], [], []
    for cx in range(1060, 1800, 40):
        a0, a1 = int((cx - 45) * K), int((cx + 45) * K); T = g[2:int(52 * K), a0:a1]; hy = 2 * (40 + (cx - 1100) * .0224) * K; o = 14
        y0 = int(2 + hy - o); S = g[y0:y0 + T.shape[0] + 2 * o, a0 - o:a1 + o]
        if S.shape[1] < T.shape[1] + 2 * o: continue
        _, v, _, (px, py) = cv2.minMaxLoc(cv2.matchTemplate(S, T, cv2.TM_CCOEFF_NORMED)); C.append(cx); DX.append(px - o); DY.append(y0 + py - 2); Q.append(max(v, .01) ** 3)
    fy = np.polyfit(C, DY, 1, w=Q); dx = np.polyval(np.polyfit(C, DX, 4, w=Q), np.clip(X[0], C[0], C[-1])); print("wall fit", DX, fy)
    px, py = np.tile(dx.astype(np.float32), (n, 1)), np.maximum(np.polyval(fy, X), 20)
    top = 2 + 26 * K; m = np.maximum(np.ceil((top - (ys - E)) / py), 0)
    smp = lambda m: cv2.remap(pl, (xs + px * m).astype(np.float32), (ys - E + py * m).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
    # cross-fade each repeat into the next one over a narrow band
    fr = np.clip(((ys - E) + py * m - top) / (16 * K), 0, 1)[..., None]
    wall = np.where((m > 0)[..., None], smp(m) * fr + smp(np.maximum(m + 1, 0)) * (1 - fr), smp(m))
    grain = lambda sg, a: cv2.resize(cv2.GaussianBlur(rng.normal(0, 1, (n, W)).astype(np.float32), (0, 0), sg), (W, n)) * sg * a
    base = cv2.GaussianBlur(cv2.cvtColor(pl[:int(60 * K)].astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32).mean(0)[None], (0, 0), 90 * K)
    t = np.clip(-Y / 260, 0, 1); ceil = base * 1.08 * (1 - t) + 60 * t + grain(1.1, 7) + grain(3, 5) + grain(9, 8) + grain(60, 16)
    # beams: continue the strokes that leave the panel at its top edge
    ink = np.zeros((n, W), np.float32)
    def beam(p, q, w0, w1, a):
        t = np.linspace(0, 1, 60)[:, None]; c = np.array(p) * (1 - t) + np.array(q) * t; d = np.array(q, float) - p; n = np.array([-d[1], d[0]]) / np.hypot(*d)
        w = (w0 * (1 - t) + w1 * t) / 2; j = lambda: np.cumsum(rng.normal(0, .7, (60, 1)), 0) * .8
        P = np.vstack([c + n * (w + j()), (c - n * (w + j()))[::-1]]); P[:, 1] += E / K; l = np.zeros_like(ink)
        cv2.fillPoly(l, [np.round(P * K * 16).astype(np.int32)], a * .82, cv2.LINE_AA, 4)
        for _ in range(int(16 + w0 / 2)):  # loose charcoal strokes along the beam
            u0 = rng.uniform(-.02, .7); u1 = min(u0 + rng.uniform(.2, .6), 1.0); o0, o1 = rng.normal(0, .5, 2); W0 = w0 + (w1 - w0) * u0
            A, B = [np.array(p) + d * u + n * oo * W0 for u, oo in ((u0, o0), (u1, o1))]; A[1] += E / K; B[1] += E / K; l2 = np.zeros_like(ink)
            cv2.line(l2, tuple(int(v * K * 16) for v in A), tuple(int(v * K * 16) for v in B), float(rng.uniform(.25, .6)), int(rng.integers(2, 6)), cv2.LINE_AA, 4); l += l2 * (1 - l)
        np.maximum(ink, l, out=ink)
    edge = lambda x: -(x - 985) * .565  # where the wall meets the ceiling
    beam((790, 48), (1700, -640), 30, 74, .92); beam((868, 46), (1800, -560), 26, 66, .95); beam((915, 43), (1950, -543), 24, 60, 1)
    beam((668, 40), (560, -560), 52, 84, .9); beam((500, 55), (1195, -283), 14, 26, .8); beam((-40, 70), (650, -20), 40, 26, .85)
    beam((-40, -180), (1390, -384), 26, 44, .85); beam((535, 34), (150, -560), 10, 16, .75); beam((-40, -420), (1480, -476), 34, 30, .8)
    ink = cv2.GaussianBlur(ink, (0, 0), 1.6) * np.clip(.93 + grain(1.5, .3) + grain(14, .5), 0, 1)
    side = np.clip((Y - edge(X)) / 5 + .5, 0, 1); side = cv2.GaussianBlur(side.astype(np.float32), (0, 0), 1.5)[..., None]
    shade = np.clip(1 + Y / 1500, .55, 1)[..., None]
    up = ((ceil * (1 - ink) + 25 * ink)[..., None] * (1 - side) + wall * (1 - .85 * ink[..., None] * (1 - side)) * side)
    up = up * shade; wide = 85 - 40 * np.clip((X - 940) / 160, 0, 1)
    keep = np.clip((ys - E - 1) / wide, 0, 1)[..., None]
    big[:n] = big[:n] * keep + up * (1 - keep)
    x0 = int(round(vx * r.k)); out = big[:r.OH, x0:x0 + r.OW].copy()
    b = [int(v * r.k) for v in (24, 0, 210, 46)]; t = r.src[b[1]:b[3], b[0]:b[2]]  # chapter title, cut out with its white outline
    g = (cv2.cvtColor(t, cv2.COLOR_BGR2GRAY) > 165).astype(np.uint8); g = cv2.morphologyEx(g, cv2.MORPH_CLOSE, np.ones((9, 9)))
    cs, _ = cv2.findContours(g, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE); a = np.zeros(g.shape, np.uint8)
    cv2.drawContours(a, [c for c in cs if cv2.contourArea(c) > 60], -1, 255, -1); a = cv2.GaussianBlur(a.astype(np.float32) / 255, (0, 0), .8)[..., None]
    X0, Y0 = 44, 44; q = out[Y0:Y0 + t.shape[0], X0:X0 + t.shape[1]]; q[:] = t * a + q * (1 - a)
    return np.clip(out, 0, 255).astype(np.uint8)

import numpy as np, json, cv2
D = '/tmp/claude-0/s/242466094322/scratchpad/clips/'
L = 4 * 60 / 122.99
picked = json.load(open(D + 'scan/picked.json'))
text_top = {4: 300 / 1280, 6: 600 / 1920}
def crop_box(v, s):
    r = np.load(D + f'scan/v{v}.npy'); meta = json.load(open(D + f'scan/v{v}.npy.json')); W, H = meta['W'], meta['H']
    m = (r[:, 0] >= s) & (r[:, 0] < s + L) & (r[:, 5] > 0.6); w = r[m]
    fw = np.median(w[:, 3]); cx = np.median(w[:, 1] + w[:, 3] / 2); cy = np.median(w[:, 2] + w[:, 4] / 2)
    side = W if fw / W >= 0.3 else float(np.clip(fw * 2.8, 0.5 * W, W))
    x0 = float(np.clip(cx - side / 2, 0, W - side)); y0 = float(np.clip(cy - 0.45 * side, text_top.get(v, 0) * H, H - side))
    return int(x0), int(y0), int(side)
if __name__ == '__main__':
    sel = []
    for v in range(1, 11):
        sel += [p for p in picked if int(p[1]) == v][:5]
    tiles = []
    for p in sel:
        v, s = int(p[1]), p[2]; x0, y0, side = crop_box(v, s)
        cap = cv2.VideoCapture(D + f'v{v}.mp4'); row = []
        for dt in (0.15, L / 2, L - 0.15):
            cap.set(cv2.CAP_PROP_POS_MSEC, (s + dt) * 1000); ok, f = cap.read()
            c = cv2.resize(f[y0:y0 + side, x0:x0 + side], (170, 170)); row.append(c)
        tile = np.hstack(row); cv2.putText(tile, f'v{v} {s:.1f}', (4, 18), 0, 0.55, (0, 255, 255), 2); tiles.append(tile)
    while len(tiles) % 3: tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i:i + 3]) for i in range(0, len(tiles), 3)]
    g = np.vstack(rows); cv2.imwrite(D + 'cands.jpg', g); print(g.shape, len(sel))

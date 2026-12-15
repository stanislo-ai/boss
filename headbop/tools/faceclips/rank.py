import numpy as np, json
D = '/tmp/claude-0/s/242466094322/scratchpad/clips/scan/'
L = 4 * 60 / 122.99  # 4 beats
text_top = {4: 300 / 1280, 6: 600 / 1920}   # crop must start below this (fraction of H)
exclude = {7: [(2.0, 6.5)], 9: [(0, 99)]}
cands = []
for v in range(1, 11):
    r = np.load(D + f'v{v}.npy'); meta = json.load(open(D + f'v{v}.npy.json')); W, H = meta['W'], meta['H']
    t = r[:, 0]
    for s in np.arange(0, t[-1] - L, 1 / 6):
        m = (t >= s) & (t < s + L); w = r[m]
        if len(w) < 8 or (w[:, 5] < 0.7).any(): continue
        if any(a < s + L and s < b for a, b in exclude.get(v, [])): continue
        fw = w[:, 3] / W; cx = (w[:, 1] + w[:, 3] / 2) / W; cy = (w[:, 2] + w[:, 4] / 2) / H
        yaw = np.abs(w[:, 7]).mean(); roll = np.abs(w[:, 8]).mean(); sharp = np.median(w[:, 6])
        move = np.std(cx) + np.std(cy) + np.std(fw)
        size = np.clip(fw.mean() / 0.40, 0, 1.15)
        score = size * min(sharp / 150, 1.3) * np.exp(-3 * yaw) * np.exp(-roll / 20) * np.exp(-8 * move)
        cands.append((score, v, round(s, 2), round(fw.mean(), 3), round(cx.mean(), 3), round(cy.mean(), 3), round(yaw, 2), round(roll, 1), round(sharp), round(move, 3)))
cands.sort(reverse=True)
best = {}
picked = []
for c in cands:  # non-overlapping per video
    if any(p[1] == c[1] and abs(p[2] - c[2]) < L + 0.5 for p in picked): continue
    picked.append(c)
for v in range(1, 11):
    pv = [p for p in picked if p[1] == v][:6]
    for p in pv: print(f"v{p[1]:<2} t={p[2]:6.2f} score={p[0]:.2f} fw={p[3]} cx={p[4]} cy={p[5]} yaw={p[6]} roll={p[7]} sharp={p[8]} move={p[9]}")
json.dump([list(map(float, p)) for p in picked[:80]], open(D + 'picked.json', 'w'))

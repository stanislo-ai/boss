import sys, cv2, numpy as np, json
vid, out = sys.argv[1], sys.argv[2]
det = cv2.FaceDetectorYN.create('/tmp/claude-0/s/242466094322/scratchpad/clips/yunet.onnx', '', (320, 320), 0.6)
cap = cv2.VideoCapture(vid); fps = cap.get(5); W = int(cap.get(3)); H = int(cap.get(4))
step = max(1, int(round(fps / 6))); sc = 540 / W
rows = []; i = 0
while True:
    ok = cap.grab()
    if not ok: break
    if i % step == 0:
        ok, f = cap.retrieve(); t = i / fps
        s = cv2.resize(f, None, fx=sc, fy=sc); det.setInputSize((s.shape[1], s.shape[0]))
        _, faces = det.detect(s)
        if faces is not None and len(faces):
            fc = max(faces, key=lambda r: r[2] * r[3]); x, y, w, h = fc[:4] / sc; lm = fc[4:14].reshape(5, 2) / sc
            x0, y0 = int(max(x, 0)), int(max(y, 0)); crop = cv2.cvtColor(f[y0:int(y + h), x0:int(x + w)], cv2.COLOR_BGR2GRAY)
            sharp = cv2.Laplacian(cv2.resize(crop, (128, 128)), cv2.CV_64F).var() if crop.size else 0
            re, le, no = lm[0], lm[1], lm[2]; ed = np.linalg.norm(le - re) + 1e-6
            yaw = ((no[0] - (re[0] + le[0]) / 2) / ed)  # 0 = frontal
            roll = np.degrees(np.arctan2(le[1] - re[1], le[0] - re[0]))
            rows.append([t, x, y, w, h, fc[14], sharp, yaw, roll])
        else:
            rows.append([t, 0, 0, 0, 0, 0, 0, 9, 0])
    i += 1
np.save(out, np.array(rows)); json.dump({"fps": fps, "W": W, "H": H}, open(out + '.json', 'w'))
print(vid.split('/')[-1], len(rows), 'frames scanned')

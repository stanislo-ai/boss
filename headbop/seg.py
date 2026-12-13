import sys, cv2, numpy as np, onnxruntime as ort
def segment(img_bgr, model='models/isnet.onnx'):
    s=ort.InferenceSession(model, providers=['CPUExecutionProvider'])
    h,w=img_bgr.shape[:2]; S=1024
    r=S/max(h,w); nh,nw=int(h*r),int(w*r)
    x=np.zeros((S,S,3),np.float32); ph,pw=(S-nh)//2,(S-nw)//2
    x[ph:ph+nh,pw:pw+nw]=cv2.resize(cv2.cvtColor(img_bgr,cv2.COLOR_BGR2RGB),(nw,nh))/255.
    out=s.run(None,{s.get_inputs()[0].name:x.transpose(2,0,1)[None]})[0][0,0]
    m=out[ph:ph+nh,pw:pw+nw]; return cv2.resize(m,(w,h))
if __name__=='__main__':
    img=cv2.imread(sys.argv[1]); m=segment(img)
    cv2.imwrite(sys.argv[2],(np.clip(m,0,1)*255).astype(np.uint8))

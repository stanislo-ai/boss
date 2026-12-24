"""2x upscale of line art, run from headbop/: python3 tools/upscale_anime.py in.png out.png

Model: Tomoali/realesr-animevideov3-onnx on Hugging Face (animevideov3_nchw_256x256_fp32.onnx) saved as models/animevideov3.onnx.
"""
import sys
import cv2,numpy as np,onnxruntime as ort
s=ort.InferenceSession('models/animevideov3.onnx',providers=['CPUExecutionProvider']);i=s.get_inputs()[0];print(i.shape,i.type)
im=cv2.imread(sys.argv[1]);H,W=im.shape[:2]
x=cv2.cvtColor(im,cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2,0,1)[None]/255
o=np.zeros((H*4,W*4,3),np.float32);T=224;P=16
xp=np.pad(x,((0,0),(0,0),(P,P+T),(P,P+T)),'edge')
for y in range(0,H,T):
  for c in range(0,W,T):
    r=s.run(None,{i.name:xp[:,:,y:y+T+2*P,c:c+T+2*P]})[0][0].transpose(1,2,0)[P*4:-P*4,P*4:-P*4]
    h,w=min(T,H-y)*4,min(T,W-c)*4;o[y*4:y*4+h,c*4:c*4+w]=r[:h,:w]
o=cv2.cvtColor((np.clip(o,0,1)*255).astype(np.uint8),cv2.COLOR_RGB2BGR)
h2=cv2.resize(o,(W*2,H*2),interpolation=cv2.INTER_AREA);cv2.imwrite(sys.argv[2],h2)

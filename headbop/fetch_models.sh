#!/bin/bash
# Downloads the two ONNX models (~385 MB) used by headbop.py
set -e
cd "$(dirname "$0")"; mkdir -p models
[ -f models/isnet.onnx ] || curl -L -o models/isnet.onnx https://huggingface.co/skytnt/anime-seg/resolve/main/isnetis.onnx
[ -f models/lama.onnx ]  || curl -L -o models/lama.onnx  https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx
pip install -q opencv-python-headless numpy pillow librosa scipy onnxruntime

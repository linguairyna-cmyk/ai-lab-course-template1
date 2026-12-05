# Third-party notice: face check for Motion Effects (VIDEO-EDITING-TOOLKIT)

`VIDEO-EDITING-TOOLKIT/scripts/face_detect.py` is original code in this repository. It downloads one model and uses OpenCV's built-in `FaceDetectorYN` runner. No model weights, photos or test videos are committed.

## Model: YuNet face detector (2023mar, ONNX fp32)

- Project: ShiqiYu/libfacedetection.train (YuNet). Licence: MIT. Copyright (c) 2020 Shiqi Yu.
- ONNX file used: Hugging Face `opencv/face_detection_yunet` (mirror of opencv_zoo, MIT `LICENSE` in the repository), file `face_detection_yunet_2023mar.onnx` (232,589 bytes).
- Pinned URL: `https://huggingface.co/opencv/face_detection_yunet/resolve/3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/face_detection_yunet_2023mar.onnx`
- SHA-256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- When it is downloaded: only by `motion_effects.py face-setup` or `setup_cloud_environment.sh`, into `~/.cache/ai-lab-video/models/` (or `$AI_LAB_MODEL_DIR`). The file is used only if its SHA-256 matches. Rendering never downloads it: without it the face check reports «not run».

## Runtime

`opencv-python-headless` (Apache-2.0) from `VIDEO-EDITING-TOOLKIT/requirements-matte.txt`, `cv2.FaceDetectorYN` (OpenCV 4.5.4 or newer). CPU only.

## What it does and does not do

It samples about eight frames of an effect window, finds face boxes and lets the renderer place the checklist panel or zoom caption where it covers no face. It does not track faces frame by frame, does not recognise who a person is, stores no face data beyond the box coordinates in the git-ignored scene record, and does not replace looking at the preview.

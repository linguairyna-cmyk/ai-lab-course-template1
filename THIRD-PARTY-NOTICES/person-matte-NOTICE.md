# Third-party notice: person matte engine (VIDEO-EDITING-TOOLKIT)

`VIDEO-EDITING-TOOLKIT/scripts/person_matte.py` and `matte_effects.py` are original code in this repository. They download one model and use the libraries listed below. No model weights, fonts or test videos are committed.

## Model: MODNet (portrait matting)

- Project: ZHKKKe/MODNet, https://github.com/ZHKKKe/MODNet. Licence: Apache-2.0.
- ONNX export used: Hugging Face `Xenova/modnet` (tagged Apache-2.0), file `onnx/model.onnx` (fp32, 25,888,640 bytes).
- Pinned URL: `https://huggingface.co/Xenova/modnet/resolve/fa2fa546052fba4c08921230a26cc69a333fca12/onnx/model.onnx`
- SHA-256: `07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9`
- When it is downloaded: on demand (`motion_effects.py matte-setup` / `matte`) or by `setup_cloud_environment.sh`, into `~/.cache/ai-lab-video/models/` (or `$AI_LAB_MODEL_DIR`). The file is used only if its SHA-256 matches.

## Python packages (`VIDEO-EDITING-TOOLKIT/requirements-matte.txt`, optional)

| Package | Licence |
|---|---|
| onnxruntime | MIT |
| opencv-python-headless | Apache-2.0 (the wheel bundles FFmpeg under LGPL-2.1 and other libraries; see the wheel's own notices) |
| numpy | BSD-3-Clause |
| Pillow | MIT-CMU (HPND) |

## Fonts (downloaded by `setup_cloud_environment.sh` from google/fonts, SHA-256 pinned)

Montserrat, Playfair Display, Caveat and Oswald (variable `[wght]` TTF), all under the SIL Open Font License 1.1. If a font is missing, the effects fall back to DejaVu.

## Why these were chosen (benchmark, 4 vCPU cloud container, CPU only)

| Option | Code / weights licence | Speed on 1080x1920 portrait frames | Result |
|---|---|---|---|
| MODNet fp32 (ONNX, 512x288 input) | Apache-2.0 / Apache-2.0 | ~10.7–12 fps inference only; ~8–8.5 fps for the full `matte` step (decode, inference, refinement, FFV1 write); 4.6–5.5 fps while other jobs loaded the CPU | **Chosen**: good hair and shoulder edges at a usable speed |
| MediaPipe Selfie Segmenter | Apache-2.0 / Apache-2.0 | ~67 fps | Missed dark hair against dark backgrounds; segmentation (hard) rather than matting |
| MODNet int8 (quantized) | Apache-2.0 | ~5.6 fps | Slower than fp32 on this CPU |
| BiRefNet_lite | MIT / MIT | ~0.1 fps | Best edges, far too slow for 15–90 s clips |

Not allowed and not used: RobustVideoMatting (GPL-3.0) and any non-commercial-only model.

At ~8 fps a 90-second clip (2,700 frames at 30 fps) needs about 5–6 minutes for the matte; it is computed once per source (cache keyed by the source SHA-256).

## Test footage (not committed)

Visual checks used AI-generated synthetic portrait clips (KlingAI samples) from the Hugging Face dataset `NetherlandsForensicInstitute/synthetic-portrait-videos`, licence CC-BY-SA-4.0. They were kept in a temporary scratch directory only. The unit tests use frames and masks drawn at runtime.

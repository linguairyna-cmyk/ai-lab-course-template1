#!/usr/bin/env python3
"""Face boxes on carousel slides, so Carousel Kit can warn when text sits on a face.

Usage: face_check.py slide-01.png [slide-02.png ...]  ->  JSON on stdout:
  {"ready": true, "faces": {"slide-01.png": [{"x":..,"y":..,"w":..,"h":..,"score":..}], ...}}
  {"ready": false, "reason": "..."}   when OpenCV or the face model is missing (exit code 0).

Reuses the YuNet face model of REEL AI STUDIO (VIDEO-EDITING-TOOLKIT/scripts/face_detect.py): the same pinned
weights in the user cache, never downloaded here and never committed. Run it with the Toolkit's Python
(VIDEO-EDITING-TOOLKIT/.venv/bin/python), which has OpenCV after setup_cloud_environment.sh. It only finds face
boxes in the picture; it does not recognise anyone.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
TOOLKIT_SCRIPTS = Path(__file__).resolve().parents[2] / "VIDEO-EDITING-TOOLKIT" / "scripts"
SCORE_THRESHOLD = 0.75
MIN_FACE_SHARE = 0.04  # ignore faces narrower than 4% of the slide (posters, people far away)


def main(paths: list[str]) -> dict:
    try:
        import cv2  # noqa: F401
        sys.path.insert(0, str(TOOLKIT_SCRIPTS))
        import face_detect as fd
        model = fd.ensure_model(download=False)
        if not hasattr(cv2, "FaceDetectorYN"):
            return {"ready": False, "reason": "OpenCV без FaceDetectorYN"}
    except Exception as exc:  # missing OpenCV, toolkit or weights: the check is simply unavailable
        return {"ready": False, "reason": str(exc).splitlines()[0][:200]}
    faces: dict[str, list[dict]] = {}
    for p in paths:
        img = cv2.imread(p)
        if img is None:
            faces[Path(p).name] = []
            continue
        h, w = img.shape[:2]
        det = cv2.FaceDetectorYN.create(str(model), "", (w, h), SCORE_THRESHOLD, 0.3, 50)
        _, rows = det.detect(img)
        out = []
        for row in rows if rows is not None else []:
            x, y, bw, bh, score = float(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[-1])
            if bw >= w * MIN_FACE_SHARE:
                out.append({"x": round(x), "y": round(y), "w": round(bw), "h": round(bh), "score": round(score, 3)})
        faces[Path(p).name] = out
    return {"ready": True, "faces": faces}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:]), ensure_ascii=False))

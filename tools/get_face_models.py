#!/usr/bin/env python3
"""Download the face models for the driver photo checks into backend/data/models.

    python tools/get_face_models.py           # YuNet (0.2 MB) + SFace int8 (10 MB)
    FACE_MODEL=fp32 python tools/get_face_models.py   # the float SFace (39 MB) instead

Both come from the OpenCV model zoo (YuNet: MIT licence, SFace: Apache 2.0) and are checked
against pinned SHA-256 sums (backend/app/faces.py). Hosts run this while they build. It never
fails the build: without the models the photo checks still take photos, and the fleet desk
looks at them by hand ("matching unavailable"); the server also retries the download itself.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend"))


def main() -> int:
    from app import faces

    try:
        got = faces.download_models()
    except Exception as exc:  # never fail a build over this
        print(f"face models: not downloaded ({exc}); photo checks will need a person to look", file=sys.stderr)
        return 0
    print(f"face models: {'downloaded ' + ', '.join(got) if got else 'already here'} in {faces.MODEL_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

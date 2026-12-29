from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np
from numpy.typing import NDArray

from vision.models import Frame, NormalizedBBox


class PersonBlurFilter:
    """Mandatory irreversible Gaussian blur over expanded person bounding boxes."""

    def __init__(self, margin_norm: float = 0.02, min_kernel: int = 21) -> None:
        self.margin_norm = margin_norm
        self.min_kernel = min_kernel if min_kernel % 2 == 1 else min_kernel + 1

    def blur_persons(
        self,
        frame: Frame,
        person_boxes: Sequence[NormalizedBBox],
    ) -> NDArray[np.uint8]:
        out = frame.image_bgr.copy()
        h, w = out.shape[:2]

        for box in person_boxes:
            x1 = int(max(0.0, box.x1 - self.margin_norm) * w)
            y1 = int(max(0.0, box.y1 - self.margin_norm) * h)
            x2 = int(min(1.0, box.x2 + self.margin_norm) * w)
            y2 = int(min(1.0, box.y2 + self.margin_norm) * h)
            if x2 <= x1 or y2 <= y1:
                continue

            roi = out[y1:y2, x1:x2]
            box_w = x2 - x1
            k = max(self.min_kernel, (box_w // 2) | 1)
            k = min(k, 99)
            sigma = max(10.0, k * 0.45)
            out[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (k, k), sigmaX=sigma, sigmaY=sigma)

        return out

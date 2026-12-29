from __future__ import annotations

from collections.abc import Sequence

import cv2
import numpy as np
from numpy.typing import NDArray

from vision.models import (
    Frame,
    NormalizedBBox,
    ShelfCheckResult,
    ShelfReferenceBundle,
    ShelfState,
    UnknownReason,
    ZoneConfig,
)


def _polygon_mask(shape_hw: tuple[int, int], zone: ZoneConfig) -> NDArray[np.uint8]:
    h, w = shape_hw
    pts = np.array(
        [[int(round(p.x * w)), int(round(p.y * h))] for p in zone.polygon_norm],
        dtype=np.int32,
    )
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.fillPoly(mask, [pts], 255)
    return mask


def _clahe_lab_bgr(img_bgr: NDArray[np.uint8]) -> NDArray[np.uint8]:
    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
    l_eq = clahe.apply(l_ch)
    merged = cv2.merge((l_eq, a_ch, b_ch))
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


def _patch_ssim(a_gray: NDArray[np.float32], b_gray: NDArray[np.float32]) -> float:
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu_a = float(a_gray.mean())
    mu_b = float(b_gray.mean())
    var_a = float(a_gray.var())
    var_b = float(b_gray.var())
    cov = float(((a_gray - mu_a) * (b_gray - mu_b)).mean())
    num = (2.0 * mu_a * mu_b + c1) * (2.0 * cov + c2)
    den = (mu_a**2 + mu_b**2 + c1) * (var_a + var_b + c2)
    val = num / den if den > 1e-12 else 1.0
    return float(np.clip(val, 0.0, 1.0))


def _patch_hsv_corr(a_bgr: NDArray[np.uint8], b_bgr: NDArray[np.uint8]) -> float:
    a_hsv = cv2.cvtColor(a_bgr, cv2.COLOR_BGR2HSV)
    b_hsv = cv2.cvtColor(b_bgr, cv2.COLOR_BGR2HSV)
    hist_a = cv2.calcHist([a_hsv], [0, 1], None, [18, 16], [0, 180, 0, 256])
    hist_b = cv2.calcHist([b_hsv], [0, 1], None, [18, 16], [0, 180, 0, 256])
    cv2.normalize(hist_a, hist_a, 0, 1, cv2.NORM_MINMAX)
    cv2.normalize(hist_b, hist_b, 0, 1, cv2.NORM_MINMAX)
    corr = cv2.compareHist(hist_a, hist_b, cv2.HISTCMP_CORREL)
    if np.isnan(corr):
        return 1.0 if np.allclose(a_bgr, b_bgr) else 0.0
    return float(np.clip((corr + 1.0) * 0.5, 0.0, 1.0))


def _patch_edge_sim(a_gray_u8: NDArray[np.uint8], b_gray_u8: NDArray[np.uint8]) -> float:
    ea = float(np.count_nonzero(cv2.Canny(a_gray_u8, 60, 160))) / max(a_gray_u8.size, 1)
    eb = float(np.count_nonzero(cv2.Canny(b_gray_u8, 60, 160))) / max(b_gray_u8.size, 1)
    denom = max(ea, eb, 1e-4)
    return float(np.clip(1.0 - abs(ea - eb) / denom, 0.0, 1.0))


class ReferenceCompareV1:
    """Shelf v1 visual comparator with offline/quality/occlusion/homography pre-checks."""

    def __init__(
        self,
        occlusion_margin_norm: float = 0.02,
        max_occlusion_ratio: float = 0.05,
        min_homography_inliers: int = 15,
        max_camera_shift_norm: float = 0.05,
        min_luminance: float = 20.0,
        max_luminance: float = 235.0,
        min_laplacian_var: float = 40.0,
        full_threshold: float = 0.70,
        low_threshold: float = 0.30,
        grid_cols: int = 4,
        grid_rows: int = 2,
    ) -> None:
        self.occlusion_margin_norm = occlusion_margin_norm
        self.max_occlusion_ratio = max_occlusion_ratio
        self.min_homography_inliers = min_homography_inliers
        self.max_camera_shift_norm = max_camera_shift_norm
        self.min_luminance = min_luminance
        self.max_luminance = max_luminance
        self.min_laplacian_var = min_laplacian_var
        self.full_threshold = full_threshold
        self.low_threshold = low_threshold
        self.grid_cols = grid_cols
        self.grid_rows = grid_rows

    @property
    def method_name(self) -> str:
        return "reference_compare"

    @property
    def method_version(self) -> str:
        return "ref_cmp_v1"

    def _unknown(
        self,
        zone_id,
        observed_at_utc,
        reason: UnknownReason,
        diagnostics: dict | None = None,
    ) -> ShelfCheckResult:
        return ShelfCheckResult(
            zone_id=zone_id,
            observed_at_utc=observed_at_utc,
            state=ShelfState.UNKNOWN,
            confidence_score=None,
            unknown_reason=reason,
            method_version=self.method_version,
            diagnostics=diagnostics or {},
        )

    def _occlusion_ratio(
        self,
        shape_hw: tuple[int, int],
        shelf_mask: NDArray[np.uint8],
        person_boxes: Sequence[NormalizedBBox],
    ) -> float:
        shelf_area = int(np.count_nonzero(shelf_mask))
        if shelf_area == 0 or not person_boxes:
            return 0.0
        h, w = shape_hw
        person_mask = np.zeros((h, w), dtype=np.uint8)
        for box in person_boxes:
            x1 = int(max(0.0, box.x1 - self.occlusion_margin_norm) * w)
            y1 = int(max(0.0, box.y1 - self.occlusion_margin_norm) * h)
            x2 = int(min(1.0, box.x2 + self.occlusion_margin_norm) * w)
            y2 = int(min(1.0, box.y2 + self.occlusion_margin_norm) * h)
            if x2 > x1 and y2 > y1:
                person_mask[y1:y2, x1:x2] = 255
        overlap = int(np.count_nonzero(cv2.bitwise_and(shelf_mask, person_mask)))
        return overlap / shelf_area

    def _align_to_reference(
        self,
        curr_bgr: NDArray[np.uint8],
        ref_bgr: NDArray[np.uint8],
        shelf_mask: NDArray[np.uint8],
    ) -> tuple[NDArray[np.uint8] | None, dict]:
        h, w = ref_bgr.shape[:2]
        if curr_bgr.shape[:2] != (h, w):
            curr_bgr = cv2.resize(curr_bgr, (w, h), interpolation=cv2.INTER_AREA)

        # Extract static background keypoints outside the shelf ROI.
        bg_mask = cv2.bitwise_not(shelf_mask)
        orb = cv2.ORB_create(nfeatures=800)
        curr_gray = cv2.cvtColor(curr_bgr, cv2.COLOR_BGR2GRAY)
        ref_gray = cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2GRAY)

        kp1, des1 = orb.detectAndCompute(curr_gray, bg_mask)
        kp2, des2 = orb.detectAndCompute(ref_gray, bg_mask)
        if des1 is None or des2 is None or len(kp1) < self.min_homography_inliers or len(kp2) < self.min_homography_inliers:
            return None, {"reason": "insufficient_keypoints", "inliers": 0}

        matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        raw_matches = matcher.knnMatch(des1, des2, k=2)
        good = [m for pair in raw_matches if len(pair) == 2 for m, n in (pair,) if m.distance < 0.75 * n.distance]
        if len(good) < self.min_homography_inliers:
            return None, {"reason": "insufficient_matches", "inliers": len(good)}

        src_pts = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
        dst_pts = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
        H, inlier_mask = cv2.findHomography(src_pts, dst_pts, cv2.RANSAC, 4.0)
        if H is None or inlier_mask is None:
            return None, {"reason": "homography_failed", "inliers": 0}

        inliers = int(inlier_mask.sum())
        if inliers < self.min_homography_inliers:
            return None, {"reason": "low_inliers", "inliers": inliers}

        corners = np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2)
        warped_corners = cv2.perspectiveTransform(corners, H)
        deltas = np.linalg.norm((warped_corners - corners).reshape(4, 2) / np.array([w, h]), axis=1)
        max_shift = float(deltas.max())
        if max_shift > self.max_camera_shift_norm:
            return None, {"reason": "shift_exceeded", "inliers": inliers, "max_shift_norm": max_shift}

        aligned = cv2.warpPerspective(curr_bgr, H, (w, h))
        return aligned, {"inliers": inliers, "max_shift_norm": max_shift}

    def _similarity(self, a_bgr: NDArray[np.uint8], b_bgr: NDArray[np.uint8]) -> float:
        a_gray_u8 = cv2.cvtColor(a_bgr, cv2.COLOR_BGR2GRAY)
        b_gray_u8 = cv2.cvtColor(b_bgr, cv2.COLOR_BGR2GRAY)
        ssim = _patch_ssim(a_gray_u8.astype(np.float32), b_gray_u8.astype(np.float32))
        hist = _patch_hsv_corr(a_bgr, b_bgr)
        edge = _patch_edge_sim(a_gray_u8, b_gray_u8)
        return 0.45 * ssim + 0.30 * hist + 0.25 * edge

    def evaluate(
        self,
        frame: Frame,
        zone: ZoneConfig,
        reference: ShelfReferenceBundle,
        person_boxes: Sequence[NormalizedBBox],
    ) -> ShelfCheckResult:
        # Gate 2: missing reference
        if reference.full_image_bgr is None or reference.empty_image_bgr is None:
            return self._unknown(zone.zone_id, frame.timestamp_utc, UnknownReason.MISSING_REFERENCE)

        curr_bgr = frame.image_bgr
        gray = cv2.cvtColor(curr_bgr, cv2.COLOR_BGR2GRAY)

        # Gate 3: image quality (dark / blown out / severe blur)
        mean_lum = float(gray.mean())
        lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if mean_lum < self.min_luminance or mean_lum > self.max_luminance or lap_var < self.min_laplacian_var:
            return self._unknown(
                zone.zone_id,
                frame.timestamp_utc,
                UnknownReason.POOR_IMAGE,
                {"mean_luminance": round(mean_lum, 2), "laplacian_var": round(lap_var, 2)},
            )

        ref_full = reference.full_image_bgr
        ref_empty = reference.empty_image_bgr
        h, w = ref_full.shape[:2]
        if ref_empty.shape[:2] != (h, w):
            ref_empty = cv2.resize(ref_empty, (w, h), interpolation=cv2.INTER_AREA)
        shelf_mask = _polygon_mask((h, w), zone)

        # Gate 4: person-box occlusion guard
        occ_ratio = self._occlusion_ratio((h, w), shelf_mask, person_boxes)
        if occ_ratio > self.max_occlusion_ratio:
            return self._unknown(
                zone.zone_id,
                frame.timestamp_utc,
                UnknownReason.OCCLUDED_BY_PERSON,
                {"occlusion_ratio": round(occ_ratio, 4)},
            )

        # Gate 5: reference alignment & moved-camera check
        aligned, align_diag = self._align_to_reference(curr_bgr, ref_full, shelf_mask)
        if aligned is None:
            return self._unknown(zone.zone_id, frame.timestamp_utc, UnknownReason.CAMERA_MOVED, align_diag)

        # CLAHE illumination normalization + 4x2 sub-grid scoring inside shelf ROI
        c_eq = _clahe_lab_bgr(aligned)
        f_eq = _clahe_lab_bgr(ref_full)
        e_eq = _clahe_lab_bgr(ref_empty)

        ys, xs = np.where(shelf_mask > 0)
        if len(xs) == 0 or len(ys) == 0:
            return self._unknown(zone.zone_id, frame.timestamp_utc, UnknownReason.MISSING_REFERENCE)
        x1, x2 = int(xs.min()), int(xs.max()) + 1
        y1, y2 = int(ys.min()), int(ys.max()) + 1

        patch_scores: list[float] = []
        sim_full_list: list[float] = []
        sim_empty_list: list[float] = []

        cell_w = max(1, (x2 - x1) // self.grid_cols)
        cell_h = max(1, (y2 - y1) // self.grid_rows)
        for r in range(self.grid_rows):
            for c in range(self.grid_cols):
                px1 = x1 + c * cell_w
                py1 = y1 + r * cell_h
                px2 = x2 if c == self.grid_cols - 1 else min(x2, px1 + cell_w)
                py2 = y2 if r == self.grid_rows - 1 else min(y2, py1 + cell_h)
                pmask = shelf_mask[py1:py2, px1:px2]
                if pmask.size == 0 or np.count_nonzero(pmask) < (pmask.size * 0.25):
                    continue
                sf = self._similarity(c_eq[py1:py2, px1:px2], f_eq[py1:py2, px1:px2])
                se = self._similarity(c_eq[py1:py2, px1:px2], e_eq[py1:py2, px1:px2])
                sim_full_list.append(sf)
                sim_empty_list.append(se)
                patch_scores.append(float(np.clip((sf - se + 1.0) * 0.5, 0.0, 1.0)))

        if not patch_scores:
            return self._unknown(zone.zone_id, frame.timestamp_utc, UnknownReason.MISSING_REFERENCE)

        score = float(np.mean(patch_scores))
        mean_sf = float(np.mean(sim_full_list))
        mean_se = float(np.mean(sim_empty_list))
        confidence = float(min(1.0, abs(mean_sf - mean_se) * 2.0))

        if score >= self.full_threshold:
            state = ShelfState.FULL
        elif score >= self.low_threshold:
            state = ShelfState.LOW
        else:
            state = ShelfState.EMPTY

        return ShelfCheckResult(
            zone_id=zone.zone_id,
            observed_at_utc=frame.timestamp_utc,
            state=state,
            confidence_score=round(confidence, 4),
            unknown_reason=None,
            method_version=self.method_version,
            diagnostics={
                "fullness_score": round(score, 4),
                "sim_full": round(mean_sf, 4),
                "sim_empty": round(mean_se, 4),
                **align_diag,
            },
        )

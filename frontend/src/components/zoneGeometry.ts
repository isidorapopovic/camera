import type { ZoneType } from "../api/client";

export type NormPoint = [number, number];

export interface RectLike {
  left: number;
  top: number;
  width: number;
  height: number;
}

export function clientToNorm(clientX: number, clientY: number, rect: RectLike): NormPoint {
  const safeW = Math.max(rect.width, 1);
  const safeH = Math.max(rect.height, 1);
  const x = Math.min(1, Math.max(0, (clientX - rect.left) / safeW));
  const y = Math.min(1, Math.max(0, (clientY - rect.top) / safeH));
  return [Number(x.toFixed(5)), Number(y.toFixed(5))];
}

export function normToCanvas(pt: NormPoint, width: number, height: number): [number, number] {
  return [pt[0] * width, pt[1] * height];
}

export function computeUnitNormal(p1: NormPoint, p2: NormPoint, flip: boolean): NormPoint {
  const dx = p2[0] - p1[0];
  const dy = p2[1] - p1[1];
  const len = Math.hypot(dx, dy);
  if (len <= 1e-9) {
    return flip ? [0, -1] : [0, 1];
  }
  const nx = -dy / len;
  const ny = dx / len;
  return flip ? [-nx, -ny] : [nx, ny];
}

export function validateDraftZone(zoneType: ZoneType, points: NormPoint[]): string | null {
  for (const [x, y] of points) {
    if (x < 0 || x > 1 || y < 0 || y > 1) {
      return "All points must lie inside the frame [0, 1].";
    }
  }
  if (zoneType === "entrance_line") {
    if (points.length !== 2) {
      return "Entrance line requires exactly 2 points.";
    }
    const [dx, dy] = [points[1][0] - points[0][0], points[1][1] - points[0][1]];
    if (Math.hypot(dx, dy) < 0.01) {
      return "Entrance line points must be separated.";
    }
    return null;
  }
  if (points.length < 3) {
    return "Polygon zones require at least 3 points.";
  }
  return null;
}

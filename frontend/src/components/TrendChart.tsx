export interface TrendPoint {
  bucket: string;
  value: number | null;
  isUnknown: boolean;
  secondaryValue?: number;
}

interface TrendChartProps {
  points: TrendPoint[];
  valueLabel: string;
  emptyMessage?: string;
}

export function TrendChart({
  points,
  valueLabel,
  emptyMessage = "No data recorded for this date range.",
}: TrendChartProps) {
  if (points.length === 0) {
    return <p className="muted-copy">{emptyMessage}</p>;
  }

  const width = 760;
  const height = 220;
  const padL = 44;
  const padR = 16;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const numericVals = points
    .filter((p) => !p.isUnknown && p.value !== null)
    .map((p) => p.value as number);
  const maxVal = Math.max(1, ...numericVals);
  const barSlot = plotW / points.length;
  const barW = Math.max(2, Math.min(28, barSlot * 0.72));
  const labelEvery = Math.max(1, Math.ceil(points.length / 8));

  return (
    <div className="chart-wrap">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="trend-svg"
        role="img"
        aria-label={`${valueLabel} chart`}
      >
        <defs>
          <pattern
            id="unknown-hatch"
            width="6"
            height="6"
            patternUnits="userSpaceOnUse"
            patternTransform="rotate(45)"
          >
            <rect width="6" height="6" fill="#e2e8f0" />
            <line x1="0" y1="0" x2="0" y2="6" stroke="#94a3b8" strokeWidth="2" />
          </pattern>
        </defs>

        {/* Horizontal gridlines */}
        {[0, 0.5, 1].map((frac) => {
          const y = padT + plotH * (1 - frac);
          const tick = Math.round(maxVal * frac);
          return (
            <g key={frac}>
              <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="#e2e8f0" strokeWidth="1" />
              <text x={padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="#64748b">
                {tick}
              </text>
            </g>
          );
        })}

        {points.map((pt, idx) => {
          const cx = padL + idx * barSlot + barSlot * 0.5;
          const x = cx - barW * 0.5;
          const showLabel = idx % labelEvery === 0 || idx === points.length - 1;
          const shortLabel = pt.bucket.length > 10 ? pt.bucket.slice(5) : pt.bucket;

          return (
            <g key={pt.bucket}>
              {pt.isUnknown || pt.value === null ? (
                <rect
                  x={x}
                  y={padT}
                  width={barW}
                  height={plotH}
                  fill="url(#unknown-hatch)"
                  stroke="#94a3b8"
                  strokeWidth="0.7"
                >
                  <title>{`${pt.bucket}: Unknown (camera offline/unavailable)`}</title>
                </rect>
              ) : (
                <rect
                  x={x}
                  y={padT + plotH * (1 - pt.value / maxVal)}
                  width={barW}
                  height={Math.max(2, plotH * (pt.value / maxVal))}
                  rx="2"
                  fill="#0e6b5e"
                >
                  <title>{`${pt.bucket}: ${pt.value} ${valueLabel}`}</title>
                </rect>
              )}
              {showLabel && (
                <text x={cx} y={height - 10} textAnchor="middle" fontSize="9.5" fill="#64748b">
                  {shortLabel}
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

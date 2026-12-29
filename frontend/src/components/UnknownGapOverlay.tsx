interface UnknownGapOverlayProps {
  unknownCount: number;
}

export function UnknownGapOverlay({ unknownCount }: UnknownGapOverlayProps) {
  if (unknownCount <= 0) {
    return null;
  }
  return (
    <div className="unknown-legend" role="note">
      <span className="hatch-swatch" aria-hidden="true" />
      <span>
        {unknownCount} unknown interval{unknownCount === 1 ? "" : "s"} (camera offline or unavailable — never plotted as 0)
      </span>
    </div>
  );
}

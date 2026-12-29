interface StoreTimezoneBadgeProps {
  timezone: string;
}

export function StoreTimezoneBadge({ timezone }: StoreTimezoneBadgeProps) {
  return (
    <span className="tz-badge" title="All dates and hour buckets are converted from UTC into this store timezone">
      Displayed in {timezone}
    </span>
  );
}

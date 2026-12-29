interface DateRangeFilterProps {
  fromDate: string;
  toDate: string;
  onChange: (from: string, to: string) => void;
}

export function DateRangeFilter({ fromDate, toDate, onChange }: DateRangeFilterProps) {
  function applyPreset(days: number) {
    const end = new Date();
    const start = new Date(end.getTime() - (days - 1) * 86400000);
    onChange(start.toISOString().slice(0, 10), end.toISOString().slice(0, 10));
  }

  return (
    <div className="date-range-bar" role="group" aria-label="Date range filter">
      <label className="date-field">
        <span>From</span>
        <input
          type="date"
          aria-label="From date"
          value={fromDate}
          onChange={(e) => onChange(e.target.value, toDate)}
        />
      </label>
      <label className="date-field">
        <span>To</span>
        <input
          type="date"
          aria-label="To date"
          value={toDate}
          onChange={(e) => onChange(fromDate, e.target.value)}
        />
      </label>
      <div className="preset-group">
        <button type="button" className="btn-secondary btn-sm" onClick={() => applyPreset(7)}>
          7d
        </button>
        <button type="button" className="btn-secondary btn-sm" onClick={() => applyPreset(30)}>
          30d
        </button>
        <button type="button" className="btn-secondary btn-sm" onClick={() => applyPreset(60)}>
          60d
        </button>
      </div>
    </div>
  );
}

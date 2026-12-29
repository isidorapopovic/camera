import { useCallback, useEffect, useState } from "react";
import { api, type OverviewData } from "../api/client";
import { CsvExportButton } from "../components/CsvExportButton";
import { DateRangeFilter } from "../components/DateRangeFilter";
import { LiveCameraWall } from "../components/LiveCameraWall";
import { StoreTimezoneBadge } from "../components/StoreTimezoneBadge";
import { TrendChart } from "../components/TrendChart";
import { UnknownGapOverlay } from "../components/UnknownGapOverlay";

function defaultDates(days = 30): [string, string] {
  const end = new Date();
  const start = new Date(end.getTime() - (days - 1) * 86400000);
  return [start.toISOString().slice(0, 10), end.toISOString().slice(0, 10)];
}

interface OverviewPageProps {
  storeTimezone: string;
}

export function OverviewPage({ storeTimezone }: OverviewPageProps) {
  const [initFrom, initTo] = defaultDates(30);
  const [fromDate, setFromDate] = useState(initFrom);
  const [toDate, setToDate] = useState(initTo);
  const [granularity, setGranularity] = useState<"hour" | "day" | "month">("day");
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.analyticsOverview(fromDate, toDate, granularity);
      setData(res);
      setError(null);
    } catch {
      setError("Could not load overview metrics.");
    } finally {
      setLoading(false);
    }
  }, [fromDate, toDate, granularity]);

  useEffect(() => {
    void load();
  }, [load]);

  const series = data?.series ?? [];
  const unknownCount = series.filter((p) => p.is_unknown).length;
  const chartPoints = series.map((p) => ({
    bucket: p.bucket,
    value: p.visits_inward,
    isUnknown: p.is_unknown,
  }));
  const salesPoints = series.map((p) => ({
    bucket: p.bucket,
    value: Number(p.sales_net_amount),
    isUnknown: false,
  }));

  return (
    <div className="dash-page">
      <div className="section-header-row">
        <div>
          <h2>Overview</h2>
          <p className="muted-copy">
            Visitor traffic and sales trends grouped from hourly store aggregates.
          </p>
        </div>
        <div className="toolbar-inline">
          <StoreTimezoneBadge timezone={data?.store_timezone ?? storeTimezone} />
          <CsvExportButton dataset="overview" fromDate={fromDate} toDate={toDate} />
        </div>
      </div>

      <div className="controls-bar">
        <DateRangeFilter
          fromDate={fromDate}
          toDate={toDate}
          onChange={(f, t) => {
            setFromDate(f);
            setToDate(t);
          }}
        />
        <div className="filter-group" role="group" aria-label="Granularity">
          {(["hour", "day", "month"] as const).map((g) => (
            <button
              key={g}
              type="button"
              className={granularity === g ? "filter-btn active" : "filter-btn"}
              onClick={() => setGranularity(g)}
            >
              {g === "hour" ? "Hour" : g === "day" ? "Day" : "Month"}
            </button>
          ))}
        </div>
      </div>

      {error && <div className="form-error">{error}</div>}

      <LiveCameraWall storeTimezone={data?.store_timezone ?? storeTimezone} />

      <div className="kpi-grid tabular">
        <div className="kpi-card">
          <span className="kpi-label">Visitors entered</span>
          <strong className="kpi-value">{data ? data.totals.visits_inward : "—"}</strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Net sales</span>
          <strong className="kpi-value">
            {data ? Number(data.totals.sales_net_amount).toFixed(2) : "—"}
          </strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Units sold</span>
          <strong className="kpi-value">
            {data ? Number(data.totals.sales_units).toFixed(1) : "—"}
          </strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Unknown camera min</span>
          <strong className="kpi-value">{data ? data.totals.unknown_minutes : "—"}</strong>
        </div>
      </div>

      <section className="panel-card">
        <div className="panel-header-row">
          <h3>Visitors entering</h3>
          <UnknownGapOverlay unknownCount={unknownCount} />
        </div>
        {loading ? (
          <p className="muted-copy">Loading chart...</p>
        ) : (
          <TrendChart points={chartPoints} valueLabel="visitors" />
        )}
      </section>

      <section className="panel-card">
        <div className="panel-header-row">
          <h3>Net sales amount</h3>
        </div>
        {loading ? (
          <p className="muted-copy">Loading chart...</p>
        ) : (
          <TrendChart points={salesPoints} valueLabel="net sales" />
        )}
      </section>
    </div>
  );
}

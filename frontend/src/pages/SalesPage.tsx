import { type ChangeEvent, useCallback, useEffect, useState } from "react";
import {
  api,
  type SalesComparisonData,
  type SalesDryRunResult,
  type SalesImportBatch,
} from "../api/client";
import { CsvExportButton } from "../components/CsvExportButton";
import { DateRangeFilter } from "../components/DateRangeFilter";
import { StoreTimezoneBadge } from "../components/StoreTimezoneBadge";

function defaultDates(days = 30): [string, string] {
  const end = new Date();
  const start = new Date(end.getTime() - (days - 1) * 86400000);
  return [start.toISOString().slice(0, 10), end.toISOString().slice(0, 10)];
}

interface SalesPageProps {
  role: "owner" | "staff";
  storeTimezone: string;
}

export function SalesPage({ role, storeTimezone }: SalesPageProps) {
  const [initFrom, initTo] = defaultDates(30);
  const [fromDate, setFromDate] = useState(initFrom);
  const [toDate, setToDate] = useState(initTo);
  const [comparison, setComparison] = useState<SalesComparisonData | null>(null);
  const [batches, setBatches] = useState<SalesImportBatch[]>([]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [dryRunResult, setDryRunResult] = useState<SalesDryRunResult | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [comp, history] = await Promise.all([
        api.salesComparison(fromDate, toDate),
        api.listSalesImports(),
      ]);
      setComparison(comp);
      setBatches(history);
    } catch {
      setErrorMsg("Could not load sales comparison data.");
    }
  }, [fromDate, toDate]);

  useEffect(() => {
    void load();
  }, [load]);

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    setSelectedFile(event.target.files?.[0] ?? null);
    setDryRunResult(null);
    setStatusMsg(null);
    setErrorMsg(null);
  }

  async function runUpload(dryRun: boolean) {
    if (!selectedFile) return;
    setBusy(true);
    setStatusMsg(null);
    setErrorMsg(null);
    try {
      const res = await api.uploadSalesCsv(selectedFile, dryRun);
      if (dryRun && res.ok) {
        setDryRunResult(res.body as SalesDryRunResult);
        return;
      }
      if (!dryRun && res.ok) {
        const b = res.body as SalesImportBatch;
        setStatusMsg(
          `Imported ${b.imported_count} row(s) (${b.duplicate_count} duplicate(s) skipped).`,
        );
        setDryRunResult(null);
        setSelectedFile(null);
        await load();
        return;
      }
      if (res.status === 409) {
        setErrorMsg("Duplicate file rejected (409): this exact CSV was already imported.");
        return;
      }
      if (res.status === 422 && Array.isArray(res.body?.detail?.errors)) {
        setDryRunResult({
          row_count: res.body.detail.row_count ?? 0,
          valid_count: 0,
          error_count: res.body.detail.error_count ?? res.body.detail.errors.length,
          duplicate_count: 0,
          is_duplicate_file: false,
          errors: res.body.detail.errors,
        });
        setErrorMsg("Validation failed; batch rolled back atomically.");
        return;
      }
      setErrorMsg(`Upload failed with status ${res.status}.`);
    } catch {
      setErrorMsg("Could not reach sales import endpoint.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dash-page">
      <div className="section-header-row">
        <div>
          <h2>Sales and attention</h2>
          <p className="muted-copy">
            Idempotent 9-column POS CSV import and zone-level attention vs. units sold.
          </p>
        </div>
        <div className="toolbar-inline">
          <StoreTimezoneBadge timezone={comparison?.store_timezone ?? storeTimezone} />
          <CsvExportButton dataset="sales_comparison" fromDate={fromDate} toDate={toDate} />
        </div>
      </div>

      <div className="disclaimer-banner" role="note">
        <strong>Zone-Level Comparison (not individual shopper conversion):</strong>{" "}
        {comparison?.disclaimer ??
          "Zone-level attention vs. units sold — directional comparison only, not an individual conversion rate."}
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
        {comparison && (
          <div className="store-totals-inline tabular">
            <span>Store total units: <strong>{Number(comparison.store_total_units).toFixed(1)}</strong></span>
            <span>Store net sales: <strong>{Number(comparison.store_total_net_amount).toFixed(2)}</strong></span>
          </div>
        )}
      </div>

      {errorMsg && <div className="form-error">{errorMsg}</div>}
      {statusMsg && <div className="form-success">{statusMsg}</div>}

      {role === "owner" && (
        <section className="panel-card">
          <div className="panel-header-row">
            <h3>Import sales CSV</h3>
            <span className="muted-copy">
              Columns: timestamp, store_id, transaction_id, sku, product_name, category, quantity, unit_price, discount
            </span>
          </div>
          <div className="csv-controls">
            <label className="csv-file-input">
              <span>Sales CSV file</span>
              <input
                type="file"
                accept=".csv,text/csv"
                aria-label="Sales CSV file"
                onChange={handleFileChange}
              />
            </label>
            <button
              type="button"
              className="btn-secondary"
              disabled={!selectedFile || busy}
              onClick={() => void runUpload(true)}
            >
              Validate (dry run)
            </button>
            <button
              type="button"
              className="btn-primary-inline"
              disabled={!selectedFile || busy}
              onClick={() => void runUpload(false)}
            >
              Import CSV
            </button>
          </div>

          {dryRunResult && (
            <div className="dry-run-box">
              <div className="dry-run-summary tabular">
                <span>Rows: {dryRunResult.row_count}</span>
                <span>Valid: {dryRunResult.valid_count}</span>
                <span>Duplicates: {dryRunResult.duplicate_count}</span>
                <span>Errors: {dryRunResult.error_count}</span>
                {dryRunResult.is_duplicate_file && (
                  <span className="state-badge badge-low">Duplicate file hash</span>
                )}
              </div>
              {dryRunResult.errors.length > 0 && (
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Line</th>
                        <th>Column</th>
                        <th>Code</th>
                        <th>Message</th>
                      </tr>
                    </thead>
                    <tbody>
                      {dryRunResult.errors.map((err, i) => (
                        <tr key={`${err.line_number}-${err.column}-${i}`}>
                          <td>{err.line_number}</td>
                          <td>{err.column}</td>
                          <td><code>{err.code}</code></td>
                          <td>{err.message}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      <section className="panel-card">
        <div className="panel-header-row">
          <h3>Zone-level attention vs. units sold</h3>
        </div>
        {!comparison || comparison.rows.length === 0 ? (
          <p className="muted-copy">No zone comparison rows for this period.</p>
        ) : (
          <div className="table-scroll">
            <table className="data-table tabular">
              <thead>
                <tr>
                  <th>Zone</th>
                  <th>Stops (3s+)</th>
                  <th>Engaged (15s+)</th>
                  <th>Units sold</th>
                  <th>Net sales</th>
                  <th>Units / 100 stops</th>
                  <th>Notes</th>
                </tr>
              </thead>
              <tbody>
                {comparison.rows.map((r) => (
                  <tr key={r.zone_id}>
                    <td><strong>{r.zone_name}</strong></td>
                    <td>{r.is_unknown ? "Unknown" : r.stops_count}</td>
                    <td>{r.is_unknown ? "Unknown" : r.engaged_count}</td>
                    <td>{Number(r.units_sold).toFixed(1)}</td>
                    <td>{Number(r.net_amount).toFixed(2)}</td>
                    <td>{r.units_per_100_stops === null ? "Unknown" : r.units_per_100_stops.toFixed(2)}</td>
                    <td>
                      {r.shared_badge && <span className="shared-badge">{r.shared_badge}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel-card">
        <div className="panel-header-row">
          <h3>Import history</h3>
        </div>
        {batches.length === 0 ? (
          <p className="muted-copy">No CSV batches imported yet.</p>
        ) : (
          <div className="table-scroll">
            <table className="data-table tabular">
              <thead>
                <tr>
                  <th>File</th>
                  <th>Rows</th>
                  <th>Imported</th>
                  <th>Duplicates</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((b) => (
                  <tr key={b.id}>
                    <td>{b.filename}</td>
                    <td>{b.row_count}</td>
                    <td>{b.imported_count}</td>
                    <td>{b.duplicate_count}</td>
                    <td>{b.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

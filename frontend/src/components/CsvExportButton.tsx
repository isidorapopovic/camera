import { api } from "../api/client";

interface CsvExportButtonProps {
  dataset: "overview" | "zones" | "sales_comparison";
  fromDate: string;
  toDate: string;
  label?: string;
}

export function CsvExportButton({
  dataset,
  fromDate,
  toDate,
  label = "Export CSV",
}: CsvExportButtonProps) {
  const href = api.analyticsExportUrl(dataset, fromDate, toDate);
  return (
    <a className="btn-secondary btn-sm export-link" href={href} download={`shelfsense_${dataset}.csv`}>
      {label}
    </a>
  );
}

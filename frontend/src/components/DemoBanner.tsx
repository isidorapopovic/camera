export function DemoBanner() {
  return (
    <div className="demo-banner" role="status" aria-live="polite">
      <span>SYNTHETIC DEMO MODE</span>
      <span className="detail">
        All traffic, shelf alerts, and sales figures shown here are generated sample data (is_demo = true).
      </span>
    </div>
  );
}

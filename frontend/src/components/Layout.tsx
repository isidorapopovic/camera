import type { ReactNode } from "react";
import type { StoreProfile, UserProfile } from "../api/client";
import { DemoBanner } from "./DemoBanner";

export type NavKey =
  | "overview"
  | "zones"
  | "shelves"
  | "sales"
  | "promotions"
  | "cameras"
  | "settings";

export const NAV_ITEMS: Array<{ key: NavKey; label: string; milestone: string; description: string }> = [
  {
    key: "overview",
    label: "Overview",
    milestone: "M5",
    description: "Store visitor totals, hourly/daily/monthly trends, and unknown camera-gap indicators.",
  },
  {
    key: "zones",
    label: "Zones",
    milestone: "M5",
    description: "Aisle stop counts, engaged dwell totals, and zone intensity heatmap.",
  },
  {
    key: "shelves",
    label: "Shelves and alerts",
    milestone: "M4",
    description: "Shelf availability status, live SSE stockout alerts, and acknowledge/resolve/false alarm actions.",
  },
  {
    key: "sales",
    label: "Sales",
    milestone: "M5",
    description: "9-column CSV sales import with dry-run validation and zone-level attention vs. units sold.",
  },
  {
    key: "promotions",
    label: "Promotions",
    milestone: "M6",
    description: "Explainable rule-based suggestions with sample sizes and owner approve/reject controls.",
  },
  {
    key: "cameras",
    label: "Cameras and setup",
    milestone: "M2",
    description: "Camera registration, person-blurred frame capture, normalized zone editor, and product links.",
  },
  {
    key: "settings",
    label: "Settings",
    milestone: "M5",
    description: "Store timezone, dwell thresholds, retention window, holiday closures, and blurred snapshot toggle.",
  },
];

interface LayoutProps {
  user: UserProfile;
  store: StoreProfile;
  activeNav: NavKey;
  onSelectNav: (key: NavKey) => void;
  onLogout: () => void;
  children: ReactNode;
}

export function Layout({ user, store, activeNav, onSelectNav, onLogout, children }: LayoutProps) {
  return (
    <div className="console-shell">
      <nav className="nav-rail" aria-label="Primary navigation">
        <div className="nav-brand">
          <div className="brand-mark">
            <span className="brand-square" aria-hidden="true" />
            <span>ShelfSense</span>
          </div>
        </div>

        <ul className="nav-list">
          {NAV_ITEMS.map((item) => (
            <li className="nav-item" key={item.key}>
              <button
                type="button"
                aria-current={activeNav === item.key ? "page" : undefined}
                onClick={() => onSelectNav(item.key)}
              >
                <span>{item.label}</span>
                <span className="nav-milestone-tag">{item.milestone}</span>
              </button>
            </li>
          ))}
        </ul>

        <div className="nav-footer">
          <div className="user-meta">
            <strong>{user.email}</strong>
            <span>Role: {user.role}</span>
          </div>
          <button type="button" className="btn-ghost" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </nav>

      <div className="console-main">
        <header className="topbar">
          <h1 className="topbar-title">{store.name}</h1>
          <div className="topbar-meta tabular">
            <span className="pill">Timezone: {store.timezone}</span>
            <span className="pill">Retention: {store.event_retention_days} days</span>
            <span className="pill">{user.role}</span>
          </div>
        </header>

        {store.is_demo && <DemoBanner />}

        <main className="workspace">{children}</main>
      </div>
    </div>
  );
}

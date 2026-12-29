import { useEffect, useState } from "react";
import { api, type StoreProfile, type UserProfile } from "./api/client";
import { Layout, NAV_ITEMS, type NavKey } from "./components/Layout";
import { CamerasSetupPage } from "./pages/CamerasSetupPage";
import { LoginPage } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";
import { SalesPage } from "./pages/SalesPage";
import { SettingsPage } from "./pages/SettingsPage";
import { ShelvesAlertsPage } from "./pages/ShelvesAlertsPage";
import { ZonesHeatmapPage } from "./pages/ZonesHeatmapPage";

export default function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [store, setStore] = useState<StoreProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [activeNav, setActiveNav] = useState<NavKey>("overview");

  async function loadSession() {
    try {
      const me = await api.me();
      const st = await api.currentStore();
      setUser(me);
      setStore(st);
    } catch {
      setUser(null);
      setStore(null);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadSession();
  }, []);

  async function handleLoginSuccess(loggedInUser: UserProfile) {
    setUser(loggedInUser);
    const st = await api.currentStore();
    setStore(st);
  }

  async function handleLogout() {
    try {
      await api.logout();
    } finally {
      setUser(null);
      setStore(null);
      setActiveNav("overview");
    }
  }

  if (loading) {
    return (
      <div style={{ padding: 32, color: "#526474" }} role="status">
        Loading ShelfSense...
      </div>
    );
  }

  if (!user || !store) {
    return <LoginPage onSuccess={handleLoginSuccess} />;
  }

  const currentItem = NAV_ITEMS.find((i) => i.key === activeNav) ?? NAV_ITEMS[0];

  return (
    <Layout
      user={user}
      store={store}
      activeNav={activeNav}
      onSelectNav={setActiveNav}
      onLogout={handleLogout}
    >
      {activeNav === "overview" ? (
        <OverviewPage storeTimezone={store.timezone} />
      ) : activeNav === "zones" ? (
        <ZonesHeatmapPage storeTimezone={store.timezone} />
      ) : activeNav === "shelves" ? (
        <ShelvesAlertsPage role={user.role} storeTimezone={store.timezone} />
      ) : activeNav === "sales" ? (
        <SalesPage role={user.role} storeTimezone={store.timezone} />
      ) : activeNav === "cameras" ? (
        <CamerasSetupPage role={user.role} />
      ) : activeNav === "settings" ? (
        <SettingsPage role={user.role} onStoreUpdated={setStore} />
      ) : (
        <PlaceholderPage
          title={currentItem.label}
          milestone={currentItem.milestone}
          description={currentItem.description}
          store={store}
        />
      )}
    </Layout>
  );
}

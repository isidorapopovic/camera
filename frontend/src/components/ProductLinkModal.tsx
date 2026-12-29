import { type FormEvent, useState } from "react";
import { api, type ProductItem, type ZoneItem } from "../api/client";

interface ProductLinkModalProps {
  zone: ZoneItem;
  products: ProductItem[];
  onClose: () => void;
  onSaved: (updatedZone: ZoneItem, updatedProducts: ProductItem[]) => void;
}

export function ProductLinkModal({ zone, products, onClose, onSaved }: ProductLinkModalProps) {
  const initialMap: Record<string, { linked: boolean; is_primary: boolean }> = {};
  for (const p of products) {
    const existing = zone.products.find((zp) => zp.product_id === p.id);
    initialMap[p.id] = {
      linked: Boolean(existing),
      is_primary: existing ? existing.is_primary : true,
    };
  }

  const [allProducts, setAllProducts] = useState<ProductItem[]>(products);
  const [selection, setSelection] = useState(initialMap);
  const [newSku, setNewSku] = useState("");
  const [newName, setNewName] = useState("");
  const [newCat, setNewCat] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleAddProduct(e: FormEvent) {
    e.preventDefault();
    if (!newSku.trim() || !newName.trim() || !newCat.trim()) return;
    setError(null);
    try {
      const created = await api.createProduct({
        sku: newSku.trim(),
        name: newName.trim(),
        category: newCat.trim(),
      });
      setAllProducts((prev) => [...prev, created]);
      setSelection((prev) => ({
        ...prev,
        [created.id]: { linked: true, is_primary: true },
      }));
      setNewSku("");
      setNewName("");
      setNewCat("");
    } catch {
      setError("Could not create product (SKU may already exist).");
    }
  }

  async function handleSave() {
    setSaving(true);
    setError(null);
    try {
      const links = Object.entries(selection)
        .filter(([, st]) => st.linked)
        .map(([product_id, st]) => ({ product_id, is_primary: st.is_primary }));
      const updated = await api.replaceZoneProducts(zone.id, links);
      onSaved(updated, allProducts);
    } catch {
      setError("Failed to update linked products.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={`Link products to ${zone.name}`}>
      <div className="modal-card">
        <div className="modal-header">
          <h3>Link products — {zone.name}</h3>
          <button type="button" className="btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>

        {error && (
          <div className="alert-error" role="alert">
            {error}
          </div>
        )}

        <div className="product-link-list">
          {allProducts.map((p) => {
            const st = selection[p.id] ?? { linked: false, is_primary: true };
            return (
              <div key={p.id} className="product-link-row">
                <label>
                  <input
                    type="checkbox"
                    checked={st.linked}
                    onChange={(e) =>
                      setSelection((prev) => ({
                        ...prev,
                        [p.id]: { ...st, linked: e.target.checked },
                      }))
                    }
                  />
                  <span>
                    <strong>{p.name}</strong> ({p.sku} · {p.category})
                  </span>
                </label>
                {st.linked && (
                  <label className="primary-toggle">
                    <input
                      type="checkbox"
                      checked={st.is_primary}
                      onChange={(e) =>
                        setSelection((prev) => ({
                          ...prev,
                          [p.id]: { ...st, is_primary: e.target.checked },
                        }))
                      }
                    />
                    Primary zone
                  </label>
                )}
              </div>
            );
          })}
          {allProducts.length === 0 && <p className="muted-copy">No products yet. Add one below.</p>}
        </div>

        <form className="quick-product-form" onSubmit={(e) => void handleAddProduct(e)}>
          <input placeholder="SKU" value={newSku} onChange={(e) => setNewSku(e.target.value)} required />
          <input placeholder="Product name" value={newName} onChange={(e) => setNewName(e.target.value)} required />
          <input placeholder="Category" value={newCat} onChange={(e) => setNewCat(e.target.value)} required />
          <button type="submit" className="btn-secondary">
            Add SKU
          </button>
        </form>

        <div className="modal-footer">
          <button type="button" className="btn-primary-inline" disabled={saving} onClick={() => void handleSave()}>
            {saving ? "Saving..." : "Save links"}
          </button>
        </div>
      </div>
    </div>
  );
}

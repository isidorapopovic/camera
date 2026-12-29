# ShelfSense

Canonical domain vocabulary for local retail foot-traffic, shelf-availability, and sales-informed promotion analytics.

## Language

### Store & Spatial Setup

**Store**:
A single physical retail location with one configured timezone, operating-hours schedule, data-retention policy, and set of cameras.
_Avoid_: Site, branch, tenant, shop account

**Camera**:
A video input device or recorded file source assigned to a store, producing frames for person tracking and shelf evaluation.
_Avoid_: Stream, feed, sensor, node

**Zone**:
A named, resolution-independent area or line drawn on a camera's view that defines where analytics are measured.
_Avoid_: ROI, region, box, area (when referring to the persisted entity)

**Entrance Line**:
A directed two-point zone used to count visitors crossing inwards into the store.
_Avoid_: Tripwire, gate, counter line, door zone

**Aisle Zone**:
A polygonal zone covering a floor area where visitor stops and engaged dwell are measured.
_Avoid_: Corridor, floor box, heatmap cell

**Shelf Region**:
A polygonal zone framing a physical shelf facing whose stock status is periodically evaluated and optionally linked to products.
_Avoid_: Rack, fixture, bay, slot

**Shelf Reference**:
A person-blurred still image capturing a shelf region in a known full or empty state for visual comparison.
_Avoid_: Template, baseline photo, snapshot (use Snapshot for an observation capture)

### Traffic & Dwell Analytics

**Visitor**:
An anonymous count of an entrance crossing in the inward direction.
_Avoid_: Customer, shopper identity, unique person, headcount (unless noting raw frame detections)

**Track Session**:
A temporary, random identifier grouping sequential detections of one moving person within a single camera run; never linked across cameras or tied to identity.
_Avoid_: Person ID, customer ID, user ID, ReID

**Stop**:
A dwell interval inside an aisle zone or shelf region lasting at least the store's stop threshold (default 3 seconds).
_Avoid_: Visit (reserved for entrance crossings), pause, glance

**Engaged Dwell**:
A stop lasting at least the store's engaged threshold (default 15 seconds).
_Avoid_: Deep engagement, conversion, interest

### Shelf Monitoring & Alerts

**Shelf Status**:
The evaluated availability state of a shelf region: `full`, `low`, `empty`, or `unknown`.
_Avoid_: Stock level, inventory count, quantity on shelf

**Unknown State**:
An explicit status indicating the system cannot reliably judge traffic or shelf availability (e.g., occluded, offline, moved, or poor image); never represented as zero or empty.
_Avoid_: Error, zero, null, offline count

**Stockout Alert**:
An actionable notification opened for a shelf region after repeated low or empty observations, limited to at most one open alert per shelf.
_Avoid_: Ticket, incident, notification (when referring to the stateful shelf alert record)

### Sales & Promotions

**Sales Transaction**:
A single completed point-of-sale receipt imported from a store CSV file.
_Avoid_: Order, invoice, basket

**Sales Line**:
One SKU line item belonging to a sales transaction, recording quantity, unit price, and discount.
_Avoid_: Item, order line, product row

**Zone Attention vs. Sales**:
A zone-level, hourly comparison pairing observed stops and engaged dwell with units sold for products linked to that zone; not an individual shopper conversion metric.
_Avoid_: Conversion rate, shopper conversion, buy-through rate

**Promotion Suggestion**:
An explainable, rule-generated recommendation shown with its supporting metrics, sample size, and date range for owner approval or rejection.
_Avoid_: Auto-promo, campaign, ML forecast, discount rule

### Operation Modes

**Demo Mode**:
A clearly labelled operating mode populated exclusively with synthetic data so the dashboard and workflows can be evaluated without live cameras.
_Avoid_: Live preview, mock production, sample store (without explicit demo label)

#!/usr/bin/env node
/**
 * Deterministic 200-action Playwright UI chaos stress audit for ShelfSense.
 * Verifies zero uncaught pageerrors, zero unexpected console errors,
 * zero HTTP 5xx responses, and zero leaked stack traces or secrets.
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..");
const require = createRequire(import.meta.url);

let playwright;
try {
  playwright = require(path.join(repoRoot, "frontend", "node_modules", "playwright-core"));
} catch {
  playwright = require("playwright-core");
}

function parseArgs(argv) {
  const opts = { actions: 200, seed: 2026, url: process.env.SHELFSENSE_URL || "http://localhost:5173" };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--actions" && argv[i + 1]) opts.actions = Number(argv[++i]);
    else if (argv[i] === "--seed" && argv[i + 1]) opts.seed = Number(argv[++i]);
    else if (argv[i] === "--url" && argv[i + 1]) opts.url = argv[++i];
  }
  return opts;
}

function loadDotEnv(filePath) {
  const out = {};
  if (!fs.existsSync(filePath)) return out;
  for (const rawLine of fs.readFileSync(filePath, "utf8").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#") || !line.includes("=")) continue;
    const idx = line.indexOf("=");
    const key = line.slice(0, idx).trim();
    let val = line.slice(idx + 1).trim();
    if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
      val = val.slice(1, -1);
    }
    out[key] = val;
  }
  return out;
}

// Deterministic Mulberry32 PRNG
function makeRng(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const args = parseArgs(process.argv.slice(2));
const dotenv = loadDotEnv(path.join(repoRoot, ".env"));
const OWNER_EMAIL = process.env.DEMO_SEED_OWNER_EMAIL || dotenv.DEMO_SEED_OWNER_EMAIL || "owner@demo.shelfsense.local";
const OWNER_PASSWORD = process.env.DEMO_SEED_OWNER_PASSWORD || dotenv.DEMO_SEED_OWNER_PASSWORD || "";
const STAFF_EMAIL = process.env.DEMO_SEED_STAFF_EMAIL || dotenv.DEMO_SEED_STAFF_EMAIL || "staff@demo.shelfsense.local";
const STAFF_PASSWORD = process.env.DEMO_SEED_STAFF_PASSWORD || dotenv.DEMO_SEED_STAFF_PASSWORD || "";
const BROWSER_CHANNEL = process.env.PLAYWRIGHT_CHANNEL || "msedge";

if (!OWNER_PASSWORD || !STAFF_PASSWORD) {
  console.error("Missing DEMO_SEED_OWNER_PASSWORD or DEMO_SEED_STAFF_PASSWORD in env or .env");
  process.exit(1);
}

const secretNeedles = [
  dotenv.POSTGRES_PASSWORD,
  dotenv.SESSION_SECRET,
  dotenv.INGEST_API_KEY,
  OWNER_PASSWORD,
  STAFF_PASSWORD,
  "CHAOS_RTSP_SECRET_999",
].filter((s) => s && s.length >= 6);

const TRACE_PATTERNS = [
  "Traceback (most recent call last)",
  "sqlalchemy.",
  'File "/app/',
  "psycopg",
  "pg8000.exceptions",
];

const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "shelfsense_chaos_"));
const csvFixtures = {
  empty: path.join(tempDir, "empty.csv"),
  badHeaders: path.join(tempDir, "bad_headers.csv"),
  badTypes: path.join(tempDir, "bad_types.csv"),
  corruptUtf8: path.join(tempDir, "corrupt_utf8.csv"),
};
fs.writeFileSync(csvFixtures.empty, "", "utf8");
fs.writeFileSync(csvFixtures.badHeaders, "foo,bar,baz\n1,2,3\n", "utf8");
fs.writeFileSync(
  csvFixtures.badTypes,
  "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\nnot-a-date,bad-uuid,T1,SKU1,Item,Cat,abc,-9,999999\n",
  "utf8",
);
fs.writeFileSync(csvFixtures.corruptUtf8, Buffer.from([0xff, 0xfe, 0x00, 0x81, 0x2c, 0x0a, 0xff]));

const NAV_LABELS = [
  "^Overview",
  "^Zones",
  "^Shelves and alerts",
  "^Sales",
  "^Promotions",
  "^Cameras and setup",
  "^Settings",
];

async function safeClick(locator) {
  try {
    if ((await locator.count()) > 0 && (await locator.first().isVisible())) {
      if (await locator.first().isEnabled()) {
        await locator.first().click({ timeout: 2000 });
        return true;
      }
    }
  } catch {
    // Transient detach during rapid chaos clicks is acceptable; pageerrors/5xx are asserted globally.
  }
  return false;
}

async function login(page, email, password) {
  await page.locator("#login-email").fill(email);
  await page.locator("#login-password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("navigation", { name: "Primary navigation" }).waitFor({ state: "visible", timeout: 15000 });
}

async function main() {
  const rng = makeRng(args.seed);
  const pick = (arr) => arr[Math.floor(rng() * arr.length)];

  const pageErrors = [];
  const consoleErrors = [];
  const http5xx = [];
  const leakedTraces = [];
  const statusCounts = {};
  const actionCounts = {};

  const browser = await playwright.chromium.launch({
    channel: BROWSER_CHANNEL,
    headless: true,
    args: ["--disable-gpu-sandbox", "--use-gl=angle", "--use-angle=swiftshader"],
  });

  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    const page = await context.newPage();

    page.on("pageerror", (err) => {
      pageErrors.push(String(err));
    });
    page.on("console", (msg) => {
      if (msg.type() !== "error") return;
      const text = msg.text();
      // Ignore expected browser console entries logged for intentional 4xx negative-input probes
      if (/Failed to load resource: the server responded with a status of 4(00|01|03|04|09|13|22)/i.test(text)) {
        return;
      }
      consoleErrors.push(text);
    });
    page.on("response", async (resp) => {
      const status = resp.status();
      const bucket = `${Math.floor(status / 100)}xx`;
      statusCounts[bucket] = (statusCounts[bucket] || 0) + 1;
      const url = resp.url();
      if (status >= 500) {
        http5xx.push(`${status} ${url}`);
      }
      if (url.includes("/api/v1/") && !url.includes("/live.mjpeg") && !url.includes("/alerts/stream")) {
        const ctype = resp.headers()["content-type"] || "";
        if (ctype.includes("json") || ctype.includes("text")) {
          try {
            const body = await resp.text();
            for (const pat of TRACE_PATTERNS) {
              if (body.includes(pat)) {
                leakedTraces.push(`TRACE(${pat}) on ${status} ${url}`);
              }
            }
            for (const sec of secretNeedles) {
              if (body.includes(sec)) {
                leakedTraces.push(`SECRET_ECHO on ${status} ${url}`);
              }
            }
          } catch {
            // Body unavailable on aborted responses during rapid tab switches
          }
        }
      }
    });

    await page.goto(args.url, { waitUntil: "networkidle" });
    await login(page, OWNER_EMAIL, OWNER_PASSWORD);
    const nav = page.getByRole("navigation", { name: "Primary navigation" });

    for (let i = 1; i <= args.actions; i++) {
      const r = rng();
      let kind = "tab_switch";
      if (r < 0.36) {
        kind = "tab_switch";
        const label = pick(NAV_LABELS);
        await safeClick(nav.getByRole("button", { name: new RegExp(label, "i") }));
      } else if (r < 0.50) {
        kind = "overview_controls";
        await safeClick(nav.getByRole("button", { name: /^Overview/i }));
        const btnLabel = pick(["7d", "30d", "60d", "Hour", "Day", "Month"]);
        await safeClick(page.getByRole("button", { name: btnLabel, exact: true }));
      } else if (r < 0.64) {
        kind = "malformed_csv";
        await safeClick(nav.getByRole("button", { name: /^Sales/i }));
        const fileInput = page.locator('input[type="file"]');
        if ((await fileInput.count()) > 0) {
          const csvKey = pick(Object.keys(csvFixtures));
          await fileInput.first().setInputFiles(csvFixtures[csvKey]).catch(() => {});
          await safeClick(page.getByRole("button", { name: rng() < 0.6 ? "Validate (dry run)" : "Import CSV" }));
        }
      } else if (r < 0.76) {
        kind = "alerts_and_modals";
        await safeClick(nav.getByRole("button", { name: /^Shelves and alerts/i }));
        await safeClick(page.getByRole("button", { name: pick(["Open", "All", "Resolved"]), exact: true }));
        if (rng() < 0.45) {
          const opened =
            (await safeClick(page.getByRole("button", { name: /View blurred crop/i }))) ||
            (await safeClick(page.getByRole("button", { name: /^References$/i })));
          if (opened) {
            await page.waitForTimeout(80);
            await safeClick(page.getByRole("button", { name: "Close" }));
          }
        }
      } else if (r < 0.86) {
        kind = "promo_filters";
        await safeClick(nav.getByRole("button", { name: /^Promotions/i }));
        await safeClick(page.getByRole("button", { name: pick(["Pending", "Approved", "Rejected", "All"]), exact: true }));
      } else if (r < 0.94) {
        kind = "camera_bad_form";
        await safeClick(nav.getByRole("button", { name: /^Cameras and setup/i }));
        const typeSelect = page.getByLabel("Source type");
        if ((await typeSelect.count()) > 0) {
          const isRtsp = rng() < 0.65;
          await typeSelect.selectOption(isRtsp ? "rtsp" : "file").catch(() => {});
          const nameInput = page.getByPlaceholder("Camera name");
          await nameInput.fill(isRtsp ? "Chaos RTSP Cam" : "").catch(() => {});
          const srcInput = isRtsp
            ? page.getByPlaceholder(/rtsp:\/\//i)
            : page.getByPlaceholder(/local_clips/i);
          if ((await srcInput.count()) > 0) {
            await srcInput.first().fill(isRtsp ? "rtsp://admin:CHAOS_RTSP_SECRET_999@10.0.0.99/stream" : "").catch(() => {});
          }
          await safeClick(page.getByRole("button", { name: "Add camera" }));
        }
      } else {
        kind = "inspector_or_settings_probe";
        if (rng() < 0.5) {
          await safeClick(nav.getByRole("button", { name: /^Overview/i }));
          if (await safeClick(page.getByRole("button", { name: /Inspect/i }))) {
            await page.waitForTimeout(80);
            await safeClick(page.getByRole("button", { name: /HUD overlays:/i }));
            await safeClick(page.getByRole("button", { name: "Close" }));
          }
        } else {
          await safeClick(nav.getByRole("button", { name: /^Settings/i }));
          const tzInput = page.getByLabel("Store timezone");
          if ((await tzInput.count()) > 0) {
            const origTz = await tzInput.inputValue().catch(() => "Europe/Belgrade");
            await tzInput.fill("Invalid/Chaos_Zone").catch(() => {});
            await safeClick(page.getByRole("button", { name: "Save settings" }));
            await page.waitForTimeout(100);
            await tzInput.fill(origTz || "Europe/Belgrade").catch(() => {});
          }
        }
      }

      actionCounts[kind] = (actionCounts[kind] || 0) + 1;
      await page.waitForTimeout(35);
    }

    // Staff read-only sanity pass
    await safeClick(page.getByRole("button", { name: "Sign out" }));
    await page.locator("#login-email").waitFor({ state: "visible", timeout: 10000 });
    await login(page, STAFF_EMAIL, STAFF_PASSWORD);
    for (const label of ["^Overview", "^Zones", "^Shelves and alerts", "^Sales", "^Promotions", "^Cameras and setup", "^Settings"]) {
      await safeClick(nav.getByRole("button", { name: new RegExp(label, "i") }));
      await page.waitForTimeout(150);
    }
    const saveSettingsBtn = page.getByRole("button", { name: "Save settings" });
    const staffCanSaveSettings = (await saveSettingsBtn.count()) > 0 && (await saveSettingsBtn.isVisible());

    console.log("=== UI Chaos Audit Summary ===");
    console.log(`URL: ${args.url} | Seed: ${args.seed} | Actions: ${args.actions}`);
    console.log("Action breakdown:", actionCounts);
    console.log("HTTP status buckets:", statusCounts);
    console.log(`Staff read-only settings check: save_button_hidden=${!staffCanSaveSettings}`);
    console.log(`pageErrors: ${pageErrors.length}`);
    console.log(`consoleErrors: ${consoleErrors.length}`);
    console.log(`http5xx: ${http5xx.length}`);
    console.log(`leakedTraces/secrets: ${leakedTraces.length}`);

    if (pageErrors.length) console.error("PAGE ERRORS:", pageErrors.slice(0, 10));
    if (consoleErrors.length) console.error("CONSOLE ERRORS:", consoleErrors.slice(0, 10));
    if (http5xx.length) console.error("HTTP 5XX:", http5xx.slice(0, 10));
    if (leakedTraces.length) console.error("LEAKED TRACES:", leakedTraces.slice(0, 10));

    if (pageErrors.length || consoleErrors.length || http5xx.length || leakedTraces.length || staffCanSaveSettings) {
      process.exitCode = 1;
    }
  } finally {
    await browser.close();
    fs.rmSync(tempDir, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error("UI chaos audit crashed:", err);
  process.exit(1);
});

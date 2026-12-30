#!/usr/bin/env node
/**
 * End-to-End Browser, Proxy & API Security Suite (Playwright).
 * Runs against a live ShelfSense stack (default http://localhost:5173)
 * and optionally probes Caddy TLS (https://localhost:8443) when reachable.
 * Writes gitignored recordings/security_e2e_report.json.
 */
import fs from "node:fs";
import https from "node:https";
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

const dotenv = loadDotEnv(path.join(repoRoot, ".env"));
const BASE_URL = process.env.SHELFSENSE_URL || "http://localhost:5173";
const TLS_URL = process.env.SHELFSENSE_TLS_URL || "https://localhost:8443";
const OWNER_EMAIL = process.env.DEMO_SEED_OWNER_EMAIL || dotenv.DEMO_SEED_OWNER_EMAIL || "owner@demo.shelfsense.local";
const OWNER_PASSWORD = process.env.DEMO_SEED_OWNER_PASSWORD || dotenv.DEMO_SEED_OWNER_PASSWORD || "";
const SANDBOX_EMAIL = process.env.PILOT_SANDBOX_OWNER_EMAIL || "sandbox@shelfsense.local";
const SANDBOX_PASSWORD =
  process.env.PILOT_SANDBOX_OWNER_PASSWORD || dotenv.PILOT_SANDBOX_OWNER_PASSWORD || "SandboxOwner!2026";
const BROWSER_CHANNEL = process.env.PLAYWRIGHT_CHANNEL || (process.platform === "win32" ? "msedge" : undefined);
const REPORT_PATH = path.join(repoRoot, "recordings", "security_e2e_report.json");
const RATE_LIMIT_MAX = Number(process.env.LOGIN_RATE_LIMIT_MAX_ATTEMPTS || dotenv.LOGIN_RATE_LIMIT_MAX_ATTEMPTS || 8);

if (!OWNER_PASSWORD) {
  console.error("Missing DEMO_SEED_OWNER_PASSWORD in env or .env");
  process.exit(1);
}

const NAV_LABELS = [
  "^Overview",
  "^Zones",
  "^Shelves and alerts",
  "^Sales",
  "^Promotions",
  "^Cameras and setup",
  "^Settings",
];

function check(results, name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail });
  const tag = ok ? "PASS" : "FAIL";
  console.log(`[${tag}] ${name}${detail ? ` — ${detail}` : ""}`);
}

async function loginUi(page, email, password) {
  await page.locator("#login-email").fill(email);
  await page.locator("#login-password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("navigation", { name: "Primary navigation" }).waitFor({ state: "visible", timeout: 15000 });
}

async function probeCaddyTls(url) {
  return new Promise((resolve) => {
    const req = https.get(`${url}/api/v1/health`, { rejectUnauthorized: false, timeout: 2500 }, (res) => {
      resolve({ reachable: true, status: res.statusCode, headers: res.headers });
      res.resume();
    });
    req.on("error", () => resolve({ reachable: false }));
    req.on("timeout", () => {
      req.destroy();
      resolve({ reachable: false });
    });
  });
}

async function cookieHeaderForContext(context, targetUrl) {
  const cookies = await context.cookies(targetUrl);
  return cookies.map((c) => `${c.name}=${c.value}`).join("; ");
}

async function main() {
  const startedAt = Date.now();
  const results = [];
  const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "shelfsense_sece2e_"));
  let xssDialogs = [];

  const launchOpts = {
    headless: true,
    args: ["--disable-gpu-sandbox", "--use-gl=angle", "--use-angle=swiftshader"],
  };
  if (BROWSER_CHANNEL) launchOpts.channel = BROWSER_CHANNEL;

  const browser = await playwright.chromium.launch(launchOpts);
  let ctxA = null;
  let ctxB = null;
  let createdCamId = null;

  try {
    // ------------------------------------------------------------------
    // SUITE 1: Browser Login, Cookie Flags, Rate Limiting & Two-Tab Logout
    // ------------------------------------------------------------------
    ctxA = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    await ctxA.addInitScript(() => {
      window.__cspViolations = [];
      document.addEventListener("securitypolicyviolation", (ev) => {
        window.__cspViolations.push(`${ev.violatedDirective}: ${ev.blockedURI || "inline"}`);
      });
    });
    const tab1 = await ctxA.newPage();
    const xssConsoleErrors = [];
    tab1.on("console", (msg) => {
      if (msg.type() !== "error") return;
      const text = msg.text();
      if (/Failed to load resource: the server responded with a status of 4(01|03|04|22|29)/i.test(text)) return;
      xssConsoleErrors.push(text);
    });
    tab1.on("dialog", async (d) => {
      xssDialogs.push(d.message());
      await d.dismiss();
    });

    await tab1.goto(BASE_URL, { waitUntil: "networkidle" });

    // SQLi & XSS login inputs + invalid creds return uniform 401
    const probeRespUnknown = await tab1.evaluate(async () => {
      const r = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: "' OR 1=1 --", password: "<script>alert(1)</script>" }),
      });
      return { status: r.status, body: await r.json() };
    });
    const probeRespWrongPw = await tab1.evaluate(async (email) => {
      const r = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password: "DefinitelyWrongPassword!123" }),
      });
      return { status: r.status, body: await r.json() };
    }, OWNER_EMAIL);

    check(
      results,
      "login.uniform_401_sqli_xss_inputs",
      probeRespUnknown.status === 401 &&
        probeRespWrongPw.status === 401 &&
        JSON.stringify(probeRespUnknown.body) === JSON.stringify(probeRespWrongPw.body),
      `unknown=${probeRespUnknown.status} wrongPw=${probeRespWrongPw.status}`,
    );

    // Trigger 429 on an isolated probe email so real accounts aren't locked out
    const rlEmail = `rl-e2e-${Date.now()}@invalid.local`;
    let got429 = false;
    let retryAfter = "";
    for (let i = 0; i < RATE_LIMIT_MAX + 3; i++) {
      const r = await tab1.evaluate(async (email) => {
        const resp = await fetch("/api/v1/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email, password: "bad" }),
        });
        return { status: resp.status, retryAfter: resp.headers.get("retry-after") || "" };
      }, rlEmail);
      if (r.status === 429) {
        got429 = true;
        retryAfter = r.retryAfter;
        break;
      }
    }
    check(
      results,
      "login.rate_limit_429_and_retry_after",
      got429 && Number(retryAfter) >= 1,
      `429=${got429} Retry-After=${retryAfter}`,
    );

    // Valid UI login & real browser cookie inspection
    await loginUi(tab1, OWNER_EMAIL, OWNER_PASSWORD);
    const cookies = await ctxA.cookies(BASE_URL);
    const sessCookie = cookies.find((c) => c.name === "shelfsense_session");
    check(
      results,
      "cookies.httponly_and_samesite_lax",
      Boolean(sessCookie && sessCookie.httpOnly === true && (sessCookie.sameSite === "Lax" || sessCookie.sameSite === "Strict")),
      sessCookie ? `httpOnly=${sessCookie.httpOnly} sameSite=${sessCookie.sameSite} secure=${sessCookie.secure}` : "missing",
    );

    // Optional Caddy TLS header & Secure cookie flag check
    const caddy = await probeCaddyTls(TLS_URL);
    if (caddy.reachable) {
      check(
        results,
        "proxy.caddy_security_headers",
        caddy.headers["x-content-type-options"] === "nosniff" &&
          caddy.headers["x-frame-options"] === "DENY" &&
          caddy.headers["referrer-policy"] === "no-referrer" &&
          String(caddy.headers["content-security-policy"] || "").includes("frame-ancestors 'none'") &&
          !String(caddy.headers["content-security-policy"] || "").includes(",") &&
          String(caddy.headers["permissions-policy"] || "").includes("camera=()") &&
          Boolean(caddy.headers["strict-transport-security"]),
        `status=${caddy.status} nosniff=${caddy.headers["x-content-type-options"]} xfo=${caddy.headers["x-frame-options"]} ref=${caddy.headers["referrer-policy"]} hsts=${Boolean(caddy.headers["strict-transport-security"])}`,
      );

      // Suite 12a: OpenAPI docs disabled (404) on Caddy :8443
      const docsTls = await Promise.all(
        ["/docs", "/redoc", "/openapi.json"].map(
          (p) =>
            new Promise((resolve) => {
              const req = https.get(`${TLS_URL}${p}`, { rejectUnauthorized: false, timeout: 2500 }, (res) => {
                resolve({ path: p, status: res.statusCode });
                res.resume();
              });
              req.on("error", () => resolve({ path: p, status: 0 }));
            }),
        ),
      );
      check(
        results,
        "recon.openapi_docs_404_on_caddy_8443",
        docsTls.every((d) => d.status === 404),
        JSON.stringify(docsTls),
      );

      const tlsCtx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1280, height: 720 } });
      try {
        const tlsPage = await tlsCtx.newPage();
        await tlsPage.goto(TLS_URL, { waitUntil: "networkidle" });
        await loginUi(tlsPage, OWNER_EMAIL, OWNER_PASSWORD);
        const tlsCookies = await tlsCtx.cookies(TLS_URL);
        const tlsSess = tlsCookies.find((c) => c.name === "shelfsense_session");
        check(
          results,
          "cookies.tls_secure_flag_on_caddy_8443",
          Boolean(tlsSess && tlsSess.httpOnly === true && (tlsSess.sameSite === "Lax" || tlsSess.sameSite === "Strict") && tlsSess.secure === true),
          tlsSess ? `httpOnly=${tlsSess.httpOnly} sameSite=${tlsSess.sameSite} secure=${tlsSess.secure}` : "missing",
        );
        await tlsPage.getByRole("button", { name: "Sign out" }).click().catch(() => {});
      } finally {
        await tlsCtx.close();
      }
    } else {
      check(results, "proxy.caddy_security_headers_skipped", true, `Caddy TLS not reachable at ${TLS_URL}`);
    }

    // Security response headers on API auth/me + OpenAPI docs disabled on :5173
    const headerCheck = await tab1.evaluate(async () => {
      const r = await fetch("/api/v1/auth/me", { credentials: "include" });
      return {
        status: r.status,
        nosniff: r.headers.get("x-content-type-options"),
        xfo: r.headers.get("x-frame-options"),
        ref: r.headers.get("referrer-policy"),
        csp: r.headers.get("content-security-policy") || "",
        perm: r.headers.get("permissions-policy") || "",
        cc: r.headers.get("cache-control") || "",
      };
    });
    check(
      results,
      "headers.fastapi_baseline_and_no_store",
      headerCheck.status === 200 &&
        headerCheck.nosniff === "nosniff" &&
        headerCheck.xfo === "DENY" &&
        headerCheck.ref === "no-referrer" &&
        headerCheck.csp.includes("script-src 'self'") &&
        headerCheck.perm.includes("camera=()") &&
        headerCheck.cc.toLowerCase().includes("no-store"),
      JSON.stringify(headerCheck),
    );

    const docsHttp = await tab1.evaluate(async () => {
      const out = [];
      for (const p of ["/docs", "/redoc", "/openapi.json"]) {
        const r = await fetch(p, { credentials: "include" });
        const ct = r.headers.get("content-type") || "";
        const txt = await r.text();
        out.push({ path: p, status: r.status, ct, isSwagger: /swagger|redoc|openapi/i.test(txt) && !txt.includes("ShelfSense — Store Operations Console") });
      }
      return out;
    });
    check(
      results,
      "recon.openapi_docs_404_on_http_5173",
      docsHttp.every((d) => !d.isSwagger && (d.status === 404 || d.ct.includes("text/html"))),
      JSON.stringify(docsHttp.map(({ path: p, status, isSwagger }) => ({ path: p, status, isSwagger }))),
    );

    // Two-tab logout revocation (including live preview & SSE stream cutoff)
    const demoCamId = await tab1.evaluate(async () => {
      const r = await fetch("/api/v1/cameras", { credentials: "include" });
      const data = await r.json();
      return data[0]?.id || "";
    });
    const nav1 = tab1.getByRole("navigation", { name: "Primary navigation" });
    await nav1.getByRole("button", { name: /^Shelves and alerts/i }).click();
    await tab1.waitForTimeout(400);
    const tab2 = await ctxA.newPage();
    await tab2.goto(BASE_URL, { waitUntil: "networkidle" });
    await tab2.getByRole("button", { name: "Sign out" }).click();
    await tab2.locator("#login-email").waitFor({ state: "visible", timeout: 10000 });
    await tab2.close();

    // Tab 1 interaction must now receive 401 on API, SSE, and live preview, and redirect to login
    const revokedStatuses = await tab1.evaluate(async (cid) => {
      const [me, sse, prev] = await Promise.all([
        fetch("/api/v1/auth/me", { credentials: "include" }).then((r) => r.status),
        fetch("/api/v1/alerts/stream", { credentials: "include" }).then((r) => r.status),
        cid ? fetch(`/api/v1/cameras/${cid}/preview.jpg`, { credentials: "include" }).then((r) => r.status) : 401,
      ]);
      return { me, sse, prev };
    }, demoCamId);
    await nav1.getByRole("button", { name: /^Overview/i }).click();
    await tab1.locator("#login-email").waitFor({ state: "visible", timeout: 10000 });
    check(
      results,
      "session.two_tab_logout_revokes_and_redirects",
      revokedStatuses.me === 401 && revokedStatuses.sse === 401 && revokedStatuses.prev === 401,
      JSON.stringify(revokedStatuses),
    );

    // Sign back in for Suites 2, 3, 4
    await loginUi(tab1, OWNER_EMAIL, OWNER_PASSWORD);

    // ------------------------------------------------------------------
    // SUITE 2: Stored XSS & CSV/DOM Injection E2E
    // ------------------------------------------------------------------
    const xssMarker = `XSS_${Date.now()}`;
    const storeId = await tab1.evaluate(async () => {
      const r = await fetch("/api/v1/stores/current", { credentials: "include" });
      const data = await r.json();
      return data.id;
    });
    const xssCsv = path.join(tempDir, "xss_sales.csv");
    fs.writeFileSync(
      xssCsv,
      [
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount",
        `2026-12-28T10:00:00Z,${storeId},TX-${xssMarker}-1,SKU-${xssMarker},"<script>window.__xss=1</script> Coffee","<img src=x onerror=""window.__xss=2""> Cat",1,5.00,0.00`,
      ].join("\n"),
      "utf8",
    );

    const nav = tab1.getByRole("navigation", { name: "Primary navigation" });
    await nav.getByRole("button", { name: /^Sales/i }).click();
    await tab1.locator('input[type="file"]').setInputFiles(xssCsv);
    await tab1.getByRole("button", { name: "Validate (dry run)" }).click();
    await tab1.locator(".dry-run-box").waitFor({ state: "visible", timeout: 10000 });

    // Create temporary camera & zone with HTML/SVG payloads, then clean up in finally
    const xssCamResp = await tab1.evaluate(async (marker) => {
      const r = await fetch("/api/v1/cameras", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: `<svg onload="window.__xss=3">${marker}</svg>`,
          source_type: "file",
          source_ref: "xss_probe.mp4",
        }),
      });
      return { status: r.status, body: await r.json() };
    }, xssMarker);
    if (xssCamResp.status === 201) {
      createdCamId = xssCamResp.body.id;
      await tab1.evaluate(
        async ({ camId, marker }) => {
          await fetch("/api/v1/zones", {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              camera_id: camId,
              name: `<img src=x onerror="window.__xss=4">${marker}`,
              zone_type: "aisle",
              polygon_norm: [
                [0.1, 0.1],
                [0.4, 0.1],
                [0.4, 0.4],
                [0.1, 0.4],
              ],
            }),
          });
        },
        { camId: createdCamId, marker: xssMarker },
      );
    }

    // Visit every dashboard tab and verify zero script execution / dialogs
    for (const label of NAV_LABELS) {
      await nav.getByRole("button", { name: new RegExp(label, "i") }).click();
      await tab1.waitForTimeout(350);
    }
    const xssVal = await tab1.evaluate(() => window.__xss);
    const cspViolations = await tab1.evaluate(() => window.__cspViolations || []);
    const camRenderedAsText = await tab1.evaluate(async () => {
      const html = document.body.innerHTML;
      return !html.includes('<svg onload="window.__xss=3">');
    });
    check(
      results,
      "xss.stored_payloads_inert_across_all_7_pages",
      xssVal === undefined && xssDialogs.length === 0 && xssConsoleErrors.length === 0 && camRenderedAsText,
      `window.__xss=${String(xssVal)} dialogs=${xssDialogs.length} consoleErrors=${xssConsoleErrors.length} camCreated=${Boolean(createdCamId)}`,
    );
    check(
      results,
      "csp.zero_violations_across_all_7_pages",
      cspViolations.length === 0,
      `cspViolations=${cspViolations.length}${cspViolations.length ? ` sample=${cspViolations.slice(0, 3).join(" | ")}` : ""}`,
    );

    // Suite 13: Owner audit-logs read & staff/cross-tenant isolation
    const ownerAudit = await tab1.evaluate(async () => {
      const r = await fetch("/api/v1/settings/audit-logs?limit=50", { credentials: "include" });
      return { status: r.status, body: await r.json().catch(() => ({})) };
    });
    const auditTypes = new Set((ownerAudit.body?.items || []).map((i) => i.event_type));
    check(
      results,
      "audit.owner_reads_events",
      ownerAudit.status === 200 && auditTypes.has("auth.login_success"),
      `status=${ownerAudit.status} total=${ownerAudit.body?.total ?? 0}`,
    );

    // Mass assignment probe from browser session
    const massAssign = await tab1.evaluate(async () => {
      const r = await fetch("/api/v1/settings", {
        method: "PATCH",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_demo: false, id: "00000000-0000-0000-0000-000000000001" }),
      });
      return r.status;
    });
    check(results, "api.mass_assignment_rejected_422", massAssign === 422, `status=${massAssign}`);

    // ------------------------------------------------------------------
    // SUITE 3: Cross-Tenant Browser & Media E2E Isolation
    // ------------------------------------------------------------------
    const storeAResources = await tab1.evaluate(async () => {
      const [cams, alerts, live, promos] = await Promise.all([
        fetch("/api/v1/cameras", { credentials: "include" }).then((r) => r.json()),
        fetch("/api/v1/alerts", { credentials: "include" }).then((r) => r.json()),
        fetch("/api/v1/cameras/live-status", { credentials: "include" }).then((r) => r.json()),
        fetch("/api/v1/promotions/suggestions", { credentials: "include" }).then((r) => r.json()),
      ]);
      const camId = cams[0]?.id || null;
      let snapshotUrl = live.find((c) => c.last_snapshot_url)?.last_snapshot_url || null;
      if (!snapshotUrl && camId) {
        const snapResp = await fetch(`/api/v1/cameras/${camId}/snapshot`, {
          method: "POST",
          credentials: "include",
        });
        if (snapResp.ok) {
          const snapBody = await snapResp.json();
          snapshotUrl = snapBody.snapshot_url || null;
        }
      }
      return {
        camId,
        snapshotUrl,
        alertId: alerts[0]?.id || null,
        alertCropUrl: alerts.find((a) => a.blurred_snapshot_url)?.blurred_snapshot_url || null,
        promoId: promos[0]?.id || null,
      };
    });

    ctxB = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    const pageB = await ctxB.newPage();
    await pageB.goto(BASE_URL, { waitUntil: "networkidle" });
    let sandboxAvailable = false;
    try {
      await loginUi(pageB, SANDBOX_EMAIL, SANDBOX_PASSWORD);
      sandboxAvailable = true;
    } catch {
      sandboxAvailable = false;
    }

    if (sandboxAvailable) {
      const probeUrls = [
        storeAResources.camId ? `/api/v1/cameras/${storeAResources.camId}` : null,
        storeAResources.camId ? `/api/v1/cameras/${storeAResources.camId}/preview.jpg` : null,
        storeAResources.camId ? `/api/v1/cameras/${storeAResources.camId}/live.mjpeg` : null,
        storeAResources.snapshotUrl,
        storeAResources.alertCropUrl,
      ].filter(Boolean);

      const tenantCodes = [];
      for (const u of probeUrls) {
        const st = await pageB.evaluate(async (url) => {
          const r = await fetch(url, { credentials: "include" });
          return r.status;
        }, u);
        tenantCodes.push({ url: u, status: st });
      }
      if (storeAResources.alertId) {
        const st = await pageB.evaluate(async (aid) => {
          const r = await fetch(`/api/v1/alerts/${aid}`, {
            method: "PATCH",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: "acknowledge" }),
          });
          return r.status;
        }, storeAResources.alertId);
        tenantCodes.push({ url: `PATCH /api/v1/alerts/${storeAResources.alertId}`, status: st });
      }
      // Verify Store B owner sees zero Store A audit log entries
      const storeBAudit = await pageB.evaluate(async (sidA) => {
        const r = await fetch("/api/v1/settings/audit-logs?limit=100", { credentials: "include" });
        const body = await r.json().catch(() => ({ items: [] }));
        const leaked = (body.items || []).filter((i) => i.store_id === sidA).length;
        return { status: r.status, leaked };
      }, storeId);
      const allBlocked = tenantCodes.every((t) => t.status === 403 || t.status === 404) && storeBAudit.status === 200 && storeBAudit.leaked === 0;
      check(results, "tenant.cross_store_browser_and_media_blocked", allBlocked, `${JSON.stringify(tenantCodes)} auditLeaked=${storeBAudit.leaked}`);
    } else {
      check(results, "tenant.cross_store_skipped_no_sandbox_account", true, "sandbox@shelfsense.local not seeded");
    }

    // ------------------------------------------------------------------
    // SUITE 4: Cross-Site CSRF Probe (Origin: https://attacker.invalid)
    // ------------------------------------------------------------------
    const cookieHdr = await cookieHeaderForContext(ctxA, BASE_URL);
    const csrfTargets = [
      { method: "PATCH", path: "/api/v1/settings", body: JSON.stringify({ name: "CSRF Hijack" }) },
      { method: "POST", path: "/api/v1/auth/logout", body: null },
    ];
    if (storeAResources.promoId) {
      csrfTargets.push({
        method: "PATCH",
        path: `/api/v1/promotions/suggestions/${storeAResources.promoId}`,
        body: JSON.stringify({ action: "approve" }),
      });
    }
    const csrfStatuses = [];
    for (const t of csrfTargets) {
      const resp = await fetch(`${BASE_URL}${t.path}`, {
        method: t.method,
        headers: {
          Cookie: cookieHdr,
          Origin: "https://attacker.invalid",
          ...(t.body ? { "Content-Type": "application/json" } : {}),
        },
        body: t.body || undefined,
      });
      csrfStatuses.push({ target: `${t.method} ${t.path}`, status: resp.status });
    }
    const stillLoggedIn = await tab1.evaluate(async () => (await fetch("/api/v1/auth/me", { credentials: "include" })).status);
    check(
      results,
      "csrf.cross_origin_mutations_blocked_403",
      csrfStatuses.every((x) => x.status === 403) && stillLoggedIn === 200,
      `statuses=${JSON.stringify(csrfStatuses)} stillLoggedIn=${stillLoggedIn}`,
    );
  } finally {
    // Cleanup temporary XSS camera (cascades its zone)
    if (ctxA && createdCamId) {
      try {
        const p = ctxA.pages()[0];
        if (p) {
          await p.evaluate(async (cid) => {
            await fetch(`/api/v1/cameras/${cid}`, { method: "DELETE", credentials: "include" });
          }, createdCamId);
        }
      } catch {
        // Ignore cleanup failure
      }
    }
    if (ctxA) await ctxA.close();
    if (ctxB) await ctxB.close();
    await browser.close();
    fs.rmSync(tempDir, { recursive: true, force: true });
  }

  const failed = results.filter((r) => !r.ok);
  const report = {
    passed: failed.length === 0,
    url: BASE_URL,
    duration_ms: Date.now() - startedAt,
    checks_total: results.length,
    checks_failed: failed.length,
    results,
  };
  fs.mkdirSync(path.dirname(REPORT_PATH), { recursive: true });
  fs.writeFileSync(REPORT_PATH, JSON.stringify(report, null, 2), "utf8");
  console.log(`\n=== Security E2E Scorecard: ${failed.length === 0 ? "PASS" : "FAIL"} (${results.length - failed.length}/${results.length}) ===`);
  console.log(`Report written: ${REPORT_PATH}`);
  if (failed.length > 0) {
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error("Security E2E suite crashed:", err);
  process.exit(1);
});

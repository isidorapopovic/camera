#!/usr/bin/env node
import { execFileSync } from "node:child_process";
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
const DEMO_EMAIL = process.env.DEMO_SEED_OWNER_EMAIL || dotenv.DEMO_SEED_OWNER_EMAIL || "owner@demo.shelfsense.local";
const DEMO_PASSWORD = process.env.DEMO_SEED_OWNER_PASSWORD || dotenv.DEMO_SEED_OWNER_PASSWORD || "";
const SANDBOX_EMAIL = process.env.PILOT_SANDBOX_OWNER_EMAIL || "sandbox@shelfsense.local";
const SANDBOX_PASSWORD =
  process.env.PILOT_SANDBOX_OWNER_PASSWORD || dotenv.PILOT_SANDBOX_OWNER_PASSWORD || "SandboxOwner!2026";
const BROWSER_CHANNEL = process.env.PLAYWRIGHT_CHANNEL || "msedge";

if (!DEMO_PASSWORD) {
  console.error("Missing DEMO_SEED_OWNER_PASSWORD in environment or .env");
  process.exit(1);
}

const outDir = path.join(repoRoot, "recordings");
const tempVideoDir = path.join(outDir, ".tmp_video");
fs.mkdirSync(tempVideoDir, { recursive: true });
for (const f of fs.readdirSync(tempVideoDir)) {
  fs.rmSync(path.join(tempVideoDir, f), { force: true });
}

const finalWebm = path.join(outDir, "shelfsense-mvp-walkthrough.webm");
const finalMp4 = path.join(outDir, "shelfsense-mvp-walkthrough.mp4");
const tempCsv = path.join(os.tmpdir(), "shelfsense_demo_dry_run.csv");

async function smoothScroll(page, targetY, steps = 8, delayMs = 90) {
  await page.evaluate(
    async ({ y, s, d }) => {
      const start = window.scrollY;
      for (let i = 1; i <= s; i++) {
        window.scrollTo(0, start + ((y - start) * i) / s);
        await new Promise((r) => setTimeout(r, d));
      }
    },
    { y: targetY, s: steps, d: delayMs },
  );
}

async function signIn(page, email, password) {
  await page.locator("#login-email").fill(email);
  await page.locator("#login-password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("navigation", { name: "Primary navigation" }).waitFor({ state: "visible", timeout: 15000 });
}

async function clickNav(page, label) {
  await page.getByRole("navigation", { name: "Primary navigation" }).getByRole("button", { name: new RegExp(label, "i") }).click();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(700);
}

async function main() {
  const browser = await playwright.chromium.launch({
    channel: BROWSER_CHANNEL,
    headless: true,
    args: ["--disable-gpu-sandbox", "--use-gl=angle", "--use-angle=swiftshader"],
  });

  let videoPath = null;
  try {
    const context = await browser.newContext({
      viewport: { width: 1280, height: 720 },
      recordVideo: {
        dir: tempVideoDir,
        size: { width: 1280, height: 720 },
      },
    });
    const page = await context.newPage();
    const video = page.video();

    // 1. Open login & sign into SYNTHETIC DEMO MODE store
    console.log("[1/8] Opening login page & signing in as Demo Owner...");
    await page.goto(BASE_URL, { waitUntil: "networkidle" });
    await page.waitForTimeout(1200);
    await signIn(page, DEMO_EMAIL, DEMO_PASSWORD);
    await page.waitForTimeout(1800);

    // 2. Overview — SYNTHETIC DEMO SIMULATION live camera wall, timezone badge & hatched Unknown gap bars
    console.log("[2/8] Touring Overview (synthetic live camera feed, timezone badge & Unknown gaps)...");
    await page.locator(".live-wall-panel").waitFor({ state: "visible", timeout: 10000 });
    await page.waitForTimeout(2600);
    const maxScrollOverview = await page.evaluate(() => Math.min(540, document.body.scrollHeight - window.innerHeight));
    await smoothScroll(page, Math.max(0, maxScrollOverview));
    await page.waitForTimeout(2200);

    // 3. Zones — spatial heatmap & dwell table
    console.log("[3/8] Touring Zones (spatial stop heatmap)...");
    await clickNav(page, "^Zones");
    await page.locator(".heatmap-svg, .data-table").first().waitFor({ state: "visible", timeout: 10000 });
    await page.waitForTimeout(1800);
    await smoothScroll(page, 280);
    await page.waitForTimeout(1800);

    // 4. Sales — non-conversion disclaimer & live CSV dry-run validation
    console.log("[4/8] Touring Sales (CSV dry-run validation)...");
    await clickNav(page, "^Sales");
    await page.locator(".disclaimer-banner").waitFor({ state: "visible", timeout: 10000 });
    await page.waitForTimeout(1400);

    const demoStoreId = await page.evaluate(async () => {
      const resp = await fetch("/api/v1/stores/current", { credentials: "include" });
      if (!resp.ok) return "";
      const data = await resp.json();
      return data.id || "";
    });
    fs.writeFileSync(
      tempCsv,
      [
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount",
        `2026-12-28T12:15:00Z,${demoStoreId},TX-DRYRUN-1,SKU-COF-01,Premium Coffee 250g,Coffee,2,8.50,0.00`,
        `2026-12-28T12:20:00Z,${demoStoreId},TX-DRYRUN-2,SKU-COF-01,Premium Coffee 250g,Coffee,bad_qty,8.50,0.00`,
      ].join("\n"),
      "utf8",
    );
    await page.locator('input[type="file"]').setInputFiles(tempCsv);
    await page.waitForTimeout(500);
    await page.getByRole("button", { name: "Validate (dry run)" }).click();
    await page.locator(".dry-run-box").waitFor({ state: "visible", timeout: 10000 });
    await smoothScroll(page, 220);
    await page.waitForTimeout(2600);

    // 5. Promotions — Party Snacks stockout suppression vs. Premium Coffee
    console.log("[5/8] Touring Promotions (explainable rules)...");
    await clickNav(page, "^Promotions");
    await page.waitForTimeout(1200);
    let promoCards = await page.locator(".promo-card").count();
    if (promoCards === 0) {
      await page.getByRole("button", { name: "All", exact: true }).click();
      await page.waitForTimeout(1200);
      promoCards = await page.locator(".promo-card").count();
    }
    if (promoCards === 0) {
      const genBtn = page.getByRole("button", { name: /Generate suggestions/i });
      if (await genBtn.isVisible().catch(() => false)) {
        await genBtn.click();
        await page.locator(".promo-card").first().waitFor({ state: "visible", timeout: 15000 }).catch(() => {});
      }
    }
    await page.waitForTimeout(2000);
    const snacksCard = page.locator(".promo-card", { hasText: /Party Snacks/i }).first();
    if (await snacksCard.isVisible().catch(() => false)) {
      await snacksCard.scrollIntoViewIfNeeded();
      await page.waitForTimeout(1800);
    }
    const coffeeCard = page.locator(".promo-card", { hasText: /Premium Coffee/i }).first();
    if (await coffeeCard.isVisible().catch(() => false)) {
      await coffeeCard.scrollIntoViewIfNeeded();
      await page.waitForTimeout(2200);
    } else {
      await smoothScroll(page, 420);
      await page.waitForTimeout(2000);
    }

    // 6. Settings — Shopper Privacy Notice legal banner
    console.log("[6/8] Touring Settings (Shopper Privacy Notice legal banner)...");
    await clickNav(page, "^Settings");
    await page.locator(".notice-banner").waitFor({ state: "visible", timeout: 10000 });
    await page.waitForTimeout(1000);
    await page.locator(".notice-panel").scrollIntoViewIfNeeded();
    await page.waitForTimeout(2500);

    // 7. Sign out & sign into Pilot Sandbox Store (is_demo = false)
    console.log("[7/9] Signing out & logging into Pilot Sandbox Store...");
    await page.getByRole("button", { name: "Sign out" }).click();
    await page.locator("#login-email").waitFor({ state: "visible", timeout: 10000 });
    await page.waitForTimeout(900);
    await signIn(page, SANDBOX_EMAIL, SANDBOX_PASSWORD);

    // Overview — LIVE blurred supermarket video stream + Live Inspector Modal + HUD toggle
    console.log("[8/9] Showcasing LIVE blurred supermarket stream & Inspector Modal on Overview...");
    await page.locator(".live-wall-panel").waitFor({ state: "visible", timeout: 10000 });
    await page.locator(".badge-live").first().waitFor({ state: "visible", timeout: 15000 }).catch(() => {
      console.warn("WARNING: LIVE badge did not appear within 15s on Sandbox Overview.");
    });
    await page.waitForTimeout(3200);
    const expandBtn = page.getByRole("button", { name: /Inspect/i }).first();
    if (await expandBtn.isVisible().catch(() => false)) {
      await expandBtn.click();
      await page.getByRole("dialog", { name: /Live camera inspector/i }).waitFor({ state: "visible", timeout: 10000 });
      await page.waitForTimeout(2800);
      const hudToggle = page.getByRole("dialog", { name: /Live camera inspector/i }).getByRole("button", { name: /HUD overlays: ON/i });
      if (await hudToggle.isVisible().catch(() => false)) {
        await hudToggle.click();
        await page.waitForTimeout(1800);
        await page.getByRole("dialog", { name: /Live camera inspector/i }).getByRole("button", { name: /HUD overlays: OFF/i }).click();
        await page.waitForTimeout(1800);
      }
      await page.getByRole("dialog", { name: /Live camera inspector/i }).getByRole("button", { name: "Close" }).click();
      await page.waitForTimeout(700);
    }

    // Cameras and setup — person-blurred real video snapshot + [0..1] zones
    await clickNav(page, "^Cameras and setup");
    const realCamBtn = page.locator(".camera-item", { hasText: /store-aisle-detection/i }).first();
    if (await realCamBtn.isVisible().catch(() => false)) {
      await realCamBtn.click();
      await page.waitForTimeout(700);
    }
    const captureBtn = page.getByRole("button", { name: "Capture frame" });
    if (await captureBtn.isVisible().catch(() => false)) {
      await captureBtn.click();
      await page.locator(".snapshot-meta").waitFor({ state: "visible", timeout: 15000 }).catch(() => {});
    }
    await page.waitForTimeout(2000);
    await smoothScroll(page, 180);
    await page.waitForTimeout(1200);

    // 9. Shelves and alerts — live shelf_empty alert + blurred verification crop modal
    console.log("[9/9] Touring Shelves and alerts (blurred alert verification crop)...");
    await clickNav(page, "^Shelves and alerts");
    await page.locator(".shelf-card, .alert-row").first().waitFor({ state: "visible", timeout: 10000 });
    await page.waitForTimeout(2000);
    const cropBtn = page.getByRole("button", { name: /View blurred crop/i }).first();
    if (await cropBtn.isVisible().catch(() => false)) {
      await cropBtn.click();
      await page.locator(".modal-card img").waitFor({ state: "visible", timeout: 10000 });
      await page.waitForTimeout(2800);
      await page.getByRole("button", { name: "Close" }).click();
      await page.waitForTimeout(900);
    } else {
      console.warn("WARNING: No 'View blurred crop' button visible on Shelves and alerts.");
      await page.waitForTimeout(1500);
    }

    await context.close();
    videoPath = await video.path();
  } finally {
    await browser.close();
    if (fs.existsSync(tempCsv)) {
      fs.rmSync(tempCsv, { force: true });
    }
  }

  if (!videoPath || !fs.existsSync(videoPath)) {
    throw new Error("Playwright did not produce a video file.");
  }

  fs.mkdirSync(outDir, { recursive: true });
  fs.rmSync(finalWebm, { force: true });
  fs.renameSync(videoPath, finalWebm);
  fs.rmSync(tempVideoDir, { recursive: true, force: true });

  const webmStat = fs.statSync(finalWebm);
  console.log(`Saved WebM: ${finalWebm} (${webmStat.size} bytes / ${(webmStat.size / 1048576).toFixed(2)} MB)`);

  // Convert to MP4 if ffmpeg is available
  let hasFfmpeg = false;
  try {
    execFileSync("ffmpeg", ["-version"], { stdio: "ignore" });
    hasFfmpeg = true;
  } catch {
    hasFfmpeg = false;
  }

  if (hasFfmpeg) {
    execFileSync(
      "ffmpeg",
      [
        "-y",
        "-i",
        finalWebm,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        finalMp4,
      ],
      { stdio: "inherit" },
    );
    const mp4Stat = fs.statSync(finalMp4);
    console.log(`Saved MP4:  ${finalMp4} (${mp4Stat.size} bytes / ${(mp4Stat.size / 1048576).toFixed(2)} MB)`);
  }

  try {
    const probeTarget = fs.existsSync(finalMp4) ? finalMp4 : finalWebm;
    const probe = execFileSync(
      "ffprobe",
      [
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,codec_name,duration",
        "-show_entries",
        "format=duration,size",
        "-of",
        "default=noprint_wrappers=1",
        probeTarget,
      ],
      { encoding: "utf8" },
    );
    console.log("--- FFPROBE ---\n" + probe.trim());
  } catch {
    // ffprobe optional
  }
}

main().catch((err) => {
  console.error("Walkthrough recording failed:", err);
  process.exit(1);
});

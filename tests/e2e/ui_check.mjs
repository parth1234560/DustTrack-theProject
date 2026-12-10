// Browser-level UI check for the running Docker Compose stack.
// Drives headless Chrome/Edge via the DevTools protocol (no npm installs):
//   inspector login -> select road -> upload photo -> AI result
//   supervisor login -> dashboard -> open inspection -> confirm severity
// Fails on any uncaught JS exception or console error. Saves screenshots.
//
//   node tests/e2e/ui_check.mjs            (CHROME_PATH=... to pick a browser)
//
// Uses a throwaway browser profile in the OS temp dir.

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { deflateSync } from "node:zlib";

const BASE = process.env.DUSTTRACK_URL || "http://localhost:8080";
const SHOTS = resolve(process.env.SCREENSHOT_DIR || "docs/screenshots");
const INSPECTOR_PW = process.env.DEMO_INSPECTOR_PASSWORD || "inspector-demo";
const SUPERVISOR_PW = process.env.DEMO_SUPERVISOR_PASSWORD || "supervisor-demo";
const CANDIDATES = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
].filter(Boolean);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const errors = [];
let passed = 0;
function ok(name) {
  passed += 1;
  console.log(`  [PASS] ${name}`);
}

// ---------- tiny PNG generator (dusty road-like texture) ----------
function crc32(buf) {
  let c, crc = 0xffffffff;
  for (const b of buf) {
    c = (crc ^ b) & 0xff;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crc = (crc >>> 8) ^ c;
  }
  return (crc ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type), data]);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
}
function makePng(w = 320, h = 200) {
  const raw = Buffer.alloc((w * 3 + 1) * h);
  let seed = 42;
  for (let y = 0; y < h; y++) {
    raw[y * (w * 3 + 1)] = 0;
    for (let x = 0; x < w; x++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      const road = y > h * 0.35;
      const base = road ? 120 + (seed % 50) : 170 + (seed % 40);
      const i = y * (w * 3 + 1) + 1 + x * 3;
      raw[i] = base; raw[i + 1] = base - (road ? 14 : -10); raw[i + 2] = base - (road ? 38 : -40);
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}

// ---------- minimal CDP client ----------
async function connect(port) {
  for (let i = 0; i < 50; i++) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = targets.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch { /* browser still starting */ }
    await sleep(200);
  }
  throw new Error("Browser did not expose a debuggable page");
}

function cdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pending = new Map();
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve: res, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? reject(new Error(msg.error.message)) : res(msg.result);
    } else if (msg.method === "Runtime.exceptionThrown") {
      errors.push(msg.params.exceptionDetails?.exception?.description || msg.params.exceptionDetails?.text);
    } else if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
      errors.push(msg.params.args.map((a) => a.value ?? a.description).join(" "));
    }
  };
  const ready = new Promise((r) => (ws.onopen = r));
  const send = (method, params = {}) =>
    new Promise((res, reject) => {
      const msgId = ++id;
      pending.set(msgId, { resolve: res, reject });
      ws.send(JSON.stringify({ id: msgId, method, params }));
    });
  return { ready, send, close: () => ws.close() };
}

async function main() {
  const browser = CANDIDATES.find((p) => existsSync(p));
  if (!browser) throw new Error("No Chrome/Edge found; set CHROME_PATH");
  mkdirSync(SHOTS, { recursive: true });
  const profile = mkdtempSync(join(tmpdir(), "dusttrack-ui-"));
  const photo = join(profile, "road-photo.png");
  writeFileSync(photo, makePng());
  const port = 9300 + Math.floor(Math.random() * 500);
  const proc = spawn(browser, [
    "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    "--no-first-run", "--no-default-browser-check", "--disable-extensions", "about:blank"
  ], { stdio: "ignore" });

  const client = cdp(await connect(port));
  await client.ready;
  const { send } = client;
  await send("Runtime.enable");
  await send("Page.enable");
  await send("DOM.enable");

  const evaluate = async (expression) => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || "evaluate failed");
    return r.result.value;
  };
  const waitFor = async (expression, label, timeout = 30000) => {
    const start = Date.now();
    while (Date.now() - start < timeout) {
      if (await evaluate(`Boolean(${expression})`)) return;
      await sleep(250);
    }
    throw new Error(`Timed out waiting for: ${label}`);
  };
  const hasText = (text) => `document.body.textContent.includes(${JSON.stringify(text)})`;
  const viewport = (width, height, mobile = false) =>
    send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
  const shot = async (name) => {
    const { data } = await send("Page.captureScreenshot", { format: "png" });
    writeFileSync(join(SHOTS, name), Buffer.from(data, "base64"));
  };
  const helpers = `
    window.__set = (sel, v) => { const el = document.querySelector(sel);
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
      el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })); };
    window.__click = (sel, text) => { const el = [...document.querySelectorAll(sel)].find(e => !text || e.innerText.includes(text));
      if (!el) throw new Error('no element ' + sel + ' ' + (text||'')); el.click(); return true; };`;
  const login = async (user, pw) => {
    await send("Page.navigate", { url: BASE });
    await waitFor(`document.querySelector('input[autocomplete=username]')`, "login form");
    await evaluate(helpers);
    await evaluate(`__set('input[autocomplete=username]', ${JSON.stringify(user)}); __set('input[type=password]', ${JSON.stringify(pw)}); __click('button.btn-primary')`);
  };

  try {
    await viewport(1366, 900);
    await send("Page.navigate", { url: BASE });
    await waitFor(`document.querySelector('.login-card')`, "login page");
    ok("login page renders");
    await shot("01-login.png");

    await login("inspector1", INSPECTOR_PW);
    await waitFor(hasText("Inspector workspace"), "inspector dashboard");
    await waitFor(`document.querySelectorAll('.segment-item').length >= 3`, "segment list");
    ok("inspector dashboard lists road segments");
    await evaluate(helpers);
    await evaluate(`__click('.segment-item', 'Bawana Road')`);
    await waitFor(`document.querySelector('input[type=file]')`, "submission form");

    const { root } = await send("DOM.getDocument", { depth: -1, pierce: true });
    const { nodeId } = await send("DOM.querySelector", { nodeId: root.nodeId, selector: "input[type=file]" });
    await send("DOM.setFileInputFiles", { nodeId, files: [photo] });
    await waitFor(`document.querySelector('.dropzone img')`, "photo preview");
    await evaluate(`__set('textarea', 'UI check: dust along the shoulder'); __set('.form-row select', '2')`);
    await evaluate(`__click('button.btn-primary', 'Submit inspection')`);
    await waitFor(`${hasText("Cleaning priority")} || ${hasText("AI assessment failed")}`, "AI result", 300000); // CPU inference via Ollama
    if (!(await evaluate(hasText("Cleaning priority")))) throw new Error("Inspection did not complete in the UI");
    ok("inspector uploads photo and sees AI assessment + priority");
    if (await evaluate(`${hasText("SIMULATED")}`)) throw new Error("A simulated result was shown");
    if (!(await evaluate(hasText("Qwen2.5-VL")))) throw new Error("Model badge (Qwen2.5-VL) not shown");
    ok("result is labelled as the real Qwen2.5-VL model, not simulated");
    await shot("02-inspector-result.png");

    await viewport(390, 844, true);
    await sleep(300);
    await shot("03-inspector-mobile.png");
    ok("mobile layout renders");
    await viewport(1366, 900);

    await evaluate(`__click('button', 'Sign out')`);
    await login("supervisor1", SUPERVISOR_PW);
    await waitFor(hasText("Supervisor dashboard"), "supervisor dashboard");
    await waitFor(`document.querySelector('.stats-grid') && document.querySelectorAll('.table tbody tr').length > 0`, "stats + table");
    ok("supervisor dashboard shows statistics and inspection history");
    await shot("04-supervisor-dashboard.png");

    await evaluate(helpers);
    await evaluate(`__click('.seg-control label', 'High')`);
    await sleep(800);
    const highOnly = await evaluate(`[...document.querySelectorAll('.table tbody tr .badge')].every(b => b.innerText === 'High')`);
    if (!highOnly) throw new Error("Severity filter shows non-HIGH rows");
    ok("severity filter works");
    await evaluate(`__click('.seg-control label', 'All severities')`);
    await sleep(800);

    await evaluate(`document.querySelector('.table tbody tr').click()`);
    await waitFor(`document.querySelector('.modal .detail-img') && ${hasText("Observations")}`, "inspection detail with image");
    ok("supervisor opens inspection with photo, observations and priority breakdown");
    await shot("05-inspection-detail.png");
    await evaluate(`__click('.review-form button', '')`);
    await waitFor(hasText("Supervisor review:"), "review saved");
    ok("supervisor confirms severity (review persisted)");
    await shot("06-reviewed.png");

    if (errors.length) throw new Error(`Browser console errors:\n${errors.join("\n")}`);
    ok("no JavaScript errors in the browser console");
    console.log(`\nAll ${passed} UI checks passed. Screenshots: ${SHOTS}`);
  } catch (err) {
    await shot("failure.png").catch(() => {});
    const text = await evaluate("document.body.innerText.slice(0, 1500)").catch(() => "");
    console.error(`--- page text at failure ---\n${text}\n--- console errors ---\n${errors.join("\n")}`);
    throw err;
  } finally {
    client.close();
    proc.kill();
    await sleep(500);
    try { rmSync(profile, { recursive: true, force: true }); } catch { /* browser may still hold files */ }
  }
}

main().catch((err) => {
  console.error(`  [FAIL] ${err.message}`);
  process.exit(1);
});

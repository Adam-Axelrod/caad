// The PC service end to end (service/): the built app from it, a workspace folder on disk, the native kernel, agents.
// Needs service/.venv (service/setup.sh) and the built app (npm run build); skipped without them.
import { after, test } from "node:test";
import { execFile, spawn } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { check } from "../common.mjs";
import { sleep, steps } from "../ui/env.mjs";

const APP = fileURLToPath(new URL("../../", import.meta.url));
const PYTHON = process.env.CAAD_PYTHON ?? join(APP, "service/.venv/bin/python");
const missing = !existsSync(PYTHON) ? "service/.venv isn't there (service/setup.sh)" : !existsSync(join(APP, "dist/index.html")) ? "the app isn't built (npm run build)" : null;
if (missing) test("the PC service", { skip: missing }, () => {});
else {
  const dir = mkdtempSync(join(tmpdir(), "caad-service-test-"));
  const ws = join(dir, "models"), project = join(ws, "caad-examples"), outside = join(dir, "outside");
  mkdirSync(join(dir, "config")); mkdirSync(outside); writeFileSync(join(outside, "secret.py"), "x = 1\n");
  cpSync(join(APP, "../examples/caad-examples"), project, { recursive: true });
  symlinkSync(outside, join(ws, "link"));
  const port = await new Promise((resolve) => { const s = createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => resolve(p)); }); });
  writeFileSync(join(dir, "config/config.json"), JSON.stringify({ workspace: ws, port, interfaces: [], autocommit: false }));
  const env = { ...process.env, CAAD_CONFIG: join(dir, "config") };
  const server = spawn(process.execPath, ["--no-warnings", join(APP, "service/server.mjs")], { env, stdio: ["ignore", "pipe", "inherit"] });
  const url = `http://127.0.0.1:${port}/`;
  await new Promise((resolve, reject) => { server.stdout.on("data", (d) => /CAAD on/.test(d) && resolve()); server.once("exit", () => reject(new Error("the service stopped"))); });
  const token = readFileSync(join(dir, "config/token"), "utf8").trim();
  const api = (method, call, { body, headers = {} } = {}) => fetch(`${url}api/${call}`, { method, body, headers: { authorization: `Bearer ${token}`, ...headers } });
  const cli = (...args) => new Promise((resolve) => execFile(PYTHON, [join(APP, "service/cli.py"), ...args], { env }, (e, out, err) => resolve({ code: e?.code ?? 0, out: out + err })));

  const browser = await puppeteer.launch({ executablePath: process.env.CHROME ?? "/usr/bin/chromium", defaultViewport: { width: 1400, height: 850 },
    args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", ...(process.env.CI ? ["--no-sandbox"] : [])] });
  const page = await browser.newPage();
  const app = { name: "service", page, pageErrors: [], async shot(file) { if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, file) }).catch(() => {}); } };
  page.on("pageerror", (e) => app.pageErrors.push(e.message));
  after(async () => { await browser.close().catch(() => {}); server.kill(); rmSync(dir, { recursive: true, force: true }); });

  const step = steps(app);
  const bracket = join(project, "designs/bracket.py");
  const file = () => readFileSync(bracket, "utf8");
  const size = (axis, mm) => page.waitForFunction((i, v) => { const b = window.caad?.state.result?.summary?.bbox; return b && !window.caad.state.result.preview && Math.abs(b[i + 3] - b[i] - v) < 1e-6; }, { timeout: 10_000 }, axis, mm);
  const text = () => page.evaluate(() => window.caad.editor.text);

  step("nothing without the token, nor from another site, nor outside the workspace", async () => {
    check((await fetch(url)).status === 401, "the page");
    check((await fetch(`${url}api/scan`)).status === 401, "the files");
    check((await fetch(`${url}?token=wrong`)).status === 401, "a wrong token");
    check((await api("GET", "scan", { headers: { origin: "https://evil.example" } })).status === 401, "another site's page");
    for (const p of ["../outside/secret.py", "link/secret.py", ".git/config", "/etc/passwd", "caad-examples/../../outside/secret.py", ""]) {
      const r = await api("GET", `file?path=${encodeURIComponent(p)}`);
      check(r.status === 400, `${p || "(empty)"} is refused`, r.status);
      check((await api("PUT", `file?path=${encodeURIComponent(p)}`, { body: "x" })).status === 400, `writing ${p || "(empty)"} is refused`);
    }
    check((await fetch(`${url}..%2f..%2fpackage.json`, { headers: { authorization: `Bearer ${token}` } })).status === 404, "only the built app's files");
  });

  step("the access link opens the app on the PC's folder, built by its own build123d", async () => {
    await page.goto(`${url}?token=${token}`);
    check(page.url() === url, "the token doesn't stay in the address", page.url());
    await size(0, 60);
    check(await page.evaluate(() => window.caad.state.path) === "caad-examples/designs/bracket.py", "the first design is open");
    check(await page.$("#timeline .feature") !== null, "with its timeline");
    await app.shot("service-1-open.png");
  });

  step("a feature edited in its dialog changes just that text in the file on disk", async () => {
    const before = file();
    await (await page.$$("#timeline .feature"))[5].click({ count: 2 });
    const input = await page.waitForSelector('#feature-panel:not([hidden]) [data-field="radius"] input', { timeout: 10_000 });
    await input.click({ count: 3 });
    await input.type("3");
    await page.click("#feature-panel .primary");
    await page.waitForSelector("#feature-panel[hidden]");
    for (let i = 0; i < 50 && file() === before; i++) await sleep(100);
    check(file() === before.replace("radius=5", "radius=3"), "radius=3, nothing else", file());
  });

  step("a constrained sketch: drawn, solved, extruded, on disk", async () => {
    const plate = join(project, "designs/plate.py");
    await page.evaluate(async () => { await window.caad.openPart("caad-examples/designs/plate.py"); await window.caad.startSketch("Plane.XY", "Top (XY)"); });
    await page.waitForFunction(() => window.caad.sketcher.active, { timeout: 10_000 });
    await page.evaluate(() => window.caad.sketcher.act([{ op: "add", kind: "rectangle", args: [[0, 0], [10, 8]] }]));
    await page.waitForFunction(() => /4 degrees of freedom/.test(document.getElementById("sketch-panel").textContent), { timeout: 10_000 }); // PlaneGCS's answer
    await page.click('#commands [data-command="finish"]');
    await page.waitForFunction(() => !window.caad.sketcher.active && window.caad.state.result?.timeline?.features.some((f) => f.name === "sk1"), { timeout: 10_000 });
    await page.click('#commands [data-command="extrude"]');
    await page.waitForSelector("#feature-panel:not([hidden]) .row", { timeout: 10_000 });
    await page.click("#feature-panel .primary");
    await page.waitForSelector("#feature-panel[hidden]");
    for (let i = 0; i < 50 && !/extrude\(sk1\.sketch/.test(readFileSync(plate, "utf8")); i++) await sleep(100);
    check(/c\.rectangle\(\(0, 0\), \(10, 8\)\)[\s\S]*extrude\(sk1\.sketch/.test(readFileSync(plate, "utf8")), "both are in the file", readFileSync(plate, "utf8"));
    await page.evaluate(() => window.caad.openPart("caad-examples/designs/bracket.py"));
    await size(0, 60);
  });

  step("an agent's edit of the file shows within a second or two, and Undo takes it back", async () => {
    writeFileSync(bracket, file().replace("width = 60", "width = 72"));
    await size(0, 72);
    await page.evaluate(() => window.caad.undo());
    await size(0, 60);
    for (let i = 0; i < 50 && !file().includes("width = 60"); i++) await sleep(100);
    check(file().includes("width = 60"), "on disk too");
  });

  step("both change the file at once: neither version is lost", async () => {
    await page.evaluate(async () => {
      const { workspace, path } = window.caad.state;
      const text = await workspace.read(path); // the agent, straight to the file, unseen by the page
      await fetch(`api/file?path=${encodeURIComponent(path)}`, { method: "PUT", body: text.replace("depth = 40", "depth = 44") });
      await window.caad.applyCode(path, window.caad.editor.text.replace("width = 60", "width = 66"), "Mine");
    });
    await size(1, 44);
    check((await text()).includes("width = 60") && file().includes("depth = 44") && file().includes("width = 60"), "the agent's version is kept and shown");
    check(/Undo brings back yours/.test((await page.evaluate(() => window.caad.lastMessage()))?.text ?? JSON.stringify(await page.evaluate(() => window.caad.lastMessage()))), "the user is told");
    await page.evaluate(() => window.caad.undo());
    await size(0, 66);
    await page.evaluate(() => window.caad.undo());
    await size(0, 60);
  });

  step("a design an agent adds appears in the files; one it removes goes", async () => {
    const path = join(project, "designs/knob.py");
    writeFileSync(path, "from build123d import *\n\nwith BuildPart() as knob:\n    Cylinder(10, 8)\n");
    await page.waitForFunction(() => window.caad.state.files.some((f) => f.path.endsWith("knob.py")), { timeout: 10_000 });
    rmSync(path);
    await page.waitForFunction(() => !window.caad.state.files.some((f) => f.path.endsWith("knob.py")), { timeout: 10_000 });
  });

  step("the caad command: check, render, export; an error is an error", async () => {
    const [ok, picture, stl, three] = await Promise.all([cli("check", "snap_box"), cli("render", "snap_box", "-o", join(dir, "a.png")), cli("export", "snap_box"), cli("export", "bracket", "--format", "3mf")]);
    check(ok.code === 0 && /box: 60\.00 × 40\.00 × 30\.00 mm/.test(ok.out) && /fully constrained/.test(ok.out), "check", ok);
    check(picture.code === 0 && readFileSync(join(dir, "a.png")).length > 10_000, "render", picture);
    check(stl.code === 0 && existsSync(join(project, "exports/snap_box/lid.stl")), "export: an STL per part", stl);
    check(three.code === 0 && readFileSync(join(project, "exports/bracket/bracket.3mf")).subarray(0, 2).toString() === "PK", "export: 3MF", three);
    writeFileSync(join(project, "designs/bad.py"), "from build123d import *\n\nwith BuildPart() as bad:\n    Box(5, 5, 5)\n    fillet(bad.edges(), radius=9)\n");
    const bad = await cli("check", "bad");
    check(bad.code === 1 && /FAILED at feature 1 \(line 5\)/.test(bad.out), "a design that doesn't build", bad);
    rmSync(join(project, "designs/bad.py"));
  });

  step("an agent asks the open page what is selected", async () => {
    await page.evaluate(async () => { const { kernel, viewer } = window.caad; const r = await kernel.highlightIndices("bracket.faces().sort_by(Axis.Z)[-1]"); viewer.setSelection([{ kind: "face", index: r.faces[0] }]); viewer.onSelect(viewer.selection); });
    await page.waitForFunction(() => window.caad.state.selection.length > 0);
    const [r, picture] = [await cli("tool", "get_selection"), await cli("tool", "render", '{"view": "iso"}')];
    check(r.code === 0 && /sort_by\(Axis\.Z\)/.test(r.out), "with a selector", r);
    check(/Picture: .*\.png/.test(picture.out), "and for a picture of the view", picture);
    rmSync(/Picture: (.*\.png)/.exec(picture.out)[1]);
  });

  step("a kernel that dies is replaced, and the model builds again", async () => {
    await page.evaluate(() => { void window.caad.kernel.snippet("import os; os._exit(1)").catch(() => {}); });
    await page.waitForFunction(() => !document.getElementById("overlay").hidden, { timeout: 10_000 });
    await page.waitForFunction(() => document.getElementById("overlay").hidden, { timeout: 10_000 });
    writeFileSync(bracket, file().replace("width = 60", "width = 64"));
    await size(0, 64);
    check(await page.evaluate(async () => (await window.caad.openPart("caad-examples/designs/plate.py")).ok), "a design that imports the project's params.py too");
  });
}

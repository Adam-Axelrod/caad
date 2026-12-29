// CAAD's PC service: serves the built app, keeps the models in a folder on this computer and builds them with this
// computer's own build123d, one kernel process per page. Agents work on the same folder (service/cli.py), with or
// without a page open. See service/README.md.
import { spawn } from "node:child_process";
import { timingSafeEqual } from "node:crypto";
import { createReadStream, existsSync, readFileSync } from "node:fs";
import { mkdir, stat } from "node:fs/promises";
import { createServer } from "node:http";
import { hostname, networkInterfaces } from "node:os";
import { extname, join, normalize, sep } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { WebSocketServer } from "ws";
import { loadConfig } from "./config.mjs";
import { Files, HttpError } from "./files.mjs";
import { Places } from "./places.mjs";
import { autocommit } from "./history.mjs";
import { Imports } from "./imports.mjs";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const DIST = fileURLToPath(new URL("../dist/", import.meta.url));
const PYTHON = process.env.CAAD_PYTHON ?? join(HERE, ".venv", "bin", "python");
const MAX_BODY = 256 << 20;
const BUILD_LIMIT_MS = 180_000; // a design that runs longer is stopped (an endless loop)
const TOOL_LIMIT_MS = 120_000;
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".wasm": "application/wasm",
  ".json": "application/json", ".svg": "image/svg+xml", ".md": "text/markdown; charset=utf-8", ".py": "text/plain; charset=utf-8", ".woff2": "font/woff2", ".png": "image/png", ".ico": "image/x-icon" };

const config = loadConfig();
await mkdir(config.workspace, { recursive: true });
const files = new Files(config.workspace, config.folders);
const places = new Places(files, config);
const imports = new Imports(files, PYTHON);
if (!existsSync(join(DIST, "index.html"))) { console.error("The app isn't built yet: run service/setup.sh"); process.exit(1); }

// --- Who may use it: opening a design runs its Python, so every request needs the token -----------------------------

const same = (a, b) => a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));
const COOKIE = `caad_token_${config.port}`;

function allowed(req) {
  const cookie = (req.headers.cookie ?? "").split(/;\s*/).find((c) => c.startsWith(`${COOKIE}=`))?.slice(COOKIE.length + 1);
  const bearer = /^Bearer (.+)$/.exec(req.headers.authorization ?? "")?.[1];
  if (!same(cookie ?? bearer ?? "", config.token)) return false;
  const origin = req.headers.origin; // another site's page can't use this browser's cookie
  return !origin || new URL(origin).host === req.headers.host;
}

// --- Kernels ----------------------------------------------------------------------------------------------------------

class KernelProcess {
  ready = null; // its "ready" message, for a page that comes later
  page = null;
  waiting = []; // when each unanswered request was sent
  exited = false;

  constructor() {
    this.child = spawn(PYTHON, ["-u", join(HERE, "worker.py")], { stdio: ["pipe", "pipe", "inherit"], env: { ...process.env, CAAD_NODE: process.execPath } });
    this.child.stdin.on("error", () => {}); // it stopped: "exit" says so
    this.child.on("error", (e) => { console.error(`The kernel didn't start: ${e.message}`); this.#gone(); });
    this.child.on("exit", () => this.#gone());
    createInterface({ input: this.child.stdout, crlfDelay: Infinity }).on("line", (line) => {
      if (line.startsWith('{"type":"result"')) this.waiting.shift();
      if (this.waiting.length) this.waiting[0] = Date.now(); // the next one starts now
      if (/^\{"type": ?"ready"/.test(line)) this.ready = line;
      this.page?.send(line);
    });
    this.watchdog = setInterval(() => { if (this.waiting.length && Date.now() - this.waiting[0] > BUILD_LIMIT_MS) this.stop(); }, 5000);
  }

  #gone() {
    this.exited = true;
    clearInterval(this.watchdog);
    this.page?.close(4000, "kernel stopped");
    if (spare === this) spare = null;
  }

  attach(page) {
    this.page = page;
    if (this.ready) page.send(this.ready);
    page.on("message", (data) => { this.waiting.push(Date.now()); this.child.stdin.write(data + "\n"); });
    page.on("close", () => this.stop());
  }

  stop() {
    this.child.stdin.end();
    this.child.kill();
    const kill = setTimeout(() => this.child.kill("SIGKILL"), 3000);
    this.child.once("exit", () => clearTimeout(kill));
  }
}

let spare = new KernelProcess(); // started ahead, so a page has its kernel at once

function kernelFor(page) {
  const kernel = spare && !spare.exited ? spare : new KernelProcess();
  spare = null;
  kernel.attach(page);
  setTimeout(() => { spare ??= new KernelProcess(); }, 3000);
}

// --- The open pages, for agents: the tools of src/tools.ts (what is selected, notes, the user's view) -----------------

const pages = new Set();
const calls = new Map();
let nextCall = 1;

function agentPage(page) {
  pages.add(page);
  page.send(JSON.stringify({ type: "hello", agent: `agents on ${hostname()}`, bridge: "service" }));
  page.on("message", (data) => {
    const m = JSON.parse(data);
    if (m.type === "used") { pages.delete(page); pages.add(page); return; } // the one looked at last is the one agents get
    if (m.type !== "result") return;
    calls.get(m.id)?.(m);
    calls.delete(m.id);
  });
  page.on("close", () => pages.delete(page));
}

function callTool({ name, arguments: args }) {
  const page = [...pages].at(-1);
  if (!page) throw new HttpError(409, "No CAAD page is open");
  return new Promise((resolve, reject) => {
    const id = nextCall++;
    const fail = (status, text) => { calls.delete(id); clearTimeout(timer); page.off("close", closed); reject(new HttpError(status, text)); };
    const closed = () => fail(409, "The CAAD page was closed");
    const timer = setTimeout(() => fail(504, "The CAAD page didn't answer"), TOOL_LIMIT_MS);
    page.once("close", closed);
    calls.set(id, (m) => {
      if (m.error) return fail(422, m.error);
      clearTimeout(timer); page.off("close", closed); resolve(m.result);
    });
    page.send(JSON.stringify({ type: "call", id, name, arguments: args ?? {} }));
  });
}

// --- HTTP ---------------------------------------------------------------------------------------------------------------

async function body(req) {
  const chunks = [];
  let size = 0;
  for await (const c of req) { size += c.length; if (size > MAX_BODY) throw new HttpError(413, "Too large"); chunks.push(c); }
  return Buffer.concat(chunks);
}
const json = (res, value) => res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" }).end(JSON.stringify(value));

async function api(req, res, url) {
  const path = url.searchParams.get("path"), call = `${req.method} ${url.pathname.slice(5)}`;
  if (call === "GET status") return json(res, { workspace: files.root, folders: Object.fromEntries(files.folders), pages: pages.size });
  if (call === "GET scan") return json(res, await files.scan());
  if (call === "GET revision") return json(res, { revision: await files.revision() });
  if (call === "GET stat") return json(res, await files.stat(path));
  if (call === "GET snapshot") return json(res, await files.snapshot(path));
  if (call === "GET file") {
    const { data, modified } = await files.read(path);
    return res.writeHead(200, { "content-type": "application/octet-stream", "cache-control": "no-store", "x-modified": String(modified) }).end(data);
  }
  if (call === "PUT file") {
    const expect = url.searchParams.get("expect");
    return json(res, await files.write(path, await body(req), expect === null ? null : Number(expect)));
  }
  if (call === "DELETE file") return json(res, await files.remove(path));
  if (call === "POST folder") { await files.folder(path); return json(res, {}); }
  if (call === "POST rename") { await files.rename(path, url.searchParams.get("to")); return json(res, {}); }
  if (call === "GET places") return json(res, await places.list());
  if (call === "GET repositories") return json(res, await places.repositories());
  if (call === "POST places") return json(res, await places.add(path, url.searchParams.get("create") === "1", url.searchParams.get("name")));
  if (call === "DELETE places") { places.remove(url.searchParams.get("name")); return json(res, {}); }
  if (call === "GET import") return json(res, imports.job);
  if (call === "POST import") {
    const form = await new Response(await body(req), { headers: { "content-type": req.headers["content-type"] ?? "" } }).formData().catch(() => { throw new HttpError(400, "Not a form with files"); });
    return json(res, await imports.start(url.searchParams.get("project") ?? "", form.getAll("file").filter((f) => typeof f !== "string")));
  }
  if (call === "POST import/stop") return json(res, imports.stop(Number(url.searchParams.get("id"))));
  if (call === "POST tool") return json(res, await callTool(JSON.parse(await body(req))));
  throw new HttpError(404, "No such call");
}

async function page(req, res, url) {
  if (req.method !== "GET" && req.method !== "HEAD") throw new HttpError(405, "Not allowed");
  const path = normalize(decodeURIComponent(url.pathname)).replace(/^[/\\]+/, "") || "index.html";
  const full = join(DIST, path);
  if (!full.startsWith(DIST) || path.split(sep).includes("..")) throw new HttpError(404, "Not found");
  const type = TYPES[extname(full)] ?? "application/octet-stream";
  if (path === "index.html") { // tells the page it is served by this service (src/service.ts)
    const mark = `<meta name="caad-service" content="${files.name.replace(/[&<>"]/g, "")}">`;
    return res.writeHead(200, { "content-type": type, "cache-control": "no-store" }).end(readFileSync(full, "utf8").replace("<head>", `<head>\n  ${mark}`));
  }
  const s = await stat(full).catch(() => null);
  if (!s?.isFile()) throw new HttpError(404, "Not found");
  res.writeHead(200, { "content-type": type, "content-length": s.size, "cache-control": path.startsWith("assets/") ? "public, max-age=31536000, immutable" : "no-cache" });
  if (req.method === "HEAD") return res.end();
  createReadStream(full).on("error", () => res.destroy()).pipe(res);
}

async function handle(req, res) {
  res.setHeader("x-content-type-options", "nosniff");
  res.setHeader("referrer-policy", "no-referrer");
  res.setHeader("x-frame-options", "DENY");
  try {
    const url = new URL(req.url, "http://caad");
    const token = url.searchParams.get("token");
    if (token !== null && url.pathname === "/" && same(token, config.token)) { // the link from `caad url`: remembered in a cookie
      return res.writeHead(303, { location: "/", "set-cookie": `${COOKIE}=${config.token}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax` }).end();
    }
    if (!allowed(req)) throw new HttpError(401, "CAAD needs its access link: run `caad url` on the PC it runs on, and open that link once in this browser.");
    await (url.pathname.startsWith("/api/") ? api(req, res, url) : page(req, res, url));
  } catch (e) {
    if (!e.status) console.error(e);
    if (res.headersSent) return res.destroy();
    res.writeHead(e.status ?? 500, { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" }).end(e.status ? e.message : "Something went wrong in the service; its log says what.");
  }
}

const sockets = new WebSocketServer({ noServer: true, maxPayload: MAX_BODY });
function upgrade(req, socket, head) {
  const handler = { "/api/kernel": kernelFor, "/api/agent": agentPage }[req.url];
  if (!handler || !req.headers.origin || !allowed(req)) return socket.end("HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n");
  sockets.handleUpgrade(req, socket, head, (ws) => {
    ws.on("error", () => {});
    ws.alive = true;
    ws.on("pong", () => { ws.alive = true; });
    handler(ws);
  });
}
setInterval(() => { // a laptop that went to sleep never says goodbye
  for (const ws of sockets.clients) { if (!ws.alive) ws.terminate(); ws.alive = false; ws.ping(); }
}, 30_000);

// --- Listening: this computer, and the interfaces in the settings as they come up ------------------------------------

const listening = new Map();
function listen() {
  const addresses = ["127.0.0.1", ...config.interfaces.flatMap((name) => (networkInterfaces()[name] ?? []).filter((a) => a.family === "IPv4").map((a) => a.address))];
  for (const address of addresses) {
    if (listening.has(address)) continue;
    const server = createServer(handle).on("upgrade", upgrade);
    listening.set(address, server);
    server.on("error", (e) => {
      listening.delete(address);
      console.error(`Can't listen on ${address}:${config.port}: ${e.message}`);
      if (address === "127.0.0.1") process.exit(1);
    });
    server.listen(config.port, address, () => console.log(`CAAD on http://${address}:${config.port} · models in ${files.root}`));
  }
}
listen();
setInterval(listen, 15_000);
if (config.autocommit) autocommit(files, { push: config.autopush === true });

for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => { for (const ws of sockets.clients) ws.terminate(); spare?.stop(); if (imports.job) imports.stop(imports.job.id); setTimeout(() => process.exit(0), 200); });

// The PC service (../service/): when it serves the page, the models are in a folder on that computer and its own
// build123d builds them, instead of a folder opened in the browser and the kernel in a Web Worker. Everything else is the same.
import type { ScannedFile, Snapshot, Workspace } from "./project";

/** The name of the service's workspace, or null when the page comes from an ordinary web server. */
export const SERVICE: string | null = document.querySelector<HTMLMetaElement>('meta[name="caad-service"]')?.content ?? null;

/** URL of a WebSocket of the service. */
export const serviceSocket = (name: string) => Object.assign(new URL(`api/${name}`, document.baseURI), { protocol: location.protocol === "https:" ? "wss:" : "ws:" }).href;

/** The file changed on the PC since the page read it: nothing was written. */
export class Conflict extends Error { override name = "Conflict"; }

async function call(method: string, name: string, params: Record<string, string> = {}, body?: BodyInit): Promise<Response> {
  const url = new URL(`api/${name}`, document.baseURI);
  for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
  let res: Response;
  try { res = await fetch(url, { method, body }); }
  catch { throw new Error("The PC isn't answering: is it on, and is this device on its network?"); }
  if (res.status === 409 && method === "PUT") throw new Conflict(await res.text());
  if (!res.ok) throw new Error(await res.text());
  return res;
}

/** A Fusion file being imported on the PC (service/imports.mjs), or the last one that was. */
export type ImportJob = {
  id: number; name: string; project: string; state: "running" | "done" | "failed" | "stopped"; error: string | null;
  progress: { design: string; step: string; at: number; of: number } | null;
  /** The designs written, the imported one last: what each is missing, and whether its bodies are as in Fusion. */
  result: { report: string; designs: { path: string; name: string; steps: number; missing: [string, string][]; partly: [string, string][]; bodies: [string, boolean][]; shapes: string[] }[] } | null;
};
export const importJob = async (): Promise<ImportJob | null> => (await call("GET", "import")).json();
/** Import a Fusion file into a project; `files`: the design first, then designs it links to. */
export async function startImport(project: string, files: File[]): Promise<ImportJob> {
  const form = new FormData();
  for (const f of files) form.append("file", f, f.name);
  return (await call("POST", "import", { project }, form)).json();
}
export const stopImport = async (id: number): Promise<ImportJob> => (await call("POST", "import/stop", { id: String(id) })).json();

/** Where projects live on the PC (service/places.mjs): the models folder (name "") or a folder of another repository. */
export type Place = {
  name: string; path: string; repo: string; there: boolean;
  branch: string | null; changed: number; unpushed: number | null; // null: no repository, or a branch that is on no remote
  auto: boolean; backup: boolean; // the service commits its changes; and pushes them
};
export const listPlaces = async (): Promise<Place[]> => (await call("GET", "places")).json();
/** The PC's repositories, with the CAAD projects in them that aren't shown yet. */
export type Repository = { repo: string; path: string; projects: string[]; added: boolean };
export const listRepositories = async (): Promise<Repository[]> => (await call("GET", "repositories")).json();
/** Show a repository's folder in the workspace; `create`: make it a CAAD project first. */
export const addPlace = async (path: string, create: boolean, name = ""): Promise<{ name: string }> => (await call("POST", "places", { path, create: create ? "1" : "", name })).json();
export const removePlace = async (name: string): Promise<void> => { await call("DELETE", "places", { name }); };

const fromBase64 = (s: string) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
function toBase64(data: Uint8Array): string {
  let s = "";
  for (let i = 0; i < data.length; i += 0x8000) s += String.fromCharCode(...data.subarray(i, i + 0x8000));
  return btoa(s);
}
const unpackSnapshot = (s: { path: string; files: { path: string; data: string }[] }): Snapshot => ({ path: s.path, files: s.files.map((f) => ({ path: f.path, data: fromBase64(f.data) })) });

export class ServiceWorkspace implements Workspace {
  readonly writable = true;
  readonly name = SERVICE!;
  private crlf = new Set<string>(); // files with Windows line endings, as in FolderWorkspace
  private seen = new Map<string, number>(); // the version of each file the page has: its changes are made from that one

  private lf(path: string, text: string) {
    if (text.includes("\r\n")) this.crlf.add(path);
    else this.crlf.delete(path);
    return text.replace(/\r\n/g, "\n");
  }
  async scan() {
    const found: ScannedFile[] = await (await call("GET", "scan")).json();
    return found.map((f) => (f.text === undefined ? f : { ...f, text: this.lf(f.path, f.text) })).sort((a, b) => a.path.localeCompare(b.path));
  }
  /** Changes when any file does. */
  async revision(): Promise<string> { return (await (await call("GET", "revision")).json()).revision; }
  async read(path: string) {
    const res = await call("GET", "file", { path });
    const text = this.lf(path, await res.text());
    this.seen.set(path, Number(res.headers.get("x-modified")));
    return text;
  }
  async blob(path: string) { return (await call("GET", "file", { path })).blob(); }
  private async stat(path: string): Promise<{ exists: boolean; modified?: number }> { return (await call("GET", "stat", { path })).json(); }
  async modified(path: string) {
    const s = await this.stat(path);
    if (!s.exists) throw new Error(`There is no ${path}`);
    return s.modified!;
  }
  async exists(path: string) { return (await this.stat(path)).exists; }
  async write(path: string, text: string) {
    text = text.replace(/\r\n/g, "\n");
    const seen = this.seen.get(path);
    const res = await call("PUT", "file", { path, ...(seen === undefined ? {} : { expect: String(seen) }) }, this.crlf.has(path) ? text.replace(/\n/g, "\r\n") : text);
    this.seen.set(path, (await res.json()).modified);
  }
  async writeBytes(path: string, data: Uint8Array) {
    const res = await call("PUT", "file", { path }, data as Uint8Array<ArrayBuffer>);
    this.seen.set(path, (await res.json()).modified);
  }
  async snapshot(path: string) { return unpackSnapshot(await (await call("GET", "snapshot", { path })).json()); }
  async remove(path: string) {
    const s = unpackSnapshot(await (await call("DELETE", "file", { path })).json());
    for (const f of s.files) this.seen.delete(f.path);
    return s;
  }
  async restore(s: Snapshot) {
    for (const f of s.files) await this.writeBytes(f.path, f.data);
    if (!s.files.length) await call("POST", "folder", { path: s.path });
  }
  async rename(from: string, to: string) {
    await call("POST", "rename", { path: from, to });
    const move = (p: string) => (p === from ? to : p.startsWith(from + "/") ? to + p.slice(from.length) : null);
    for (const [p, t] of [...this.seen]) { const q = move(p); if (q) { this.seen.delete(p); this.seen.set(q, t); } }
    for (const p of [...this.crlf]) { const q = move(p); if (q) { this.crlf.delete(p); this.crlf.add(q); } }
  }
}

/** What Kernel (kernel.ts) needs of its worker. */
export type KernelPort = Pick<Worker, "onmessage" | "onerror" | "postMessage">;

const RETRY_MS = 1500;

/** The service's messages as the worker's: base64 back to arrays; null (Python's None) as undefined, as Pyodide gives it. */
function revive(v: any): any {
  if (v === null) return undefined;
  if (typeof v !== "object") return v;
  if (Array.isArray(v)) return v.map(revive);
  if (typeof v.$f32 === "string") return new Float32Array(fromBase64(v.$f32).buffer);
  if (typeof v.$u32 === "string") return new Uint32Array(fromBase64(v.$u32).buffer);
  if (typeof v.$bytes === "string") return fromBase64(v.$bytes);
  return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, revive(x)]));
}
const pack = (_: string, v: unknown) => (v instanceof Uint8Array ? { $bytes: toBase64(v) } : v);

/** The kernel in the service, spoken to as if it were the worker. After a lost connection it gets a new one. */
export class ServiceKernel implements KernelPort {
  onmessage: Worker["onmessage"] = null;
  onerror: Worker["onerror"] = null;
  private socket: WebSocket | null = null;
  private waiting = new Set<number>();
  private queue: string[] = [];
  private project: string | null = null; // the last set_project call, for a new kernel
  private lost = false;

  constructor(private onAgain: () => void) { this.connect(); }

  private emit(data: unknown) { this.onmessage?.call(this as unknown as Worker, { data } as MessageEvent); }

  private connect() {
    const ws = new WebSocket(serviceSocket("kernel"));
    ws.onopen = () => {
      this.socket = ws;
      if (this.lost && this.project) ws.send(this.project); // its answer has an id nobody waits for any more
      for (const m of this.queue.splice(0)) ws.send(m);
    };
    ws.onmessage = (e) => {
      const m = revive(JSON.parse(e.data));
      if (m.type === "result") this.waiting.delete(m.id);
      this.emit(m);
      if (m.type === "ready" && this.lost) { this.lost = false; this.onAgain(); }
    };
    ws.onclose = (e) => {
      this.socket = null;
      this.lost = true;
      this.queue = [];
      const error = e.code === 4000 ? "The CAD kernel stopped (a build that never ends, or a crash); it is starting again." : "The connection to the PC was lost.";
      for (const id of [...this.waiting]) this.emit({ type: "result", id, error });
      this.waiting.clear();
      this.emit({ type: "status", text: e.code === 4000 ? "Restarting the CAD kernel…" : "Connecting to the PC…" });
      setTimeout(() => this.connect(), RETRY_MS);
    };
  }

  postMessage(message: any) {
    const text = JSON.stringify(message, pack);
    if (message.fn === "set_project") this.project = text;
    this.waiting.add(message.id);
    if (this.socket) this.socket.send(text);
    else this.queue.push(text);
  }
}

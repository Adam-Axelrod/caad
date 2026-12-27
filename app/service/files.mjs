// The workspace folder on this computer, for the page (src/service.ts). Paths are relative to it, with "/".
import { createHash } from "node:crypto";
import { existsSync, realpathSync } from "node:fs";
import { chmod, mkdir, readdir, readFile, rename, rm, stat, writeFile } from "node:fs/promises";
import { basename, dirname, join, sep } from "node:path";

// As FolderWorkspace in src/project.ts.
const SKIP = new Set(["node_modules", "venv", "__pycache__", "dist", "build"]);
const MAX_DEPTH = 6;
const LISTED = /\.(step|stp|stl|3mf|gcode|bgcode)$/i;

export class HttpError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export class Files {
  /** `folders`: more folders by name, as if they were in the workspace (one may not be there yet: then it isn't listed). */
  constructor(root, folders = {}) { this.root = realpathSync(root); this.folders = new Map(Object.entries(folders)); }
  get name() { return basename(this.root); }

  /** The file a workspace path names; refuses anything outside the workspace, hidden files (.git) and links out of it. */
  resolve(path) {
    const parts = String(path ?? "").split("/");
    if (!path || parts.some((p) => !p || p.startsWith(".") || p.includes("\\") || p.includes("\0"))) throw new HttpError(400, `Not a path in the workspace: ${path}`);
    const other = this.folders.get(parts[0]);
    const base = other ?? this.root, top = existsSync(base) ? realpathSync(base) : base;
    const full = other ? join(base, ...parts.slice(1)) : join(base, ...parts);
    let real = full;
    while (!existsSync(real)) real = dirname(real); // a new file: the folder it goes in
    real = realpathSync(real);
    if (real !== top && !real.startsWith(top + sep)) throw new HttpError(400, `${path} leads outside the workspace`);
    return full;
  }

  /** As resolve(), for a change of the file or folder itself: not one of the added folders, which belong to something else. */
  #own(path) {
    if (this.folders.has(path)) throw new HttpError(400, `${path} is a folder from the settings: it can't be renamed or removed here`);
    return this.resolve(path);
  }

  async #each(visit) {
    await this.#walk(this.root, "", 0, visit);
    for (const [name, dir] of this.folders) await this.#walk(dir, `${name}/`, 1, visit);
  }

  async #walk(dir, prefix, depth, visit) {
    for (const e of await readdir(dir, { withFileTypes: true }).catch(() => [])) {
      if (e.name.startsWith(".") || (!prefix && this.folders.has(e.name))) continue;
      if (e.isDirectory()) {
        if (!SKIP.has(e.name) && depth < MAX_DEPTH) await this.#walk(join(dir, e.name), `${prefix}${e.name}/`, depth + 1, visit);
      } else if (e.isFile()) {
        const code = e.name.endsWith(".py") || e.name === "pyproject.toml";
        if (code || LISTED.test(e.name)) await visit(prefix + e.name, join(dir, e.name), code);
      }
    }
  }

  async scan() {
    const out = [];
    await this.#each(async (path, full, code) => {
      try { out.push(code ? { path, text: await readFile(full, "utf8") } : { path }); } catch { /* just removed */ }
    });
    return out;
  }

  /** Changes when a listed file is added, changed or removed. */
  async revision() {
    const all = [];
    await this.#each(async (path, full) => { try { all.push(`${path}\n${(await stat(full)).mtimeMs}`); } catch { /* just removed */ } });
    return createHash("sha1").update(all.sort().join("\n")).digest("hex");
  }

  async stat(path) {
    const s = await stat(this.resolve(path)).catch(() => null);
    return s ? { exists: true, folder: s.isDirectory(), modified: s.mtimeMs } : { exists: false };
  }

  async read(path) {
    const full = this.resolve(path);
    try {
      const { mtimeMs } = await stat(full); // before reading: a change in between is noticed later, never missed
      return { data: await readFile(full), modified: mtimeMs };
    } catch (e) { throw new HttpError(404, e.code === "EISDIR" ? `${path} is a folder` : `There is no ${path}`); }
  }

  /**
   * Write a file whole (a reader never sees half of it). `expect`: the modified time of the version the change was
   * made from; when the file has changed since, nothing is written (409).
   */
  async write(path, data, expect) {
    const full = this.resolve(path);
    const now = await stat(full).catch(() => null);
    if (now?.isDirectory()) throw new HttpError(400, `${path} is a folder`);
    if (expect != null && now && now.mtimeMs !== expect) throw new HttpError(409, `${path} was changed on the PC in the meantime`);
    await mkdir(dirname(full), { recursive: true });
    const temp = join(dirname(full), `.${basename(full)}.${process.pid}-${Math.random().toString(36).slice(2)}`);
    try {
      await writeFile(temp, data);
      if (now) await chmod(temp, now.mode);
      await rename(temp, full);
    } catch (e) { await rm(temp, { force: true }); throw e; }
    return { modified: (await stat(full)).mtimeMs };
  }

  /** Every file under a path (or the file itself) with its bytes. */
  async snapshot(path) {
    const files = [];
    const collect = async (full, at) => {
      const s = await stat(full).catch(() => null);
      if (!s) return;
      if (!s.isDirectory()) files.push({ path: at, data: (await readFile(full)).toString("base64") });
      else for (const name of await readdir(full)) await collect(join(full, name), `${at}/${name}`);
    };
    await collect(this.resolve(path), path);
    return { path, files };
  }

  async remove(path) {
    const full = this.#own(path), snapshot = await this.snapshot(path);
    await rm(full, { recursive: true, force: true });
    return snapshot;
  }

  async folder(path) { await mkdir(this.resolve(path), { recursive: true }); }

  async rename(from, to) {
    const target = this.resolve(to);
    if (existsSync(target)) throw new HttpError(409, `${to} already exists.`);
    await mkdir(dirname(target), { recursive: true });
    await rename(this.#own(from), target);
  }
}

// Where the workspace's projects live (docs/10, Files): the models folder and the folders added from other repositories.
// For each its repository, branch and whether its files are committed; and adding or taking away a folder, which only
// changes config.json: no repository is committed to, switched or pushed.
import { execFile } from "node:child_process";
import { existsSync, readFileSync, realpathSync, renameSync, statSync, writeFileSync } from "node:fs";
import { mkdir, readdir, readFile, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { basename, join, relative, sep } from "node:path";
import { promisify } from "node:util";
import { HttpError } from "./files.mjs";

const run = promisify(execFile);
const SKIP = new Set(["node_modules", "venv", "__pycache__", "dist", "build", "site-packages"]);
const PROJECT = /^\s*\[tool\.caad\]/m;
const REPOSITORY_DEPTH = 4, PROJECT_DEPTH = 3; // folders below home, and below a repository
const home = realpathSync(homedir());
const tilde = (path) => path === home ? "~" : path.startsWith(home + sep) ? `~/${relative(home, path)}` : path;

const folders = async (dir) => (await readdir(dir, { withFileTypes: true }).catch(() => [])).filter((e) => e.isDirectory() && !e.name.startsWith(".") && !SKIP.has(e.name)).map((e) => e.name).sort();

export class Places {
  constructor(files, config) { this.files = files; this.config = config; }

  /** The models folder ("") first, then the added ones. */
  list() {
    return Promise.all([["", this.files.root], ...this.files.folders].map(async ([name, path]) => {
      const place = { name, path: tilde(path), repo: basename(path), there: existsSync(path), branch: null, changed: 0, unpushed: null,
        auto: name === "" && this.config.autocommit !== false, backup: name === "" && this.config.autocommit !== false && this.config.autopush === true };
      if (!place.there) return place;
      // --no-optional-locks: only looking must never be in the way of a git command someone runs there
      const git = async (...args) => (await run("git", ["--no-optional-locks", "-C", path, ...args], { maxBuffer: 1 << 26, timeout: 10_000 })).stdout;
      try {
        const top = (await git("rev-parse", "--show-toplevel")).trim();
        if (name === "" && top !== realpathSync(path)) return place; // a folder inside something else's repository: the service doesn't commit there
        place.repo = basename(top);
        place.branch = (await git("branch", "--show-current")).trim() || "no branch";
        place.changed = (await git("status", "--porcelain", "-uall", "--", ".")).split("\n").filter(Boolean).length;
        place.unpushed = Number(await git("rev-list", "--count", "@{upstream}..HEAD", "--", ".").catch(() => NaN));
        if (Number.isNaN(place.unpushed)) place.unpushed = null; // the branch isn't on a remote
      } catch { place.branch = null; } // no repository
      return place;
    }));
  }

  /** Repositories in the home folder with the CAD folders in them, for the page to choose from. */
  async repositories() {
    const taken = new Set([this.files.root, ...this.files.folders.values()].map((p) => existsSync(p) ? realpathSync(p) : p));
    const found = [];
    const projects = async (dir, depth) => {
      const here = await readFile(join(dir, "pyproject.toml"), "utf8").then((t) => PROJECT.test(t), () => false);
      if (here) return [dir];
      return depth === 0 ? [] : (await Promise.all((await folders(dir)).map((n) => projects(join(dir, n), depth - 1)))).flat();
    };
    const look = async (dir, depth) => {
      if (dir !== home && existsSync(join(dir, ".git")) && statSync(join(dir, ".git")).isDirectory()) { // a worktree's .git is a file: it comes and goes
        if (dir === this.files.root) return;
        const cad = await projects(dir, PROJECT_DEPTH);
        found.push({ repo: basename(dir), path: tilde(dir), projects: cad.filter((p) => !taken.has(p)).map(tilde), added: cad.some((p) => taken.has(p)) });
      } else if (depth) await Promise.all((await folders(dir)).map((n) => look(join(dir, n), depth - 1)));
    };
    await look(home, REPOSITORY_DEPTH);
    return found.sort((a, b) => a.repo.localeCompare(b.repo));
  }

  /** Show a folder of a repository as a project. `create`: it isn't a CAAD project yet, so make it one. */
  async add(path, create, wanted) {
    const full = String(path ?? "").replace(/^~(?=\/|$)/, home);
    const rel = relative(home, full);
    if (!full.startsWith("/") || !rel || rel.split(sep).some((p) => p.startsWith(".") || p.includes("\0"))) throw new HttpError(400, "Choose a folder in your home folder");
    let real = full;
    while (!existsSync(real)) real = join(real, "..");
    if (!`${realpathSync(real)}${sep}`.startsWith(home + sep)) throw new HttpError(400, "That folder leads outside your home folder");
    const toml = join(full, "pyproject.toml"), text = existsSync(toml) ? readFileSync(toml, "utf8") : null;
    if (!PROJECT.test(text ?? "")) {
      if (!create) throw new HttpError(400, `${tilde(full)} is no CAAD project`);
      if (text !== null) throw new HttpError(409, `${tilde(toml)} is already there, for something else`);
    }
    const inside = existsSync(full) ? realpathSync(full) : full;
    for (const p of [this.files.root, ...this.files.folders.values()]) {
      if (`${inside}${sep}`.startsWith(p + sep) || `${p}${sep}`.startsWith(inside + sep)) throw new HttpError(409, `${tilde(inside)} is already in CAAD`);
    }
    // Named as its repository, unless the folder says more ("robot/arm-cad" is arm-cad, "robot/cad" is robot).
    const dull = /^(cad|caad|models|designs|parts|hardware)$/i;
    let dir = full;
    while (dull.test(basename(dir)) && dir !== home) dir = join(dir, "..");
    // `wanted`: the name it had, when a folder that was taken away comes back
    const base = /^\w[\w.-]*$/.test(wanted ?? "") ? wanted : (dir === home ? basename(full) : basename(dir)).replace(/[^\w.-]/g, "-").replace(/^[^\w]+/, "") || "cad";
    let name = base;
    for (let i = 2; this.files.folders.has(name) || existsSync(join(this.files.root, name)); i++) name = `${base}-${i}`;
    if (!PROJECT.test(text ?? "")) {
      await mkdir(join(full, "designs"), { recursive: true });
      await writeFile(toml, `[project]\nname = "${name}"\nversion = "0.1.0"\nrequires-python = ">=3.12"\ndependencies = ["build123d==0.13.*"]   # the version CAAD runs\n\n[tool.caad]\nformat = 1\n`, { flag: "wx" });
      if (!existsSync(join(full, ".gitignore"))) await writeFile(join(full, ".gitignore"), "# Made from the designs: export and slice again instead\nexports/\nprint/\n");
    }
    this.#save((f) => { f[name] = tilde(full); });
    this.files.folders.set(name, full);
    return { name };
  }

  /** No longer show an added folder. Its files stay where they are. */
  remove(name) {
    if (!this.files.folders.has(name)) throw new HttpError(404, `${name} is no added folder`);
    this.#save((f) => { delete f[name]; });
    this.files.folders.delete(name);
  }

  #save(change) {
    const given = existsSync(this.config.file) ? JSON.parse(readFileSync(this.config.file, "utf8")) : {};
    change(given.folders ??= {});
    writeFileSync(`${this.config.file}.new`, `${JSON.stringify(given, null, 2)}\n`);
    renameSync(`${this.config.file}.new`, this.config.file);
  }
}

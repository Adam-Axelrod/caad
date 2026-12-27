// Fusion files the page sends (src/import.ts): `caad import` run in the background, one at a time. The page asks how far
// it is; a page that comes later finds it too, so closing the page doesn't stop it.
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { HttpError } from "./files.mjs";

const CLI = fileURLToPath(new URL("cli.py", import.meta.url));
const LIMIT_MS = 30 * 60_000;
export const FUSION = /\.f3[dz]$/i;

export class Imports {
  job = null; // the last one: { id, name, project, state: "running" | "done" | "failed" | "stopped", progress, result, error }
  #child = null;
  #next = 1;

  constructor(files, python) { this.files = files; this.python = python; }

  /** `given`: File objects, the design first, then the designs it links to. */
  async start(project, given) {
    if (this.job?.state === "running") throw new HttpError(409, `${this.job.name} is still being imported`);
    if (!given.length || given.some((f) => !FUSION.test(f.name))) throw new HttpError(400, "That is no Fusion file (.f3d or .f3z)");
    if (project) this.files.resolve(project);
    const names = given.map((f) => basename(f.name.replaceAll("\\", "/")).replaceAll("\0", ""));
    const job = this.job = { id: this.#next++, name: names[0], project, state: "running", progress: null, result: null, error: null };
    let work = null;
    try {
      work = await mkdtemp(join(tmpdir(), "caad-import-"));
      const paths = [];
      for (const [i, f] of given.entries()) { // a folder each: linked designs are found by their names, which may be the same
        await mkdir(join(work, String(i)));
        paths.push(join(work, String(i), names[i]));
        await writeFile(paths[i], Buffer.from(await f.arrayBuffer()));
      }
      if (job.state !== "running") { await rm(work, { recursive: true, force: true }); return job; } // stopped meanwhile
      this.#run(job, work, paths);
    } catch (e) {
      job.state = "failed"; job.error = e.message;
      if (work) await rm(work, { recursive: true, force: true });
      throw e;
    }
    return job;
  }

  #run(job, work, paths) {
    // A process group of its own: stopping it also stops what it started (cadmpeg, the builds it tries out)
    const child = this.#child = spawn(this.python, ["-u", CLI, "import", "--json", ...(job.project ? ["--project", job.project] : []), "--", ...paths],
      { stdio: ["ignore", "pipe", "pipe"], detached: true });
    let said = "";
    child.stderr.on("data", (d) => { said = (said + d).slice(-2000); });
    createInterface({ input: child.stdout }).on("line", (line) => {
      let m;
      try { m = JSON.parse(line); } catch { return; } // something a design printed
      if (m?.progress) job.progress = m.progress;
      if (m?.result) job.result = m.result;
      if (m?.error) job.error = m.error;
    });
    const timer = setTimeout(() => { job.error = "It took longer than half an hour, so it was stopped."; this.#kill(child); }, LIMIT_MS);
    const end = async (why) => {
      clearTimeout(timer);
      if (this.#child === child) this.#child = null;
      await rm(work, { recursive: true, force: true }).catch(() => {});
      if (job.state !== "running") return;
      if (!job.error && !job.result) { job.error = why ?? "The importer stopped unexpectedly; the service's log says more."; console.error(`Import of ${job.name}: ${said}`); }
      job.state = job.error ? "failed" : "done";
    };
    child.on("error", (e) => end(e.message));
    child.on("close", () => end());
  }

  #kill(child) { try { process.kill(-child.pid, "SIGKILL"); } catch { /* gone already */ } }

  /** Nothing is written before an import is complete, so stopping one leaves nothing behind. */
  stop(id) {
    if (this.job?.id !== id || this.job.state !== "running") return this.job;
    this.job.state = "stopped";
    if (this.#child) this.#kill(this.#child);
    return this.job;
  }
}

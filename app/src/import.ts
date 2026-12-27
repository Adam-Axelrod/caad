// Importing a Fusion design (docs/13): the PC does it in the background (service/imports.mjs); a card in the view's corner
// shows how far it is, then what didn't come across. The rest of the page stays usable.
import { icon } from "./icons";
import { importJob, startImport, stopImport, type ImportJob } from "./service";
import { refresh as refreshCommands } from "./commands";
import { esc } from "./ui";

export const FUSION_FILES = ".f3z,.f3d";
export const isFusion = (name: string) => /\.f3[dz]$/i.test(name);

export type ImportHost = {
  /** The designs are written, the imported one last. */
  finished: (paths: string[]) => Promise<void>;
  open: (path: string) => void;
};

const POLL_MS = 700;
const many = (n: number, what: string) => `${n} ${what}${n === 1 ? "" : "s"}`;

export class ImportCard {
  running = false;

  constructor(private el: HTMLElement, private host: ImportHost) {}

  private show(title: string, body: string, buttons: [string, () => void, boolean?][] = []) {
    this.el.innerHTML = `<header>${icon("fileBox")}<b title="${esc(title)}">${esc(title)}</b></header><div class="body">${body}</div>
      ${buttons.length ? `<footer>${buttons.map(([label, , primary]) => `<button class="btn${primary ? " primary" : ""}">${esc(label)}</button>`).join("")}</footer>` : ""}`;
    this.el.querySelectorAll<HTMLButtonElement>("footer .btn").forEach((b, i) => { b.onclick = buttons[i][1]; });
    this.el.hidden = false;
  }
  private close = () => { this.el.hidden = true; this.el.replaceChildren(); };
  private busy(on: boolean) { this.running = on; refreshCommands(); }
  private failed(name: string, text: string) { this.show(name, `<p class="error" role="alert">${esc(text)}</p>`, [["Close", this.close]]); }

  async start(project: string, files: File[]) {
    if (this.running) return;
    const main = files.length > 1 ? await this.which(files) : files[0];
    if (!main) return;
    this.busy(true);
    this.show(main.name, "<p>Sending it to the PC…</p><progress></progress>");
    try { await this.follow(await startImport(project, [main, ...files.filter((f) => f !== main)])); }
    catch (e) { this.failed(main.name, (e as Error).message); }
    finally { this.busy(false); }
  }

  /** An import that was going on before the page was (re)loaded. */
  async resume() {
    const job = await importJob().catch(() => null);
    if (job?.state !== "running" || this.running) return;
    this.busy(true);
    try { await this.follow(job); }
    catch (e) { this.failed(job.name, (e as Error).message); }
    finally { this.busy(false); }
  }

  /** Several files: which one is wanted, the others being the designs it links to. */
  private which(files: File[]): Promise<File | null> {
    return new Promise((done) => {
      this.show(many(files.length, "Fusion file"), `<p>Which one do you want? The others are used for the designs it links to.</p>
        <ul>${files.map((f, i) => `<li><button class="btn small" data-file="${i}">${esc(f.name)}</button></li>`).join("")}</ul>`, [["Cancel", () => { this.close(); done(null); }]]);
      this.el.querySelectorAll<HTMLButtonElement>("[data-file]").forEach((b) => { b.onclick = () => done(files[Number(b.dataset.file)]); });
    });
  }

  private async follow(job: ImportJob) {
    const { id } = job;
    let lost = 0;
    this.show(job.name, `<p data-doing>Reading the file…</p><progress></progress>`, [["Stop", () => { stopImport(id).catch(() => {}); }]]);
    while (job.state === "running") {
      const p = job.progress;
      if (p) {
        this.el.querySelector("[data-doing]")!.textContent = `${p.design}: step ${Math.min(p.at + 1, p.of)} of ${p.of}, ${p.step}`;
        Object.assign(this.el.querySelector("progress")!, { max: Math.max(1, p.of), value: Math.min(p.at, p.of) });
      }
      await new Promise((r) => setTimeout(r, POLL_MS));
      try {
        const now = await importJob();
        lost = 0;
        if (now?.id !== id) throw new Error("The service was restarted, so the import stopped. Nothing was written.");
        job = now;
      } catch (e) { if (/restarted/.test((e as Error).message) || ++lost > 20) throw e; } // the network may come back
    }
    if (job.state === "stopped") { this.close(); return; }
    if (!job.result) { this.failed(job.name, job.error ?? "It couldn't be imported."); return; }
    this.report(job.result);
    this.busy(false); // opening it can take a while
    await this.host.finished(job.result.designs.map((d) => d.path));
  }

  private report({ designs }: NonNullable<ImportJob["result"]>) {
    const main = designs[designs.length - 1];
    if (!main) { this.failed("Import", "There was no design with a timeline or bodies in it."); return; }
    const parts = designs.map((d) => {
      const wrong = d.bodies.filter(([, same]) => !same).map(([part]) => part);
      const here = d.steps - d.missing.length;
      const rows = (of: [string, string][]) => `<ul>${of.map(([step, why]) => `<li><b>${esc(step)}</b><small>${esc(why)}</small></li>`).join("")}</ul>`;
      return `${designs.length > 1 ? `<p><b>${esc(d.name)}</b></p>` : ""}
        <p>${here === d.steps ? `All ${many(d.steps, "step")} came across.` : `${here} of ${many(d.steps, "step")} came across.`}
        ${!d.bodies.length ? "" : wrong.length ? `<span class="error">Different from Fusion: ${esc(wrong.join(", "))}.</span>` : d.bodies.length === 1 ? "The part is the same as in Fusion." : `All ${d.bodies.length} parts are the same as in Fusion.`}</p>
        ${d.shapes.length ? `<p>${d.shapes.length === 1 ? "1 part is only a finished shape" : `${d.shapes.length} parts are only finished shapes`}, without steps to edit.</p>` : ""}
        ${d.missing.length ? `<details open><summary>${many(d.missing.length, "step")} missing</summary>${rows(d.missing)}</details>` : ""}
        ${d.partly.length ? `<details><summary>${many(d.partly.length, "step")} with a note</summary>${rows(d.partly)}</details>` : ""}`;
    });
    this.show(`Imported ${main.name}`, parts.reverse().join(""), [["Close", this.close], ["Open", () => { this.close(); this.host.open(main.path); }, true]]);
  }
}

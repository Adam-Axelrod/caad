// The PC service's saved versions (service/history.mjs): commits after a quiet while, pushed as a backup when asked.
import { after, test } from "node:test";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { autocommit } from "../service/history.mjs";
import { check } from "./common.mjs";

const dir = mkdtempSync(join(tmpdir(), "caad-history-"));
after(() => rmSync(dir, { recursive: true, force: true }));
const git = (cwd, ...args) => execFileSync("git", ["-C", cwd, "-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();
const until = async (what, f) => { for (let i = 0; i < 100; i++) { if (f()) return; await new Promise((r) => setTimeout(r, 50)); } throw new Error(`waited for: ${what}`); };

function workspace(name) {
  const root = join(dir, name), remote = join(dir, `${name}.git`);
  mkdirSync(root);
  git(dir, "init", "-q", "--bare", "-b", "main", remote);
  git(root, "init", "-q", "-b", "main");
  git(root, "config", "user.name", "t"); git(root, "config", "user.email", "t@example.com");
  writeFileSync(join(root, "a.py"), "a = 1\n");
  git(root, "add", "-A"); git(root, "commit", "-qm", "start");
  git(root, "remote", "add", "origin", remote); git(root, "push", "-qu", "origin", "main");
  const lines = [];
  const files = { root, revision: async () => readFileSync(join(root, "a.py"), "utf8") };
  return { root, remote, lines, start: (o) => autocommit(files, { quietMs: 50, everyMs: 20, pushEveryMs: 50, retryMs: 200, log: (l) => lines.push(l), ...o }), head: (d) => git(d, "rev-parse", "main") };
}

test("a change is committed and, with push, on the remote", async () => {
  const w = workspace("on"), stop = w.start({ push: true });
  try {
    writeFileSync(join(w.root, "a.py"), "a = 2\n");
    await until("the push", () => git(w.remote, "log", "--format=%s", "-1", "main") === "Update a.py");
    check(w.head(w.root) === w.head(w.remote), "the same version on both");
    git(w.root, "commit", "-q", "--allow-empty", "-m", "by hand");
    await until("a commit made by hand", () => w.head(w.root) === w.head(w.remote));
  } finally { stop(); }
});

test("without push nothing leaves the computer", async () => {
  const w = workspace("off"), before = w.head(w.remote), stop = w.start();
  try {
    writeFileSync(join(w.root, "a.py"), "a = 2\n");
    await until("the commit", () => git(w.root, "log", "--format=%s", "-1") === "Update a.py");
    await new Promise((r) => setTimeout(r, 300));
    check(w.head(w.remote) === before, "the remote is as it was");
  } finally { stop(); }
});

test("offline: said once, commits go on, pushed when the remote is back", async () => {
  const w = workspace("offline");
  renameSync(w.remote, `${w.remote}-away`);
  const stop = w.start({ push: true });
  try {
    writeFileSync(join(w.root, "a.py"), "a = 2\n");
    await until("the failure", () => w.lines.some((l) => /Couldn't push/.test(l)));
    await new Promise((r) => setTimeout(r, 600));
    check(w.lines.filter((l) => /Couldn't push/.test(l)).length === 1, "one message", w.lines);
    renameSync(`${w.remote}-away`, w.remote);
    await until("the push", () => w.head(w.root) === w.head(w.remote));
  } finally { stop(); }
});

test("never by force: a remote with other commits is left alone", async () => {
  const w = workspace("diverged"), other = join(dir, "other");
  git(dir, "clone", "-q", w.remote, other);
  git(other, "commit", "-q", "--allow-empty", "-m", "elsewhere"); git(other, "push", "-q");
  const theirs = w.head(w.remote), stop = w.start({ push: true });
  try {
    writeFileSync(join(w.root, "a.py"), "a = 2\n");
    await until("the refusal", () => w.lines.some((l) => /Couldn't push/.test(l)));
    check(w.head(w.remote) === theirs, "the remote keeps its commit");
  } finally { stop(); }
});

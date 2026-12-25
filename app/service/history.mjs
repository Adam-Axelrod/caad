// The workspace's history: when it is a git repository of its own, changes are committed once it has been quiet for a while.
// Nothing is pushed.
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

export function autocommit(files, { quietMs = 60_000, everyMs = 10_000, log = console.log } = {}) {
  const git = (...args) => run("git", ["-C", files.root, ...args], { maxBuffer: 1 << 26 });
  let seen = null, since = 0, committed = null, busy = false;
  const tick = async () => {
    if (busy || !existsSync(join(files.root, ".git")) || existsSync(join(files.root, ".git", "index.lock"))) return;
    busy = true;
    try {
      const revision = await files.revision();
      if (revision !== seen) { seen = revision; since = Date.now(); return; }
      if (revision === committed || Date.now() - since < quietMs) return;
      await git("add", "-A");
      const changed = (await git("diff", "--cached", "--name-only")).stdout.trim().split("\n").filter(Boolean);
      if (changed.length) {
        await git("commit", "-q", "-m", `Update ${changed.slice(0, 3).join(", ")}${changed.length > 3 ? ` and ${changed.length - 3} more` : ""}`);
        log(`Committed ${changed.length} changed file(s)`);
      }
      committed = revision;
    } catch (e) { log(`Couldn't commit the workspace: ${String(e.stderr || e.message).trim()}`); committed = seen; }
    finally { busy = false; }
  };
  const timer = setInterval(tick, everyMs);
  return () => clearInterval(timer);
}

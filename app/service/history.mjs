// The workspace's history: when it is a git repository of its own, changes are committed once it has been quiet for a while.
// With `push`, the commits also go to the branch's own remote (a backup), never by force: what the remote has and this
// computer doesn't is left for a person to sort out.
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

export function autocommit(files, { quietMs = 60_000, everyMs = 10_000, push = false, pushEveryMs = 60_000, retryMs = 300_000, log = console.log } = {}) {
  const git = (...args) => run("git", ["-C", files.root, ...args], { maxBuffer: 1 << 26 });
  // Never waits for a password or a key's passphrase: there is nobody to type it.
  const env = { ...process.env, GIT_TERMINAL_PROMPT: "0", GIT_SSH_COMMAND: process.env.GIT_SSH_COMMAND ?? "ssh -o BatchMode=yes -o ConnectTimeout=15" };
  let nextPush = 0, problem = null;
  const backup = async () => { // whatever isn't on the remote yet: also commits made by hand, or while offline
    if (!push || Date.now() < nextPush) return;
    nextPush = Date.now() + pushEveryMs;
    try {
      const ahead = Number((await git("rev-list", "--count", "@{upstream}..HEAD")).stdout);
      if (ahead) {
        await run("git", ["-C", files.root, "push", "--quiet"], { env, timeout: 120_000 });
        log(`Pushed ${ahead} commit(s)`);
      }
      problem = null;
    } catch (e) {
      const now = String(e.stderr || e.message).trim();
      if (now !== problem) log(`Couldn't push the workspace, trying again every ${Math.round(retryMs / 60_000)} minutes: ${now}`); // once, not every time
      problem = now;
      nextPush = Date.now() + retryMs;
    }
  };
  let seen = null, since = 0, committed = null, busy = false;
  const tick = async () => {
    if (busy || !existsSync(join(files.root, ".git")) || existsSync(join(files.root, ".git", "index.lock"))) return;
    busy = true;
    try {
      const revision = await files.revision();
      if (revision !== seen) { seen = revision; since = Date.now(); return; }
      if (Date.now() - since < quietMs) return;
      if (revision === committed) { await backup(); return; }
      await git("add", "-A");
      const changed = (await git("diff", "--cached", "--name-only")).stdout.trim().split("\n").filter(Boolean);
      if (changed.length) {
        await git("commit", "-q", "-m", `Update ${changed.slice(0, 3).join(", ")}${changed.length > 3 ? ` and ${changed.length - 3} more` : ""}`);
        log(`Committed ${changed.length} changed file(s)`);
      }
      committed = revision;
      if (changed.length && !problem) nextPush = 0; // a new version goes at once
      await backup();
    } catch (e) { log(`Couldn't commit the workspace: ${String(e.stderr || e.message).trim()}`); committed = seen; }
    finally { busy = false; }
  };
  const timer = setInterval(tick, everyMs);
  return () => clearInterval(timer);
}

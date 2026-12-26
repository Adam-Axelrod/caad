// The service's settings: ~/.config/caad/config.json (workspace, port) and the access token beside it.
// CAAD_CONFIG names another folder (the tests use one). cli.py reads the same files.
import { randomBytes } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

export function loadConfig() {
  const dir = process.env.CAAD_CONFIG ?? join(homedir(), ".config", "caad");
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const file = join(dir, "config.json"), tokenFile = join(dir, "token");
  const given = existsSync(file) ? JSON.parse(readFileSync(file, "utf8")) : {};
  if (!existsSync(tokenFile)) writeFileSync(tokenFile, randomBytes(24).toString("base64url") + "\n", { mode: 0o600 });
  return {
    port: 7350,
    interfaces: ["tailscale0"], // besides this computer itself: the network interfaces to listen on
    autocommit: true, // when the workspace is a git repository
    autopush: false, // and push the commits to the branch's remote
    ...given,
    workspace: resolve((given.workspace ?? "~/cad-models").replace(/^~(?=\/|$)/, homedir())),
    token: readFileSync(tokenFile, "utf8").trim(),
  };
}

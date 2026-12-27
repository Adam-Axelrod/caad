// PlaneGCS for the native kernel (kernel_native.py): one JSON line of primitives in, one JSON line out.
import { createInterface } from "node:readline";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { loadSolver } from "../src/gcs-solve.ts";

console.log = () => {}; // PlaneGCS prints about redundant constraints, and stdout is only for replies
const solver = await loadSolver(readFileSync(fileURLToPath(import.meta.resolve("@salusoft89/planegcs/dist/planegcs_dist/planegcs.wasm"))));
for await (const line of createInterface({ input: process.stdin })) {
  let reply;
  try { reply = { result: solver.solve(line) }; }
  catch (e) { reply = { error: String(e?.message ?? e) }; }
  process.stdout.write(JSON.stringify(reply) + "\n");
  if (/^Aborted/.test(reply.error ?? "")) process.exit(1); // it can't be used after that: the next sketch gets a new one
}

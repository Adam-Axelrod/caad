// PlaneGCS for the native kernel (kernel_native.py): one JSON line of primitives in, one JSON line out.
import { createInterface } from "node:readline";
import { loadSolver } from "../src/gcs-solve.ts";

console.log = () => {}; // PlaneGCS prints about redundant constraints, and stdout is only for replies
const solver = await loadSolver();
for await (const line of createInterface({ input: process.stdin })) {
  let reply;
  try { reply = { result: solver.solve(line) }; }
  catch (e) { reply = { error: String(e?.message ?? e) }; }
  process.stdout.write(JSON.stringify(reply) + "\n");
}

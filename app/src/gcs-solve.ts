// Solving sketches with PlaneGCS (WebAssembly). The kernel registers `solve` with Pyodide as the module
// `caad_gcs`, so Python's caad module solves constrained sketches at every build (docs/06-sketches.md).
// Shared by the kernel worker and the Node tests.
import { GcsWrapper, init_planegcs_module } from "@salusoft89/planegcs";

const PAGES = 4096; // 64 kB each: 256 MB, taken from the system only as it is used

/** The module with more memory. As published it has 21 MB and can't grow, too little for a sketch of a few hundred curves. */
function roomier(wasm: Uint8Array): Uint8Array {
  const b = wasm.slice();
  const leb = (i: number): [number, number] => {
    let v = 0, s = 0, x: number;
    do { x = b[i++]; v |= (x & 127) << s; s += 7; } while (x > 127);
    return [v, i];
  };
  for (let i = 8; i < b.length;) {
    const [size, at] = leb(i + 1);
    if (b[i] === 5) { // the memory section: one memory, with a minimum and a maximum of two bytes each
      const [min, second] = leb(at + 2), [max, end] = leb(second);
      if (b[at] === 1 && b[at + 1] === 1 && second === at + 4 && end === at + 6 && min === max && min < PAGES)
        for (const k of [at + 2, second]) { b[k] = (PAGES & 127) | 128; b[k + 1] = PAGES >> 7; }
      break;
    }
    i = at + size;
  }
  return b;
}

/** Load PlaneGCS. `wasm`: where planegcs.wasm is served, or its bytes (in Node). */
export async function loadSolver(wasm: string | Uint8Array) {
  const bytes = typeof wasm === "string" ? new Uint8Array(await (await fetch(wasm)).arrayBuffer()) : wasm;
  const compiled = await WebAssembly.compile(roomier(bytes) as BufferSource);
  const mod = await init_planegcs_module({
    instantiateWasm(imports: WebAssembly.Imports, done: (instance: WebAssembly.Instance, module: WebAssembly.Module) => void) {
      void WebAssembly.instantiate(compiled, imports).then((instance) => done(instance, compiled));
      return {};
    },
  } as unknown as Parameters<typeof init_planegcs_module>[0]);
  return {
    /**
     * Primitives in PlaneGCS's JSON form → JSON with `status` (0 success, 1 converged, 2 failed, 3 invalid),
     * `dof` (degrees of freedom left), `conflicting` and `redundant` constraint ids, and the solved `primitives`.
     */
    solve(json: string): string {
      const gcs = new GcsWrapper(new mod.GcsSystem());
      try {
        gcs.push_primitives_and_params(JSON.parse(json));
        const status = gcs.solve();
        gcs.apply_solution();
        return JSON.stringify({
          status, dof: gcs.gcs.dof(),
          conflicting: gcs.get_gcs_conflicting_constraints(), redundant: gcs.get_gcs_redundant_constraints(),
          primitives: gcs.sketch_index.get_primitives(),
        });
      } finally {
        gcs.destroy_gcs_module();
      }
    },
  };
}

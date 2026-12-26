// The Fusion importer (service/fusion_import.py, docs/13) on a small decoded design; needs the PC service's Python.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const at = (p) => fileURLToPath(new URL(p, import.meta.url));
const python = at("../service/.venv/bin/python");

test("a Fusion design comes across with its timeline", { skip: !existsSync(python) && "no service/.venv (service/setup.sh)" }, () => {
  const out = JSON.parse(execFileSync(python, [at("fusion.py")], { encoding: "utf8", env: { ...process.env, CAAD_NODE: process.execPath } }).trim().split("\n").at(-1));
  const src = out.files.test_plate;
  assert.match(src, /^width = 40\nhalf = width \/ 2$/m, "parameters in the order they need each other, formulas kept");
  assert.match(src, /with BuildPart\(\) as base_plate:/, "the part has the body's name");
  assert.match(src, /c\.length\(line1, width\)/);
  assert.match(src, /\.moved\(Location\(\(0, 0, 2\)\)\), amount=10\)/, "a negative second side starts along the first");
  assert.match(src, /amount=7, mode=Mode\.SUBTRACT/);
  assert.match(src, /chamfer\(edges_of\(base_plate, sk\d, .*, length=1\)/, "its edges are given by the sketch curves that made them");
  assert.match(src, /regions\(sk\d, \[|sk\d\.sketch/, "regions are given by the curves around them");
  assert.doesNotMatch(src, /regions\(sk\d, \(/, "not by points");
  const steps = Object.fromEntries(out.steps.map(([name, state, notes]) => [name, [state, notes.join()]]));
  assert.deepEqual(["Sketch1", "Extrude1", "Extrude2", "Chamfer1"].map((n) => steps[n][0]), ["ok", "ok", "ok", "ok"], out.report);
  assert.match(steps.Sketch1[1], /c\.horizontal\(line2\) \(the drawing doesn't satisfy it\)/, "a constraint that doesn't hold is reported");
  assert.match(out.report, /MISSING Sweep1/, "so is a step it can't write");
  assert.equal(out.result[0][3], true, out.report);
  const box = out.box;
  assert.match(box.src, /shell\(box\.faces\(\)\.sort_by\(Axis\.Z\)\[-1\], thickness=2\)/, "a shell, by its open face");
  assert.match(box.src, /point1 = c\.point\(.*\n[^]*c\.coincident\(point\d, circle1\.center\)/, "holes at points of the sketch, one on a circle's centre");
  assert.match(box.src, /with Locations\(\*points\(sk2, point1, point2\)\):\n        drilled_hole\(radius=1\.25, depth=1\)/, "a blind hole with its drill point");
  assert.match(box.src, /fillet\(edges_of\(box, sk1, [^)]*\), radius=5\)/, "a fillet, whose radius is in its section");
  assert.match(box.src, /plane_on\(Plane\.XY, facing\(box, Axis\.Z\)\.sort_by\(Axis\.Z\)\[0\]\)/, "a sketch on the inside floor follows it");
  assert.match(box.src, /\*points\(sk2, point3\)\):\n        CounterBoreHole\(radius=1\.5, counter_bore_radius=3, counter_bore_depth=1\)/);
  assert.match(box.src, /CounterSinkHole\(radius=1\.5, counter_sink_radius=3, counter_sink_angle=90\)/);
  assert.match(box.src, /points\(sk\d, reverse=True\)/, "drilled from below: the other way");
  assert.deepEqual(box.steps.map((s) => s[1]).join(), "ok,ok,ok,ok,ok,ok,ok,partly", out.report);
  assert.equal(box.result[0][3], true, JSON.stringify(box.result));
  assert.equal(Math.round(out.wider[0]), 60, "changing the parameter changes the part");
});

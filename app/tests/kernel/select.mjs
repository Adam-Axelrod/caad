// Selection info and selector suggestions (caad_kernel.py's select and resolve): what the user picked in
// the view becomes a selector expression that finds the same faces or edges again.
import { describe, test } from "node:test";
import { call, check, example, js, py } from "./env.mjs";

const S = `_current["shape"]`;
/** Build `file`, pick with Python (`[kind, indices]`), and return select()'s answer for the pick. */
const pick = (file, code) => {
  call("run", example(file), file);
  const [kind, idx] = js(py.runPython(code));
  return { kind, idx, ...call("select", kind, idx) };
};
const resolves = (s) => JSON.stringify(call("resolve", s.kind, s.selectors[0].expr)) === JSON.stringify(s.idx);

describe("select", () => {
  test("the highest face", () => {
    const s = pick("bracket.py", `fs=${S}.faces(); ["face", [max(range(len(fs)), key=lambda i: fs[i].center().Z)]]`);
    check(s.items.length === 1 && s.items[0].type === "PLANE" && s.items[0].area === 480 && JSON.stringify(s.items[0].normal) === "[0,0,1]", "its info", s.items);
    check(s.selectors[0].expr === "bracket.faces().sort_by(Axis.Z)[-1]" && !s.selectors[0].fragile, s.selectors[0].expr);
    check(resolves(s), "the selector finds it again");
  });

  test("measure: the distance and angle between two picks, totals of several", () => {
    call("run", example("bracket.py"), "bracket.py");
    // The base plate's top and bottom faces (horizontal, the bottom at z = 0, the plate 8 thick).
    const [top, bottom, wall] = js(py.runPython(`fs=${S}.faces(); flat=[i for i,f in enumerate(fs) if f.geom_type.name=="PLANE"]
z=lambda i: fs[i].center().Z
[min([i for i in flat if abs(fs[i].normal_at().Z) > 0.99 and z(i) > 1], key=z), min(flat, key=z), [i for i in flat if abs(fs[i].normal_at().Y) > 0.99][0]]`));
    let m = call("measure", [{ kind: "face", index: top }, { kind: "face", index: bottom }]);
    check(m.distance === 8 && m.angle === 0 && m.total_area > 0, "two parallel faces: 8 apart, at 0°, their total area", m);
    m = call("measure", [{ kind: "face", index: bottom }, { kind: "face", index: wall }]);
    check(m.angle === 90, "a floor and a wall: 90°", m);
    const [edges, total] = js(py.runPython(`es=${S}.edges(); v=[i for i,e in enumerate(es) if e.geom_type.name=="LINE" and abs(e.tangent_at(0).Z)>0.99][:2]
[v, round(sum(es[i].length for i in v), 3)]`));
    m = call("measure", edges.map((index) => ({ kind: "edge", index })));
    check(m.angle === 0 && m.total_length === total && m.distance > 0, "two vertical edges: parallel, their lengths added, some distance apart", { m, total });
    check(JSON.stringify(call("measure", [{ kind: "face", index: top }])) === "{}", "one pick: nothing to measure between");
  });

  // Two holes, the picked one smaller: by length it is "the shortest circle", until the sizes change.
  const plate = (r1, r2, chamfer = "") => `from build123d import *
from caad import Constrained, edges_of

with BuildPart() as plate:
    with BuildSketch(Plane.XY, mode=Mode.PRIVATE) as sk1:
        with Constrained() as c:
            line1 = c.line((-20, -10), (20, -10))
            line2 = c.line((20, -10), (22, 10))
            line3 = c.line((22, 10), (-20, 10))
            line4 = c.line((-20, 10), (-20, -10))
            circle1 = c.circle((-10, 0), ${r1})
            circle2 = c.circle((10, 0), ${r2})
    extrude(sk1.sketch, amount=5)
${chamfer}`;
  const pick2 = (src, code) => {
    call("run", src, "cup.py");
    const idx = js(py.runPython(code));
    return { idx, kind: "face", ...call("select", "face", idx) };
  };
  const picks = (src, code) => {
    const r = call("run", src, "plate.py");
    check(r.ok, "it builds", r.error);
    const idx = js(py.runPython(`es=${S}.edges(); [i for i,e in enumerate(es) if ${code}]`));
    return { idx, kind: "edge", ...call("select", "edge", idx) };
  };

  test("edges a sketch's curves made: named by the curves, and the same edges after a size change", () => {
    const rim = 'e.geom_type.name=="CIRCLE" and e.center().X < 0 and e.center().Z > 4';
    const s = picks(plate(2, 3), rim);
    const expr = s.selectors[0].expr;
    check(!call("select", "edge", s.idx, true).selectors.some((x) => x.expr.startsWith("edges_of(")), "not where one edge is needed (c.project)");
    check(expr === "edges_of(plate, sk1, circle1).sort_by(Axis.Z)[-1]" && !s.selectors[0].fragile && resolves(s), "a hole's top rim", s.selectors);
    const cut = (r1, r2) => {
      const r = call("run", plate(r1, r2, `    chamfer(${expr}, length=1)\n`), "plate.py");
      check(r.ok, "the chamfer builds", r.error);
      return js(py.runPython(`[[round(e.arc_center.X), round(e.radius, 3)] for e in ${S}.edges() if e.geom_type.name=="CIRCLE" and e.center().Z > 4.5]`)).sort((a, b) => a[0] - b[0]);
    };
    check(JSON.stringify(cut(2, 3)) === "[[-10,3],[10,3]]", "chamfered: 2 + 1", cut(2, 3));
    check(JSON.stringify(cut(4, 3)) === "[[-10,5],[10,3]]", "still that hole when it's the larger one");
  });

  test("the floor inside a pocket: the lowest face that looks up", () => {
    const cup = "from build123d import *\n\nwith BuildPart() as cup:\n    Box(40, 30, 20)\n    with Locations((0, 0, 10)):\n        Box(32, 24, 30, mode=Mode.SUBTRACT)\n";
    const s = pick2(cup, `fs=${S}.faces(); [i for i,f in enumerate(fs) if abs(f.center().Z + 5) < 1e-6]`);
    check(s.selectors[0].expr === "facing(cup, Axis.Z).sort_by(Axis.Z)[0]" && !s.selectors[0].fragile && resolves(s), "not by its number among all levels", s.selectors);
  });

  test("a flat face isn't found by where its middle is across its normal", () => {
    const plate = "from build123d import *\n\nwith BuildPart() as plate:\n    Box(40, 30, 10)\n    with Locations((0, -10, 5)):\n        Box(4, 4, 4, align=(Align.CENTER, Align.CENTER, Align.MIN))\n";
    const s = pick2(plate, `fs=${S}.faces(); [i for i,f in enumerate(fs) if abs(f.center().Z - 5) < 1e-6 and f.area > 500]`);
    check(s.selectors[0].expr === "facing(plate, Axis.Z).sort_by(Axis.Z)[0]" && resolves(s), "the lowest that looks up, not the one furthest along Y", s.selectors);
  });

  test("edges_of: corners, a rim seen from its side, a curve without edges", () => {
    call("run", plate(2, 3), "plate.py");
    const n = (code) => js(py.runPython(`from caad import edges_of
[len(${code})]`))[0];
    py.runPython(`plate, sk1 = _current["ns"]["plate"], _current["ns"]["sk1"]
line1, line2, circle1 = (_current["ns"][k] for k in ("line1", "line2", "circle1"))`);
    check(n("edges_of(plate, sk1, line1)") === 2, "a line: top and bottom");
    check(n("edges_of(plate, sk1, line1.end, line2.end)") === 2, "points: the edges running up from them");
    check(n("edges_of(plate, sk1, [line1, circle1])") === 4, "a list");
    // A hole through the front wall: seen from sk1 its rim lies on line1, but the line didn't make it.
    const side = plate(2, 3, `    with BuildSketch(Plane.XZ.offset(10), mode=Mode.PRIVATE) as sk2:
        with Constrained() as c:
            circle3 = c.circle((0, 2.5), 1)
    extrude(sk2.sketch, amount=-3, mode=Mode.SUBTRACT)
    chamfer(edges_of(plate, sk2, circle3).sort_by(Axis.Y)[0], length=0.3)
    assert len(edges_of(plate, sk1, line1)) == 2, len(edges_of(plate, sk1, line1))
`);
    const r = call("run", side, "plate.py");
    check(r.ok, "in its own part's block it sees the part as it is now, and a hole's rim isn't the wall line's", r.error);
    const bad = call("run", plate(2, 3, "    with Locations((-10, 0)):\n        Hole(3)\n    chamfer(edges_of(plate, sk1, circle1), length=0.5)\n"), "plate.py");
    check(!bad.ok && /no edge made by Circle/.test(bad.error.message), "cut away by a larger hole: says so", bad.error);
  });

  test("two front vertical edges: a group", () => {
    const s = pick("bracket.py", `es=${S}.edges(); ["edge", [i for i,e in enumerate(es) if e.geom_type.name=="LINE" and abs(e.tangent_at(0).Z)>0.99 and e.center().Y < -19]]`);
    check(s.idx.length === 2 && s.items.every((it) => it.type === "LINE" && it.length === 8), "two 8 mm lines", s.items);
    check(s.selectors[0].expr === "bracket.edges().filter_by(Axis.Z).group_by(Axis.Y)[0]", s.selectors[0].expr);
    check(resolves(s), "the selector finds both again");
  });

  test("the hole walls: cylinders with radius and axis", () => {
    const s = pick("bracket.py", `fs=${S}.faces(); ["face", [i for i,f in enumerate(fs) if f.geom_type.name=="CYLINDER" and f.area < 300]]`);
    check(s.idx.length === 3 && s.items.every((it) => it.type === "CYLINDER" && it.radius === 5 && it.axis), "three cylinders, radius 5", s.items);
    check(s.selectors[0].expr === "bracket.faces().filter_by(GeomType.CYLINDER)" && resolves(s), s.selectors[0].expr);
  });

  test("a bolt-hole circle on the pump body: only fragile selectors", () => {
    const s = pick("pump_body.py", `es=${S}.edges(); c=[i for i,e in enumerate(es) if e.geom_type.name=="CIRCLE" and abs(e.radius-2.25)<0.01 and e.center().Z>34]; ["edge", c[:1]]`);
    check(s.items[0].type === "CIRCLE" && s.items[0].radius === 2.25, "a circle, radius 2.25", s.items);
    check(s.selectors.length > 0 && s.selectors.every((x) => x.fragile) && resolves(s), "fragile, but it resolves", s.selectors);
  });

  test("all four bolt holes", () => {
    const s = pick("pump_body.py", `fs=${S}.faces(); ["face", [i for i,f in enumerate(fs) if f.geom_type.name=="CYLINDER" and f.area < 600]]`);
    check(s.idx.length === 4 && s.selectors[0].expr === "pump_body.faces().filter_by(GeomType.CYLINDER).group_by(SortBy.AREA)[0]" && resolves(s), s.selectors[0]?.expr);
  });
});

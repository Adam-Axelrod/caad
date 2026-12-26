"""tests/fusion.test.mjs: a small decoded design (as cadmpeg writes one), imported. Prints JSON."""
import io, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "service"))
import fusion_import as fi
from kernel_native import load
from build123d import Align, Axis, Box, Cylinder, Pos, chamfer, export_step

kernel = load()
XY = {"origin": dict(x=0, y=0, z=0), "x_axis": dict(x=1, y=0, z=0), "z_axis": dict(x=0, y=0, z=1)}
ent = lambda i: {"kind": "entity", "value": i}
param = lambda i, name, value, text, owner=None, refs=(): {"id": i, "scope": "f3d:model:product-definition#root", "name": name, **({"owner": owner} if owner else {}),
    "kind": {"kind": "quantity", "value": {"length": 1, "angle": 0}}, "value": {"kind": "number", "value": value},
    "definition": {"kind": "expression", "value": {"kind": "neutral", "value": {"text": text, "refs": [{"target": {"kind": "parameter", "value": r}} for r in refs]}}}}
curve = lambda i, kind, v: {"id": i, "sketch": "s1", "definition": {"kind": "free", "value": {"kind": kind, "value": v}}, "construction": False}
uv = lambda u, v: {"u": u, "v": v}
corners = [(0, 0), (40, 0), (40, 20), (0, 20)]
lines = [curve(f"l{i}", "line", {"start": uv(*corners[i]), "end": uv(*corners[(i + 1) % 4])}) for i in range(4)]
points = [{"id": f"p{i}", "sketch": "s1", "definition": {"kind": "free", "value": {"kind": "point", "value": uv(*corners[i])}},
           "roles": [{"of": f"l{i}"}, {"of": f"l{(i + 3) % 4}"}]} for i in range(4)]
hole = curve("h", "circle", {"center": uv(10, 10), "radius": 3})
rel = lambda i, kind, v: {"id": i, "sketch": "s1", "relation": {"kind": kind, "value": v}}
region = lambda outer, *holes: {"target": {"kind": "sketch_region", "value": {"sketch": "s1", "region": {"outer": [{"entity": e} for e in outer], "holes": [[{"entity": h}] for h in holes]}}}}
named = lambda *p: {"picks": {"kind": "named", "value": list(p)}}
amount = lambda i, kind="parameter": {"kind": "amount", "value": {"kind": kind, "value": i}}
feature = lambda i, kind, v: {"id": i, "name": i, "definition": {"operation": {"kind": kind, "value": v}}}
extrude = lambda i, profile, start, end, op, reversed=False: feature(i, "extrude", {"profile": profile, "direction": {"kind": "profile_normal", "reversed": {"value": reversed}},
    "origin": {"kind": "profile_plane"}, "span": {"kind": "between", "start": start, "end": end}, "output": {"body": {"kind": "solid"}, "boolean": op}})
at_origin = {"kind": "at_origin"}
timeline = ["Sketch1", "Extrude1", "Extrude2", "Chamfer1", "Sweep1"]
doc = {
    "geometry": {"bodies": [{"id": "b1", "kind": "solid", "name": "Base Plate"}]},
    "model": {"occurrences": [], "product_definitions": [{"id": "f3d:model:product-definition#root"}]},
    "design": {
        "parameters": [param("u2", "Half", 20, "$0 / 2", refs=["u1"]), param("u1", "Width", 40, "40[mm]"), param("d1", "d1", 40, "$0", {"value": "Sketch1"}, ["u1"]),
                       param("d2", "d2", 20, "$0", {"value": "Sketch1"}, ["u2"]), param("d3", "d3", 6, "6[mm]", {"value": "Sketch1"}),
                       param("d4", "d4", 12, "12[mm]", {"value": "Extrude1"}), param("d5", "d5", -2, "-2[mm]", {"value": "Extrude1"}),
                       param("d6", "d6", 7, "7[mm]", {"value": "Extrude2"}), param("d7", "d7", 1, "1[mm]", {"value": "Chamfer1"})],
        "sketches": [{"id": "s1", "owner": "Sketch1", "plane": {"resolved": XY}}],
        "sketch_entities": [*lines, hole, *points],
        "sketch_constraints": [rel("k1", "horizontal", {"a": ent("l0")}), rel("k2", "vertical", {"a": ent("l1")}), rel("k3", "horizontal", {"a": ent("l2")}),
                               rel("k4", "vertical", {"a": ent("l3")}), rel("k5", "parallel", {"a": ent("l0"), "b": ent("l2")}),
                               rel("k6", "coincident", {"a": ent("p0"), "b": {"kind": "frame", "value": "origin"}}),
                               rel("k7", "distance", {"a": ent("p0"), "b": ent("p1"), "along": {"kind": "aligned"}, "value": {"kind": "parameter", "value": "d1"}}),
                               rel("k8", "distance", {"a": ent("p1"), "b": ent("p2"), "along": {"kind": "aligned"}, "value": {"kind": "parameter", "value": "d2"}}),
                               rel("k9", "radial", {"of": "h", "measure": "diameter", "value": {"kind": "parameter", "value": "d3"}}),
                               rel("k10", "horizontal", {"a": ent("l1")})],  # wrong: the drawing doesn't satisfy it
        "features": [feature("Sketch1", "sketch", {}),
                     extrude("Extrude1", named(region(["l0", "l1", "l2", "l3"], "h"), region(["h"])), amount("d5"), amount("d4"), {"kind": "new_body"}),
                     extrude("Extrude2", named(region(["h"])), at_origin, amount("d6"), {"kind": "apply", "op": {"kind": "cut"}, "targets": {"kind": "all"}}),
                     feature("Chamfer1", "chamfer", {"sets": [{"edges": {"picks": {"kind": "named", "value": [{"witness": {"point": dict(x=0, y=0, z=5),
                         "endpoints": [dict(x=0, y=0, z=2), dict(x=0, y=0, z=12)]}}]}}, "size": {"kind": "distance", "value": {"kind": "parameter", "value": "d7"}}}]}),
                     feature("Sweep1", "sweep", {})],
        "containers": [{"kind": "ordered", "value": {"kind": "timeline", "members": [{"kind": "feature", "value": t} for t in timeline]}}]}}
corner = (Align.MIN, Align.MIN, Align.MIN)
solid = Pos(0, 0, 2) * Box(40, 20, 10, align=corner) - Pos(10, 10, 0) * Cylinder(3, 7, align=(Align.CENTER, Align.CENTER, Align.MIN))
solid = chamfer(solid.edges().filter_by(Axis.Z).group_by(Axis.X)[0].sort_by(Axis.Y)[0], 1)
export_step(solid, path := os.path.join(__import__("tempfile").gettempdir(), "fusion.step"))
files, designs = fi.convert(kernel, doc, open(path, "rb").read(), "Test Plate")
source = files["test_plate"]
wider = kernel.run(source.replace("width = 40", "width = 60"), "designs/test_plate.py")
wide = wider["ok"] and [*kernel._current["shape"].bounding_box().size]

# A hollow box: a shell, blind holes at sketch points, a counterbore and a countersink placed without a sketch
import math
from build123d import Cone, fillet
at = lambda x, y, z: dict(x=x, y=y, z=z)
deg = lambda i, v: {**param(i, i, math.radians(v), f"{v}[deg]", {"value": "Hole1"}), "kind": {"kind": "quantity", "value": {"length": 0, "angle": 1}}}
par = lambda i: {"kind": "parameter", "value": i}
face = lambda o, n: {"witness": {"surface": {"kind": "plane", "origin": o, "normal": n}}}
of = lambda i, sketch, kind, v, **more: {**curve(i, kind, v), "sketch": sketch, **more}
def hole_at(name, positions, start, down, diameter, extent, head, bottom):
    return feature(name, "hole", {"positions": positions, "start": named(start), "direction": {"resolved": down}, "extent": extent, "targets": {"kind": "all"},
        "shape": {"kind": "bore", "diameter": par(diameter), "head": head, "bottom": bottom}})
placed = lambda *q: {"kind": "placed", "value": [{"resolved": p} for p in q]}
tip = {"kind": "drill_point", "value": {"angle": par("a118"), "depth_to": "shoulder"}}
rect = [(0, 0), (40, 0), (40, 30), (0, 30)]
features = [feature("S1", "sketch", {}), extrude("E1", named(region([f"r{i}" for i in range(4)])), at_origin, amount("h20"), {"kind": "new_body"}),
            feature("Fillet1", "fillet", {"sets": [{"section": {"size": {"kind": "radius", "value": par("r5")}, "profile": {"kind": "circular"}}, "edges": named(*(
                {"witness": {"point": at(x, y, 10), "endpoints": [at(x, y, 0), at(x, y, 20)]}} for x, y in rect))}]}),
            feature("Shell1", "shell", {"removed": named(face(at(20, 15, 20), at(0, 0, 1))), "thickness": {"kind": "one_side", "value": {"value": par("t2"), "side": {"kind": "inside"}}}, "faces": []}),
            feature("S2", "sketch", {}),
            hole_at("Hole1", {"kind": "points", "value": {"points": named(*({"target": {"kind": "sketch_entity", "value": q}} for q in ("q1", "q2")))}},
                    face(at(20, 15, 2), at(0, 0, 1)), at(0, 0, -1), "w25", amount("one"), {"kind": "plain"}, tip),
            hole_at("Hole2", {"kind": "points", "value": {"points": named({"target": {"kind": "sketch_entity", "value": "q3"}})}}, face(at(20, 15, 2), at(0, 0, 1)), at(0, 0, -1), "w3", {"kind": "through_all"}, {"kind": "counterbore", "value": {"diameter": par("w6"), "depth": par("one")}}, tip),
            hole_at("Hole3", placed(at(20, 22, 0)), face(at(20, 15, 0), at(0, 0, 1)), at(0, 0, 1), "w3", {"kind": "through_all"}, {"kind": "countersink", "value": {"diameter": par("w6"), "angle": par("a90")}}, tip)]
doc2 = {**doc, "geometry": {"bodies": [{"id": "b2", "kind": "solid", "name": "Box"}]}, "design": {
    "parameters": [param(i, i, v, f"{v}[mm]", {"value": "S1"}) for i, v in (("h20", 20), ("t2", 2), ("w25", 2.5), ("one", 1), ("w3", 3), ("w6", 6), ("r5", 5))] + [deg("a118", 118), deg("a90", 90)],
    "sketches": [{"id": "s1", "owner": "S1", "plane": {"resolved": XY}}, {"id": "s2", "owner": "S2", "plane": {"resolved": {**XY, "origin": at(0, 0, 2)}}}],
    "sketch_entities": [curve(f"r{i}", "line", {"start": uv(*rect[i]), "end": uv(*rect[(i + 1) % 4])}) for i in range(4)] + [
        of("k", "s2", "circle", {"center": uv(32, 15), "radius": 4}), of("q1", "s2", "point", uv(8, 15)), of("q2", "s2", "point", uv(32, 15), roles=[{"of": "k"}]), of("q3", "s2", "point", uv(20, 8))],
    "sketch_constraints": [], "features": features,
    "containers": [{"kind": "ordered", "value": {"kind": "timeline", "members": [{"kind": "feature", "value": f["id"]} for f in features]}}]}}
low, high = (Align.CENTER, Align.CENTER, Align.MIN), (Align.CENTER, Align.CENTER, Align.MAX)
block = lambda x, y, z, r: fillet((b := Box(x, y, z, align=corner)).edges().filter_by(Axis.Z), r)
box = block(40, 30, 20, 5) - Pos(2, 2, 2) * block(36, 26, 18, 3)
for x in (8, 32):
    box -= Pos(x, 15, 1) * Cylinder(1.25, 1, align=low)
    box -= Pos(x, 15, 1) * Cone(0, 1.25, 1.25 / math.tan(math.radians(59)), align=high)
box = box - Pos(20, 8, 0) * Cylinder(1.5, 2, align=low) - Pos(20, 8, 1) * Cylinder(3, 1, align=low) - Pos(20, 22, 0) * Cylinder(1.5, 2, align=low)
box -= Pos(20, 22, 0) * Cone(3, 1, 2, align=low)
export_step(box, path)
files2, designs2 = fi.convert(kernel, doc2, open(path, "rb").read(), "Box")
hollow = {"src": files2["box"], "steps": designs2[0].steps, "result": designs2[0].result}
print(json.dumps({"box": hollow, "files": files, "steps": designs[0].steps, "result": designs[0].result, "report": fi.report(designs), "wider": wide}))

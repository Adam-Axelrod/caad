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
timeline = ["Sketch1", "Extrude1", "Extrude2", "Chamfer1", "Shell1"]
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
                     feature("Shell1", "shell", {})],
        "containers": [{"kind": "ordered", "value": {"kind": "timeline", "members": [{"kind": "feature", "value": t} for t in timeline]}}]}}
corner = (Align.MIN, Align.MIN, Align.MIN)
solid = Pos(0, 0, 2) * Box(40, 20, 10, align=corner) - Pos(10, 10, 0) * Cylinder(3, 7, align=(Align.CENTER, Align.CENTER, Align.MIN))
solid = chamfer(solid.edges().filter_by(Axis.Z).group_by(Axis.X)[0].sort_by(Axis.Y)[0], 1)
export_step(solid, path := os.path.join(__import__("tempfile").gettempdir(), "fusion.step"))
files, designs = fi.convert(kernel, doc, open(path, "rb").read(), "Test Plate")
source = files["test_plate"]
wider = kernel.run(source.replace("width = 40", "width = 60"), "designs/test_plate.py")
print(json.dumps({"files": files, "steps": designs[0].steps, "result": designs[0].result, "report": fi.report(designs), "wider": wider["ok"] and kernel._current["shape"].bounding_box().size.to_tuple() if hasattr(kernel._current["shape"].bounding_box().size, "to_tuple") else [*kernel._current["shape"].bounding_box().size]}))

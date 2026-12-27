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
if len(sys.argv) > 1:  # for service.test.mjs: this design as a file its stand-in for cadmpeg reads
    json.dump({"doc": doc, "step": open(path).read()}, open(sys.argv[1], "w"))
    sys.exit()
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

# A turned hub with a pattern of cuts, a plate that a rib is joined to, and a foot repeated and mirrored as bodies
from build123d import Axis as A, Plane, Rectangle, revolve as turn
XZ = {"origin": at(0, 0, 0), "x_axis": at(1, 0, 0), "z_axis": at(0, -1, 0)}
quad = lambda s, n, x, y, w, h: [of(f"{n}{i}", s, "line", {"start": uv(*q[i]), "end": uv(*q[(i + 1) % 4])}) for q in [[(x, y), (x + w, y), (x + w, y + h), (x, y + h)]] for i in range(4)]
area = lambda s, *es: named({"target": {"kind": "sketch_region", "value": {"sketch": s, "region": {"outer": [{"entity": e} for e in es], "holes": []}}}})
sides = lambda n: [f"{n}{i}" for i in range(4)]
ax = lambda o, d: {"inputs": [], "resolved": {"origin": o, "direction": d}}
bodies = lambda *b: {"picks": {"kind": "named", "value": [{"target": {"kind": "native"}, "resolved": [{"kind": "body", "value": q}]} for q in b]}}
steps_of = lambda *f: {"features": named(*({"target": {"kind": "feature_result", "value": q}} for q in f)), "kind": "features"}
run_ = lambda kind, n, d: {"sides": {"kind": "one"}, "spacing": {"kind": kind, "value": {"count": par(n), kind: par(d)}}}
new, cut = {"kind": "new_body"}, lambda b: {"kind": "apply", "op": {"kind": "cut"}, "targets": {"kind": "selected", **bodies(b)}}
f3 = [feature("S1", "sketch", {}),
      feature("Turn", "revolve", {"profile": area("s1", *sides("a")), "axis": ax(at(0, 0, 0), at(0, 0, 1)), "span": {"kind": "between", "start": at_origin, "end": amount("a360")}, "output": {"body": {"kind": "solid"}, "boolean": new}}),
      feature("S2", "sketch", {}),
      feature("Groove", "revolve", {"profile": area("s2", *sides("b")), "axis": ax(at(0, 0, 0), at(0, 0, 1)), "span": {"kind": "symmetric", "amount": par("a60"), "measure": "per_side"}, "output": {"body": {"kind": "solid"}, "boolean": cut("hub")}}),
      feature("S3", "sketch", {}), extrude("Bolt", area("s3", "k3"), at_origin, amount("n5"), cut("hub")),
      feature("Bolts", "pattern", {"seeds": steps_of("Bolt"), "layout": {"kind": "circular", "value": {"axis": ax(at(0, 0, 0), at(0, 0, 1)), "angular": run_("span", "n5", "a360")}}}),
      feature("S4", "sketch", {}), extrude("Plate", area("s4", *sides("d")), at_origin, amount("n5"), new),
      feature("S5", "sketch", {}), extrude("Rib", area("s5", *sides("e")), at_origin, amount("n10"), new),
      feature("Join", "combine", {"target": bodies("plate"), "tools": bodies("gone"), "op": {"kind": "join"}, "tools_after": "consumed"}),
      feature("S6", "sketch", {}), extrude("Foot", area("s6", *sides("g")), at_origin, amount("n5"), new),
      feature("Feet", "pattern", {"seeds": {"kind": "bodies", "bodies": bodies("foot")}, "layout": {"kind": "linear", "value": {"first": {"direction": {"resolved": at(1, 0, 0)}, "run": run_("pitch", "n3", "n10")}}}}),
      feature("Other", "pattern", {"seeds": {"kind": "bodies", "bodies": bodies("foot"), "join": False}, "layout": {"kind": "mirror", "value": {"plane": {"resolved": {"origin": at(0, 0, 0), "normal": at(0, 1, 0)}}}}})]
made = {"Turn": ["hub"], "Plate": ["plate"], "Rib": ["gone"], "Foot": ["foot"], "Feet": ["foot1", "foot2"], "Other": ["foot3"]}
def history(features, made, lost):
    """What cadmpeg says of the bodies after each step: as changes back from the end. made/lost: {step: [bodies]}."""
    left, states, out = [], [], []
    for f in features:
        left = [b for b in left if b not in lost.get(f["id"], [])] + made.get(f["id"], [])
        states.append((f["id"], list(left)))
    after = lambda i: {"kind": "after", "value": {"kind": "feature", "value": i}}
    for n, (i, had) in enumerate(states[:-1]):
        later = states[n + 1][1]
        out.append({"id": f"e{n}", "scope": "f3d:model:product-definition#root", "of": {"kind": "state", "value": after(i)},
            "content": {"base": {"kind": "evaluation", "value": f"e{n + 1}"} if n < len(states) - 2 else {"kind": "current", "value": after(states[-1][0])},
                        "delta": {"records": {"bodies": [{"id": b} for b in had if b not in later]}, "removed": [{"kind": "body", "value": b} for b in later if b not in had]}}})
    return out
evaluations = history(f3, made, {"Join": ["gone"]})
count = lambda i, v: {**param(i, i, v, str(v), {"value": "S1"}), "kind": {"kind": "quantity", "value": {"length": 1, "angle": 0}}}
ends = [(n, b) for n, b in (("Hub", "hub"), ("Plate", "plate"), ("Foot", "foot"), ("Foot (1)", "foot1"), ("Foot (2)", "foot2"), ("Foot (3)", "foot3"))]
planes = {"s1": XZ, "s2": XZ, **{f"s{i}": XY for i in (3, 4, 5, 6)}}
doc3 = {**doc, "geometry": {"bodies": [{"id": b, "kind": "solid", "name": n} for n, b in ends]}, "design": {
    "parameters": [count("n5", 5), count("n10", 10), count("n3", 3), deg("a360", 360), deg("a60", 60)],
    "sketches": [{"id": s, "owner": s.upper(), "plane": {"resolved": p}} for s, p in planes.items()],
    "sketch_entities": quad("s1", "a", 5, 0, 15, 5) + quad("s2", "b", 19, 2, 1, 1) + [of("k3", "s3", "circle", {"center": uv(12, 0), "radius": 1})]
        + quad("s4", "d", 30, 0, 40, 30) + quad("s5", "e", 45, -10, 5, 20) + quad("s6", "g", 30, 50, 4, 4),
    "sketch_constraints": [], "features": f3, "evaluations": evaluations,
    "containers": [{"kind": "ordered", "value": {"kind": "timeline", "members": [{"kind": "feature", "value": f["id"]} for f in f3]}}]}}
ring = Cylinder(20, 5, align=low) - Cylinder(5, 5, align=low)
ring -= turn((Plane.XZ * Pos(19.5, 2.5) * Rectangle(1, 1)).rotate(A.Z, -60), A.Z, 120)
for i in range(5):
    ring -= (Pos(12, 0, 0) * Cylinder(1, 5, align=low)).rotate(A.Z, 72 * i)
from build123d import Compound, Solid
export_step(Compound(children=[ring.solid(), (Pos(30, 0, 0) * Box(40, 30, 5, align=corner) + Pos(45, -10, 0) * Box(5, 20, 10, align=corner)).solid(), 
                               *(Solid.make_box(4, 4, 5, Plane((x, y, 0))) for x, y in ((30, 50), (40, 50), (50, 50), (30, -54)))]), path)
files3, designs3 = fi.convert(kernel, doc3, open(path, "rb").read(), "Hub")
hub = {"src": files3["hub"], "steps": designs3[0].steps, "result": designs3[0].result}

# An arm with two wheels of one component made inside the design: one turns, one is fixed; and a thin-walled frame
from build123d import Location
moved = lambda x, y, z, turn=0: [[math.cos(turn), -math.sin(turn), 0, x], [math.sin(turn), math.cos(turn), 0, y], [0, 0, 1, z]]
root = "f3d:model:product-definition#root"
side = lambda o, z, *occ: {"inputs": [{"reference": {"value": named({"target": {"kind": "component"}, "context": {"kind": "occurrence", "value": [{"occurrence": {"kind": "occurrence", "value": q}} for q in occ]}})}}],
                           "resolved": {"origin": o, "x_axis": at(1, 0, 0), "z_axis": z}}
joint = lambda i, kind, x, occ: feature(i, "joint", {"kind": {"kind": "motion", "value": {"motion": {"kind": kind}, "offset": {"z": {"kind": "literal", "value": 0}}}},
                                                     "connectors": [side(at(0, 0, 0), at(0, 0, -1), occ), side(at(x, 10, 10), at(0, 0, 1))]})
f4 = [feature("Base1", "stored", {"bodies": ["arm"]}), feature("Base2", "stored", {"bodies": ["wheel"]}), joint("Turns", "revolute", 80, "o1"), joint("Stays", "rigid", 20, "o2"),
      feature("S1", "sketch", {}), extrude("Frame1", area("s1", *sides("a")), at_origin, amount("n5"), new)]
f4[-1]["definition"]["operation"]["value"]["output"]["body"] = {"kind": "thin", "thickness": {"kind": "one_side", "value": {"value": par("n2"), "side": {"kind": "inside"}}}}
doc4 = {**doc, "geometry": {"bodies": [{"id": "arm", "kind": "solid", "name": "Arm"}, {"id": "frame", "kind": "solid", "name": "Frame"}, {"id": "wheel", "kind": "solid", "name": "Wheel"}]},
    "model": {"occurrences": [{"id": "o1", "prototype": "p2", "transform": moved(80, 10, 10, math.radians(30))}, {"id": "o2", "prototype": "p2", "transform": moved(20, 10, 10)}],
              "product_definitions": [{"id": root, "storage": {"kind": "file"}, "bodies": ["arm", "frame"], "occurrences": ["o1", "o2"]}, {"id": "p2", "name": "Wheel", "storage": {"kind": "embedded"}, "bodies": ["wheel"]}]},
    "design": {"parameters": [count("n5", 5), count("n2", 2)], "sketches": [{"id": "s1", "owner": "S1", "plane": {"resolved": XY}}], "sketch_entities": quad("s1", "a", 0, 40, 30, 20),
               "sketch_constraints": [], "features": f4, "containers": [{"kind": "ordered", "value": {"kind": "timeline", "members": [{"kind": "feature", "value": f["id"]} for f in f4]}}]}}
arm = Box(100, 20, 10, align=corner)
for x in (20, 80):
    arm -= Pos(x, 10, 0) * Cylinder(3, 10, align=low)
frame = Pos(0, 40, 0) * Box(30, 20, 5, align=corner) - Pos(2, 42, 0) * Box(26, 16, 5, align=corner)
export_step(Compound(children=[arm.solid(), frame.solid(), (Cylinder(6, 4, align=low) - Pos(4, 0, 0) * Cylinder(1, 4, align=low)).solid()]), path)
files4, designs4 = fi.convert(kernel, doc4, open(path, "rb").read(), "Assembly")
cart = {"src": files4["assembly"], "steps": designs4[0].steps, "result": designs4[0].result, "imports": sorted(designs4[0].imports)}

# Bodies copied, moved and removed; one whose step can't be written; one Fusion hides; a step after the timeline marker
f5 = [feature("S1", "sketch", {}), extrude("Block", area("s1", *sides("a")), at_origin, amount("n5"), new),
      feature("Copy", "extract", {"source": bodies("block")}),
      feature("Shift", "transform_bodies", {"bodies": bodies("twin"), "transformation": {"resolved": moved(60, 0, 5, math.radians(90))}, "mode": {"kind": "move"}}),
      feature("S2", "sketch", {}), extrude("Spare", area("s2", *sides("b")), at_origin, amount("n5"), new),
      feature("Drop", "delete_bodies", {"bodies": bodies("spare"), "retain": "delete_selected"}),
      feature("Blend", "sweep", {}), feature("S4", "sketch", {}), extrude("Tool", area("s4", *sides("d")), at_origin, amount("n5"), new),
      feature("Weld", "combine", {"target": bodies("lump"), "tools": bodies("tool"), "op": {"kind": "join"}, "tools_after": "consumed"}),
      feature("S3", "sketch", {}), extrude("Notch", area("s3", *sides("c")), at_origin, amount("n5"), cut("twin")), extrude("Late", area("s2", *sides("b")), at_origin, amount("n5"), new)]
doc5 = {**doc, "geometry": {"bodies": [{"id": b, "kind": "solid", "name": n, "visible": b != "old"} for b, n in (("block", "Block"), ("twin", "Twin"), ("lump", "Lump"), ("old", "Old"))]}, "design": {
    "parameters": [count("n5", 5)], "sketches": [{"id": s, "owner": s.upper(), "plane": {"resolved": XY if s != "s3" else {**XY, "origin": at(0, 0, 5)}}} for s in ("s1", "s2", "s3", "s4")],
    "sketch_entities": quad("s1", "a", 0, 0, 20, 10) + quad("s2", "b", 0, 40, 5, 5) + quad("s3", "c", 50, 0, 4, 4) + quad("s4", "d", 0, 60, 5, 5), "sketch_constraints": [], "features": f5,
    "evaluations": history(f5[:-1], {"Block": ["block"], "Copy": ["twin"], "Spare": ["spare"], "Blend": ["lump"], "Tool": ["tool"]}, {"Drop": ["spare"], "Weld": ["tool"]}),
    "containers": [{"kind": "ordered", "value": {"kind": "timeline", "rollback": {"kind": "before", "value": {"kind": "feature", "value": "Late"}}, "members": [{"kind": "feature", "value": f["id"]} for f in f5]}}]}}
twin = Pos(50, 0, 5) * Box(10, 20, 5, align=corner) - Pos(50, 0, 5) * Box(4, 4, 5, align=corner)
export_step(Compound(children=[Solid.make_box(20, 10, 5), twin.solid(), Solid.make_cylinder(3, 8, Plane((0, 80, 0))), Solid.make_box(2, 2, 2, Plane((90, 90, 0)))]), path)
files5, designs5 = fi.convert(kernel, doc5, open(path, "rb").read(), "Blocks")
away = {"src": files5["blocks"], "steps": designs5[0].steps, "result": designs5[0].result, "report": fi.report(designs5), "imports": sorted(designs5[0].imports)}
# Two posts whose tops are level: a pick of one top, told by the outline the file keeps for it after each step; an extrude
# that starts at a face; a revolve about the axis of a round face; a triangle closed only where its lines cross
def ring_of(face, shell, corners):
    """Records of a flat face and its outline, as cadmpeg has them."""
    n = len(corners)
    return {"faces": [{"id": face, "shell": shell, "loops": {"kind": "unspecified", "loops": [f"{face}l"]}}],
            "loops": [{"id": f"{face}l", "face": face, "boundary": {"kind": "ring", "coedges": [f"{face}c{i}" for i in range(n)]}}],
            "coedges": [{"id": f"{face}c{i}", "edge": f"{face}e{i}"} for i in range(n)],
            "edges": [{"id": f"{face}e{i}", "ends": {"start": f"{face}v{i}", "end": f"{face}v{(i + 1) % n}"}} for i in range(n)],
            "vertices": [{"id": f"{face}v{i}", "point": f"{face}p{i}"} for i in range(n)],
            "points": [{"id": f"{face}p{i}", "position": at(*c)} for i, c in enumerate(corners)]}
pick = lambda face_id, o, n: {**face(o, n), "target": {"kind": "native", "value": {}}, "resolved": [{"kind": "face", "value": face_id}]}
start_at = lambda f, *p: (f["definition"]["operation"]["value"].update(origin={"kind": "faces", "value": {"faces": named(*p)}}), f)[1]
f6 = [feature("S1", "sketch", {}), extrude("Base", area("s1", *sides("a")), at_origin, amount("n5"), new),
      feature("S2", "sketch", {}), extrude("Posts", named(*(area("s2", *sides(k))["picks"]["value"][0] for k in "bc")), at_origin, amount("n10"), {"kind": "apply", "op": {"kind": "join"}, "targets": {"kind": "all"}}),
      extrude("Taller", named(pick("top", at(0, 0, 10), at(0, 0, 1))), at_origin, amount("n5"), {"kind": "apply", "op": {"kind": "join"}, "targets": {"kind": "all"}}),
      feature("S3", "sketch", {}), start_at(extrude("Cap", area("s3", "k3"), at_origin, amount("n2"), {"kind": "apply", "op": {"kind": "join"}, "targets": {"kind": "all"}}), pick("high", at(0, 0, 15), at(0, 0, 1))),
      feature("S4", "sketch", {}), feature("Collar", "revolve", {"profile": area("s4", *sides("d")), "axis": {"inputs": [{"reference": {"kind": "picks", "value": named({"target": {"kind": "native", "value": {}},
          "witness": {"surface": {"kind": "cylinder", "origin": at(10, 10, 0), "axis": at(0, 0, 1), "radius": 2}}})}}]}, "span": {"kind": "between", "start": at_origin, "end": amount("a360")}, "output": {"body": {"kind": "solid"}, "boolean": new}}),
      feature("S5", "sketch", {}), extrude("Wedge", named({"target": {"kind": "native", "value": {"within": {"kind": "sketch", "value": "s5"}}}}), at_origin, amount("n5"), new)]
outline = ring_of("top", "sh", [(25, 5, 10), (35, 5, 10), (35, 15, 10), (25, 15, 10)])
blocky = {"bodies": [{"id": b, "kind": "solid", "name": n, "visible": True} for b, n in (("post", "Posts"), ("collar", "Collar"), ("wedge", "Wedge"))], "regions": [{"id": "rg", "body": "post"}], "shells": [{"id": "sh", "region": "rg"}]}
past = history(f6, {"Base": ["post"], "Collar": ["collar"], "Wedge": ["wedge"]}, {})
for e_ in past:  # the top is there after Posts, and gone after Taller
    if e_["of"]["value"]["value"]["value"] == "Posts":
        e_["content"]["delta"]["records"] |= outline
doc6 = {**doc, "geometry": blocky, "design": {"parameters": [count("n5", 5), count("n10", 10), count("n2", 2), deg("a360", 360)],
    "sketches": [{"id": s, "owner": s.upper(), "plane": {"resolved": {"s4": XZ, "s2": XY}.get(s, XY)}} for s in ("s1", "s2", "s3", "s4", "s5")],
    "sketch_entities": quad("s1", "a", 0, 0, 40, 20) + quad("s2", "b", 5, 5, 10, 10) + quad("s2", "c", 25, 5, 10, 10) + [of("k3", "s3", "circle", {"center": uv(30, 10), "radius": 2})] + quad("s4", "d", 12, 30, 3, 3)
        + [of("t1", "s5", "line", {"start": uv(60, 0), "end": uv(75, 0)}), of("t2", "s5", "line", {"start": uv(60, 0), "end": uv(60, 10)}), of("t3", "s5", "line", {"start": uv(60, 10), "end": uv(70, 0)})],
    "sketch_constraints": [], "features": f6, "evaluations": past, "containers": [{"kind": "ordered", "value": {"kind": "timeline", "members": [{"kind": "feature", "value": f["id"]} for f in f6]}}]}}
posts = Box(40, 20, 5, align=corner) + Pos(5, 5, 0) * Box(10, 10, 10, align=corner) + Pos(25, 5, 0) * Box(10, 10, 15, align=corner) + Pos(30, 10, 15) * Cylinder(2, 2, align=low)
from build123d import Polygon, extrude as push
wedge = push(Polygon((60, 0), (70, 0), (60, 10), align=None), 5)
collar = Pos(10, 0, 30) * (Cylinder(5, 3, align=low) - Cylinder(2, 3, align=low))  # the sketch is in y = 0, so its axis is moved there
collar = turn(Plane.XZ * Pos(13.5, 31.5) * Rectangle(3, 3), Axis((10, 10, 0), (0, 0, 1)), 360)
export_step(Compound(children=[posts.solid(), collar.solid(), wedge.solid()]), path)
files6, designs6 = fi.convert(kernel, doc6, open(path, "rb").read(), "Posts")
level = {"src": files6["posts"], "steps": designs6[0].steps, "result": designs6[0].result, "report": fi.report(designs6)}
# A loft from a circle to a rectangle, one that starts at a face, and one along a guide, which isn't written
free = lambda form: {"form": {"kind": "profile", **form}, "condition": {"kind": "free"}}
lofted = lambda i, *forms, **more: feature(i, "loft", {"sections": [free(f) for f in forms], "cross": [], "guides": [], "shape": {"closed": False}, **more})
joined = {"kind": "apply", "op": {"kind": "join"}, "targets": {"kind": "all"}}
ring = area("s1", "k1")
ring["picks"]["value"][0]["target"]["value"]["region"]["holes"] = [[{"entity": "k2"}]]  # not in the result: a loft goes from outline to outline
primitive = lambda i, shape, size, o, op: feature(i, "primitive", {"shape": {"kind": shape, "value": size}, "placement": {"resolved": {**XY, "origin": o}}, "output": {"body": {"kind": "solid"}, "boolean": op}})
bevel = lambda i, x, y, size: feature(i, "chamfer", {"sets": [{"edges": {"picks": {"kind": "named", "value": [{"witness": {"point": at(x, y, 5), "endpoints": [at(x, y, 0), at(x, y, 10)]}}]}}, "size": size}]})
literal = lambda v: {"kind": "literal", "value": v}
halve = lambda i, body, tools: feature(i, "split", {"mode": {"kind": "by_tools", "targets": bodies(body), "tools": tools, "kept": {"kind": "all"}}})
f7 = [feature("S1", "sketch", {}), feature("S2", "sketch", {}), feature("S3", "sketch", {}),
      lofted("Neck", ring, area("s2", *sides("a")), output={"body": {"kind": "solid"}, "boolean": new}),
      lofted("Tip", named({**face(at(0, 0, 20), at(0, 0, 1)), "target": {"kind": "native", "value": {}}}), area("s3", "k3"), output={"body": {"kind": "solid"}, "boolean": joined}),
      lofted("Guided", area("s1", "k1"), area("s2", *sides("a")), output={"body": {"kind": "solid"}, "boolean": joined}, guides=[{}]),
      primitive("Ball", "sphere", {"radius": {"kind": "diameter", "value": literal(8)}}, at(0, 0, 30), joined),
      primitive("Brick", "box", {"size": [literal(20), literal(12), literal(-10)]}, at(40, 0, 0), new),
      bevel("Uneven", 40, 0, {"kind": "distances", "value": {"first": literal(2), "second": literal(4)}}),
      bevel("Steep", 60, 12, {"kind": "distance_angle", "value": {"distance": literal(3), "angle": literal(30)}}),
      bevel("Even", 60, 0, {"kind": "distance_angle", "value": {"distance": literal(1), "angle": literal(45)}}),
      primitive("Bar", "box", {"size": [literal(20), literal(5), literal(5)]}, at(-8, 50, 0), new),
      halve("Middle", "bar", {"kind": "plane", "inputs": [{"reference": {"kind": "picks", "value": named({"target": {"kind": "principal", "value": {"entity": "yz_plane"}}})}}]}),
      halve("Along", "bar2", {"kind": "geometry", "tools": named({"target": {"kind": "native", "value": {}}, "witness": {"surface": {"kind": "plane", "origin": at(4, 0, 0), "normal": at(1, 0, 0), "u_axis": at(0, 1, 0)}}})}),
      extrude("Name", named({"target": {"kind": "sketch_entity", "value": "tx"}}), at_origin, literal(1), joined)]
doc7 = {**doc, "geometry": {"bodies": [{"id": "horn", "kind": "solid", "name": "Horn"}, {"id": "brick", "kind": "solid", "name": "Brick"}, *({"id": b, "kind": "solid", "name": b.title()} for b in ("bar", "bar2", "bar3"))]}, "native": {"f3d": {"sketch_texts": [{"id": "nt", "text": "Two\nlines", "font_family": "Some Hand"}]}}, "design": {"parameters": [],
    "sketches": [{"id": f"s{i}", "owner": f"S{i}", "plane": {"resolved": {**XY, "origin": at(0, 0, z)}}} for i, z in ((1, 0), (2, 20), (3, 30))],
    "sketch_entities": [of("k1", "s1", "circle", {"center": uv(0, 0), "radius": 10}), of("k2", "s1", "circle", {"center": uv(0, 0), "radius": 3}),
        {"id": "tx", "sketch": "s1", "native_ref": "nt", "definition": {"kind": "defined", "value": {"form": {"kind": "native", "value": "f3d:text"}}}}] + quad("s2", "a", -5, -4, 10, 8) + [of("k3", "s3", "circle", {"center": uv(1, 0), "radius": 2})],
    "sketch_constraints": [], "features": f7, "evaluations": history(f7, {"Neck": ["horn"], "Brick": ["brick"], "Bar": ["bar"], "Middle": ["bar2"], "Along": ["bar3"]}, {}), "containers": [{"kind": "ordered", "value": {"kind": "timeline", "members": [{"kind": "feature", "value": f["id"]} for f in f7]}}]}}
from build123d import Circle, Sphere, loft
neck = loft([Circle(10), Pos(0, 0, 20) * Rectangle(10, 8)])
neck = neck + loft([neck.faces().sort_by(Axis.Z)[-1], Pos(1, 0, 30) * Circle(2)]) + Pos(0, 0, 30) * Sphere(4)
rise = 3 * math.tan(math.radians(30))
brick = push(Polygon((44, 0), (59, 0), (60, 1), (60, 12 - rise), (57, 12), (40, 12), (40, 2), align=None), 10)
export_step(Compound(children=[neck.solid(), brick.solid(), *(Solid.make_box(d, 5, 5, Plane((x, 50, 0))) for x, d in ((-8, 8), (0, 4), (4, 8)))]), path)
files7, designs7 = fi.convert(kernel, doc7, open(path, "rb").read(), "Horn")
horn = {"src": files7["horn"], "steps": designs7[0].steps, "result": designs7[0].result, "report": fi.report(designs7)}
# A tilted cone measured from its mesh
cone = loft([Circle(10), Pos(20, 0, 30) * Circle(4)])
meshed = [fi.meshed(cone)[0] / (math.pi * 10 * (100 + 40 + 16)), fi.meshed(cone)[1] / cone.area, (fi.meshed(cone)[2] - cone.center()).length]
from tryout import Tryout
guard = Tryout()
plate = "from build123d import *\nwith BuildPart() as p:\n    Box(1, 1, 1)\n"
tried = [guard.ask(src, "designs/p.py", {}, limit) for src, limit in ((plate, 60), (plate + "import os\nos.abort()\n", 60), (plate + "while True: pass\n", 1), (plate, 60))]
guard.close()
# What is worked out once for a shape isn't taken over by a moved copy of it
one = Solid.make_box(1, 1, 1)
fi.box(one), fi.measures(one)
apart = [fi.overlap(one, one.moved(Location((5, 0, 0)))), fi.box(one.moved(Location((5, 0, 0))))[0][0]]
print(json.dumps({"away": away, "level": level, "horn": horn, "meshed": meshed, "tried": tried, "apart": apart, "hub": hub, "cart": cart, "box": hollow, "files": files, "steps": designs[0].steps, "result": designs[0].result, "report": fi.report(designs), "wider": wide}))

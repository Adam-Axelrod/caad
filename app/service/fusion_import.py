"""Fusion designs (.f3d, .f3z) to CAAD designs, timeline and all (docs/13).

cadmpeg (Apache-2.0, a separate program) decodes the file into JSON: the timeline, sketches with constraints, dimensions
and parameters, and the finished bodies. This module writes that timeline as a CAAD design, one step at a time, building
as it goes: selectors come from the model as it is at that step, sketch constraints are kept only when the solver agrees
with them, and the finished parts are compared with Fusion's own bodies. What doesn't come across is reported."""
import ast
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata

TOL = 1e-3  # mm: decoded geometry against the constraints
MATCH = 1e-3  # a rebuilt body's volume against Fusion's, relative
BIGGEST = 45e6  # bytes: GitHub refuses files over 100 MB, and warns from 50
MOVING, STILL = 40, 12  # parts an inserted component may be for its joint to be written, when it moves and when it's rigid
NEAREST = 80  # edges and faces tried for a joint, nearest first
OPS = {"join": None, "cut": "Mode.SUBTRACT", "intersect": "Mode.INTERSECT"}


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tryout import Tryout  # noqa: E402


class Unsupported(Exception):
    """A step (or part of one) this importer can't write; the message says why."""


class Unclear(Unsupported):
    """A profile that is some areas of a known sketch, but not which."""

    def __init__(self, sketch):
        super().__init__("its profile isn't a sketch region")
        self.sketch = sketch


# --- cadmpeg ---------------------------------------------------------------------------------------

def cadmpeg():
    path = os.environ.get("CAAD_CADMPEG") or os.path.expanduser("~/.local/share/caad/cadmpeg")
    if not os.path.exists(path):
        raise SystemExit("cadmpeg isn't installed: run service/cadmpeg.sh")
    return path


def decode(path):
    """The file's CADIR JSON, and its bodies as a STEP file's bytes. cadmpeg reads a file from anywhere, so it runs
    without network and sees only that file, when bubblewrap is there."""
    tool = cadmpeg()
    with tempfile.TemporaryDirectory(prefix="caad-fusion-") as work:
        source = "in" + os.path.splitext(path)[1].lower()
        shutil.copyfile(path, os.path.join(work, source))
        box, where = [tool], work
        if shutil.which("bwrap"):
            links = [x for d in ("lib", "lib64", "bin") if os.path.islink(f"/{d}") for x in ("--symlink", f"usr/{d}", f"/{d}")]
            box = ["bwrap", "--ro-bind", "/usr", "/usr", *links, "--proc", "/proc", "--dev", "/dev", "--unshare-all", "--die-with-parent",
                   "--clearenv", "--ro-bind", tool, "/cadmpeg", "--bind", work, "/work", "--chdir", "/work", "/cadmpeg"]
            where = "/work"
        for command, out in (("dump", "out.json"), ("convert", "out.step")):
            r = subprocess.run([*box, command, f"{where}/{source}", "-o", f"{where}/{out}", "--force"], capture_output=True, text=True, timeout=300)
            if r.returncode:
                raise SystemExit(f"cadmpeg can't read {os.path.basename(path)}: {(r.stderr or r.stdout).strip()[-600:]}")
        with open(os.path.join(work, "out.json"), encoding="utf-8") as f:
            doc = json.load(f)
        with open(os.path.join(work, "out.step"), "rb") as f:
            return doc, f.read()


# --- Small helpers -----------------------------------------------------------------------------------

def num(x):
    """A number as code: no float noise, no -0."""
    x = float(x)
    x = round(x, 6 if abs(round(x, 6) - x) < 1e-10 else 9) + 0.0  # 9: an arc must still end on its circle
    return str(int(x)) if x == int(x) else repr(x)


def pair(p):
    return f"({num(p[0])}, {num(p[1])})"


def uv(p):
    return (p["u"], p["v"])


def xyz(p):
    return (p["x"], p["y"], p["z"])


def py_name(text, taken, fallback="part"):
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    name = re.sub(r"\W+", "_", plain).strip("_").lower() or fallback
    if name[0].isdigit() or name in RESERVED:
        name = f"{fallback}_{name}"
    base, n = name, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    taken.add(name)
    return name


RESERVED = {"c", "and", "as", "assert", "break", "class", "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
            "if", "import", "in", "is", "lambda", "not", "or", "pass", "raise", "return", "try", "while", "with", "add", "extrude", "loft", "split", "Sphere", "Cylinder", "Box", "Torus",
            "mirror", "fillet", "chamfer", "revolve", "regions", "axis", "place", "revolute", "fastened", "slider", "wall", "color", "points", "flip", "insert", "scale", "offset", "shell", "drilled_hole", "facing"}


def read_bodies(step, doc):
    """{body id: solid} of the finished bodies, each where its own component has it. cadmpeg writes one STEP item per
    body; reading one gives several solids when it has rooms inside, which are taken out of it here."""
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.collections import Sequence_TDF_Label
    from OCP.TDF import TDF_Label
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool
    from build123d import Shape
    bodies = [b["id"] for b in doc["geometry"]["bodies"] if b["kind"] == "solid"]
    text = step.decode("latin-1")
    records = {i: (kind, args) for i, kind, args in re.findall(r"#(\d+)\s*=\s*([A-Z_0-9]+)\s*\((.*?)\)\s*;", text, re.S)}
    refs = lambda i: re.findall(r"#(\d+)", records[i][1])  # noqa: E731
    items = [i for i, (kind, _) in records.items() if kind in ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS", "FACETED_BREP")]
    if len(items) != len(bodies):
        raise SystemExit(f"cadmpeg wrote {len(items)} bodies of {len(bodies)}")
    # A name of its own for each product, to find its shape by
    text = re.sub(r"(#(\d+)\s*=\s*PRODUCT\s*\(\s*)'(?:[^']|'')*'\s*,\s*'(?:[^']|'')*'", r"\1'p\2','p\2'", text)
    held = {}  # product -> its items

    def product(i):
        kind = records[i][0]
        if kind == "PRODUCT":
            return i
        follow = {"PRODUCT_DEFINITION_SHAPE": -1, "PRODUCT_DEFINITION": 0}.get(kind, 0)
        return product(refs(i)[follow]) if refs(i) else None
    same = {}  # a representation -> the ones it is equated with
    for i, (kind, args) in records.items():
        if kind == "SHAPE_REPRESENTATION_RELATIONSHIP":
            a, b = refs(i)[-2:]
            same.setdefault(a, []).append(b)
            same.setdefault(b, []).append(a)
    for i, (kind, args) in records.items():
        if kind != "SHAPE_DEFINITION_REPRESENTATION":
            continue
        shape, rep = refs(i)
        if records[shape][0] != "PRODUCT_DEFINITION_SHAPE" or records[refs(shape)[-1]][0] != "PRODUCT_DEFINITION":
            continue  # where an assembly has a component
        mine = [x for r in [rep, *same.get(rep, [])] for x in refs(r) if x in items]
        if mine:
            held.setdefault(product(shape), []).extend(mine)
    # cadmpeg lists the bodies product by product, and a product's as its representations have them, not as the file's lines go
    order = [i for mine in sorted(held.values(), key=lambda m: min(map(int, m))) for i in mine]
    if sorted(order) != sorted(items):
        raise SystemExit("cadmpeg's STEP file has bodies that belong to no product")
    body = dict(zip(order, bodies))
    for i, b in body.items():
        name = next(x for x in doc["geometry"]["bodies"] if x["id"] == b).get("name")
        there = re.match(r"\s*'((?:[^']|'')*)'", records[i][1])
        if name and there and there[1] and name.isascii() and there[1] != name.replace("'", "''"):
            raise SystemExit("the bodies in cadmpeg's STEP file couldn't be told apart")
    with tempfile.NamedTemporaryFile(suffix=".step") as f:
        f.write(text.encode("latin-1"))
        f.flush()
        store = TDocStd_Document(TCollection_ExtendedString("XCAF"))
        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        reader.ReadFile(f.name)
        reader.Transfer(store)
        tool, labels = XCAFDoc_DocumentTool.ShapeTool_s(store.Main()), Sequence_TDF_Label()
        tool.GetShapes(labels)
    out = {}

    def named(label):
        name = TDataStd_Name()
        return TCollection_AsciiString(name.Get()).ToCString().removeprefix("p") if label.FindAttribute(TDataStd_Name.GetID_s(), name) else ""
    for k in range(1, labels.Length() + 1):
        label = labels.Value(k)
        own = held.pop(named(label), None)
        if not own:
            continue
        if XCAFDoc_ShapeTool.IsAssembly_s(label):  # bodies of its own beside its components: a shape without a product
            parts, shapes = Sequence_TDF_Label(), []
            XCAFDoc_ShapeTool.GetComponents_s(label, parts)
            for j in range(1, parts.Length() + 1):
                ref = TDF_Label()
                XCAFDoc_ShapeTool.GetReferredShape_s(parts.Value(j), ref)
                if named(ref) not in records:
                    shapes.append(XCAFDoc_ShapeTool.GetShape_s(parts.Value(j)))
        else:
            shapes = [XCAFDoc_ShapeTool.GetShape_s(label)]
        solids = [q for x in shapes for q in Shape.cast(x).solids()]
        for n, i in enumerate(own):
            spare = len(solids) - (len(own) - n)  # more solids than items: rooms inside one
            take = 1
            for more in range(spare, 0, -1) if records[i][0] == "BREP_WITH_VOIDS" else ():
                biggest = max(solids[:1 + more], key=lambda q: q.bounding_box().diagonal)
                if all(within(q, biggest) for q in solids[:1 + more]):
                    take = 1 + more
                    break
            group, solids = solids[:take], solids[take:]
            if group:
                biggest = max(group, key=lambda q: q.bounding_box().diagonal)
                cut = biggest.cut(*[q for q in group if q is not biggest]).solids() if take > 1 else group
                if len(cut) == 1:
                    out[body[i]] = cut[0]
        if solids:
            raise SystemExit(f"cadmpeg's STEP file has {len(solids)} solids that belong to no body")
    if len(out) != len(bodies):
        raise SystemExit(f"{len(bodies) - len(out)} of the {len(bodies)} bodies in cadmpeg's STEP file couldn't be read")
    return {b: out[b] for b in bodies}


def within(a, b):
    """Is a's box inside b's?"""
    p, q = a.bounding_box(), b.bounding_box()
    return all(x >= y - 1e-6 for x, y in zip(p.min, q.min)) and all(x <= y + 1e-6 for x, y in zip(p.max, q.max))


def picks(ref):
    """The named picks of a reference, or Unsupported."""
    p = (ref or {}).get("picks") or {}
    if p.get("kind") == "named":
        return p["value"]
    if p.get("kind") == "rule":
        return [s for t in p["value"]["terms"] for s in t["seeds"]]
    raise Unsupported("its selection couldn't be read")


def axis_of(v):
    """{origin, direction} of an axis: as decoded, else that of the round face or straight edge it is given by; or None."""
    r = v.get("resolved")
    for q in v.get("inputs") or [] if not r else []:
        for p in picks((q.get("reference") or {}).get("value")) if (q.get("reference") or {}).get("kind") == "picks" else []:
            w = p.get("witness") or {}
            if (w.get("surface") or {}).get("axis"):
                r = {"origin": w["surface"]["origin"], "direction": w["surface"]["axis"]}
            elif w.get("point") and w.get("direction") and len(w.get("endpoints") or []) == 2:
                r = {"origin": w["point"], "direction": w["direction"]}
    return r


def plain_value(v):
    """A decoded option without its wrapping."""
    if isinstance(v, dict):
        return plain_value(v["value"]) if "value" in v else v
    return [plain_value(x) for x in v] if isinstance(v, list) else v


def named_bodies(v):
    """The bodies a record names anywhere."""
    if isinstance(v, dict):
        own = {v["value"]} if v.get("kind") == "body" and isinstance(v.get("value"), str) else set()
        return own.union(*(named_bodies(x) for x in v.values()))
    return set().union(*(named_bodies(x) for x in v)) if isinstance(v, list) else set()


def turned(p, about, angle):
    x, y, c, s = p[0] - about[0], p[1] - about[1], math.cos(angle), math.sin(angle)
    return (about[0] + x * c - y * s, about[1] + x * s + y * c)


def marks(g):
    """Points that fix where a curve is."""
    v = g["value"]
    if g["kind"] == "line":
        return [uv(v["start"]), uv(v["end"])]
    if g["kind"] == "point":
        return [uv(v)]
    o = uv(v["center"])
    return [o] + ([(o[0] + v["radius"] * math.cos(t), o[1] + v["radius"] * math.sin(t)) for t in (v["start"], v["end"])] if g["kind"] == "arc" else [])


def births(doc, scope):
    """{feature id: the ids of the bodies it made} of one component: the file keeps the bodies after each step, as
    changes back from the finished ones."""
    evals = {e["id"]: e for e in doc["design"].get("evaluations") or [] if e.get("scope") == scope}
    after = {e["of"]["value"]["value"]["value"]: i for i, e in evals.items()
             if e["of"]["kind"] == "state" and e["of"]["value"].get("kind") == "after" and e["of"]["value"]["value"].get("kind") == "feature"}
    known = {}
    first = {}  # evaluation id -> the feature whose state it goes back from

    def bodies(i):
        chain = []
        while i not in known:
            content = evals[i]["content"]
            base = content.get("base") or {}
            chain.append((i, content.get("delta") or {}))
            if base.get("kind") == "evaluation" and base["value"] in evals:
                i = base["value"]
                continue
            v = base.get("value") or {}
            last = (v.get("value") or {}).get("value") if isinstance(v, dict) else None
            ends = {b["id"] for b in doc["geometry"]["bodies"]}
            known[None] = ends
            if last:
                first[last] = ends
            i = None
        got = known[i]
        for j, delta in reversed(chain):
            got = (got - {r["value"] for r in delta.get("removed") or [] if r["kind"] == "body"}) | {b["id"] for b in (delta.get("records") or {}).get("bodies") or []}
            known[j] = got
        return got
    try:
        states = {f: bodies(i) for f, i in after.items()}
    except (KeyError, TypeError, AttributeError):
        return {}
    states |= {f: s for f, s in first.items() if f not in states}
    out, before = {}, set()
    for c in doc["design"]["containers"]:
        for m in c["value"].get("members") or [] if c["value"].get("kind") == "timeline" else []:
            now = states.get(m.get("value"))
            if now is not None:
                if now - before:
                    out[m["value"]] = now - before
                before = now
    return out


class Past:
    """The faces of a component's bodies as they were at a step. The file keeps them for every step, as changes back
    from the finished bodies."""

    def __init__(self, doc, scope):
        self.now = doc["geometry"]
        self.index = {}
        self.evals = {e["id"]: e["content"] for e in doc["design"].get("evaluations") or []}
        after = {}
        for e in doc["design"].get("evaluations") or []:
            of = e.get("of") or {}
            v = of.get("value") if of.get("kind") == "state" else None
            if isinstance(v, dict) and v.get("kind") == "after" and (v.get("value") or {}).get("kind") == "feature" and e.get("scope") == scope:
                after[v["value"]["value"]] = e["id"]
        self.after, self.before, last = after, {}, None
        for c in doc["design"].get("containers") or []:
            for m in c["value"].get("members") or [] if c["value"].get("kind") == "timeline" else []:
                self.before[m.get("value")] = last
                last = after.get(m.get("value"), last)

    def table(self, at, kind):
        """(the records of a kind in one evaluation, or in the finished bodies; the ids it takes away)."""
        if (at, kind) not in self.index:
            delta = (self.evals[at].get("delta") or {}) if at else {}
            rows = (delta.get("records") or {}).get(kind) if at else self.now.get(kind)
            self.index[at, kind] = {x["id"]: x for x in rows or []}, {x["value"] for x in delta.get("removed") or []}
        return self.index[at, kind]

    def find(self, kind, i, at):
        seen = set()
        while at in self.evals and at not in seen:
            seen.add(at)
            rows, gone = self.table(at, kind)
            if i in rows:
                return rows[i]
            if i in gone:
                return None
            base = self.evals[at].get("base") or {}
            at = base.get("value") if base.get("kind") == "evaluation" else None
        return self.table(None, kind)[0].get(i)

    def face(self, i, step, at=None):
        """(its body, the corners of its outline) as the step found it, or None. `at`: the reference's own moment."""
        v = (at or {}).get("value") if (at or {}).get("kind") == "pinned" else None
        start = self.after.get((v.get("value") or {}).get("value")) if isinstance(v, dict) and v.get("kind") == "after" else self.before.get(step)
        get = lambda kind, k: self.find(kind, k, start) or {}
        f = get("faces", i)
        if not f:
            return None
        corners = {}
        for loop in (f.get("loops") or {}).get("loops") or []:
            for c in (get("loops", loop).get("boundary") or {}).get("coedges") or []:
                ends = get("edges", get("coedges", c).get("edge")).get("ends") or {}
                for k in (ends.get("start"), ends.get("end")):
                    p = get("points", get("vertices", k).get("point")).get("position")
                    if p:
                        corners[k] = xyz(p)
        return get("regions", get("shells", f.get("shell")).get("region")).get("body"), list(corners.values())


UNIT = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]


def product_of(a, b):
    """Two transforms (rows of 3 × 4), b first."""
    return [[sum(a[i][k] * b[k][j] for k in range(3)) + (a[i][3] if j == 3 else 0.0) for j in range(4)] for i in range(3)]


def is_unit(m):
    return all(abs(x - y) < 1e-6 for r, q in zip(m, UNIT) for x, y in zip(r, q))


# --- One design ----------------------------------------------------------------------------------------

class Design:
    """One Fusion component's timeline to one CAAD design. `scope`: its product definition; `finals`: {body key: solid}."""

    def __init__(self, kernel, doc, scope, name, finals, bodies, components):
        self.kernel, self.name, self.finals, self.components = kernel, name, finals, components
        d = doc["design"]
        self.params = {p["id"]: p for p in d["parameters"]}
        self.features = {f["id"]: f for f in d["features"]}
        for f in self.features.values():  # a new component has none
            v = f["definition"]["operation"].get("value") or {}
            occ = next((o for o in doc["model"]["occurrences"] if isinstance(v, dict) and o["id"] == v.get("occurrence")), None)
            made = next((p for p in doc["model"]["product_definitions"] if occ and p["id"] == occ["prototype"]), {})
            f.setdefault("name", " ".join(["Component", made.get("source_name") or made.get("part_number") or ""]).strip() if occ else f["definition"]["operation"]["kind"])
        self.entities = {e["id"]: e for e in d["sketch_entities"]}
        self.texts = {t.get("id"): t for t in ((doc.get("native") or {}).get("f3d") or {}).get("sketch_texts") or []}
        self.sketches = {s["id"]: s for s in d["sketches"]}
        self.sketch_of = {s["owner"]: s for s in d["sketches"]}
        self.constraints = d["sketch_constraints"]
        self.occurrences = {o["id"]: o for o in doc["model"]["occurrences"]}
        self.scope = scope
        self.taken = {"c"}
        self.count = {}
        self.head, self.blocks = [], []  # blocks: [part name or None, [chunk, ...]]
        self.parts = {}  # part name -> set of final body keys it holds
        self.body_names = {k: b.get("name") for k, b in bodies.items()}
        self.sk = {}  # sketch id -> {"name", "plane", "lines": {entity id: name}}
        self.steps = []  # (Fusion name, "ok" | "partly" | "missing", [notes])
        self.notes = []
        self.user = {}
        self.datums = []  # construction planes at an offset: (normal, how far along it, the offset)
        self.drills = {}  # sketch id -> the points of it that hole steps use
        self.used = set()  # parts a combine used up
        self.now = None  # the step being written: its feature id
        self.made = {}  # feature id -> [(part, block, chunk)] it wrote
        self.born = births(doc, scope)  # feature id -> the bodies it made
        self.past, self.flats = Past(doc, scope), (None, [], [])
        self.kinds = {k: self.features[f]["definition"]["operation"]["kind"] for f, ks in self.born.items() for k in ks if f in self.features}
        self.stale = False  # code was written that isn't built yet
        self.placed = {}  # occurrence id -> [(part, transform)]
        self.where = {}  # part -> its transform, for the parts that aren't where they were drawn
        self.from_file = set()  # bodies that come from a STEP file
        self.shapes_only = []  # bodies whose steps didn't come across: a STEP file of what they are at the end
        self.gone = set()  # bodies a step removed or used up: the file can still have them
        self.hidden = {k for k, b in bodies.items() if b.get("visible") is False}  # by the user, or because a step used them up
        self.tryout, self.spent = None, 0.0  # where risky steps are built first; the seconds building took so far
        self.rolled = set()  # steps after the timeline marker
        for c in doc["design"].get("containers") or []:
            stop = c["value"].get("rollback") or {}
            members = [m.get("value") for m in c["value"].get("members") or []]
            at = (stop.get("value") or {}).get("value") if stop.get("kind") == "before" else None
            if at in members:
                self.rolled |= set(members[members.index(at):])
        self.order, self.used_alone = [], set()  # the timeline's features; the bodies its steps name
        self.mated = []  # the pairs of parts its mates join
        self.imports, self.base = {}, {}  # STEP files it needs; the project's other files so far
        # Components made inside this design: where each is, seen from the design
        products = {p["id"]: p for p in doc["model"]["product_definitions"]}
        self.products = products
        self.component = {b: i for i, p in products.items() for b in p.get("bodies") or []}
        self.paths = {}  # component -> [(the occurrences down to it, its transform)]

        def down(i, path, m):
            self.paths.setdefault(i, []).append((path, m))
            for o in products[i].get("occurrences") or [] if i in products and len(path) < 20 else []:
                occ = self.occurrences.get(o)
                if occ:
                    down(occ["prototype"], (*path, o), product_of(m, occ["transform"]))
        down(scope, (), UNIT)

    # Code so far

    def source(self, extra=None):
        imports = {"build123d": {"*"}}
        body = "\n".join(self.render(self.blocks, self.used))
        used = {n for n in ("Constrained", "regions", "edges_of", "facing", "plane_through", "plane_on", "axis", "place", "revolute", "fastened", "slider", "points", "shell", "wall", "drilled_hole", "linear_pattern", "circular_pattern") if re.search(rf"\b{n}\(", body)}
        head = ["from build123d import *"] + ([f"from caad import {', '.join(sorted(used))}"] if used else []) + self.head_imports()
        return "\n".join(head + ([""] + self.head if self.head else []) + [""] + [body]) + "\n"

    def head_imports(self):
        return [f"from designs.{m} import {n}" for m, n in sorted(self.imported)] if getattr(self, "imported", None) else []

    @staticmethod
    def render(blocks, used=()):
        out, seen = [], set()
        for part, chunks in blocks:
            if part is None:
                out += ["\n".join(chunks), ""]
                continue
            out.append(f"with {part}:" if part in seen else f"with BuildPart({'mode=Mode.PRIVATE' if part in used else ''}) as {part}:")
            seen.add(part)
            out.append("\n\n".join("\n".join("    " + ln if ln else "" for ln in ch.split("\n")) for ch in chunks))
            out.append("")
        return out

    def put(self, part, code):
        if self.blocks and self.blocks[-1][0] == part and part is not None:
            self.blocks[-1][1].append(code)
        else:
            self.blocks.append([part, [code]])
        self.made.setdefault(self.now, []).append((part, len(self.blocks) - 1, len(self.blocks[-1][1]) - 1))

    def run(self):
        """Build what's written so far; the kernel's result."""
        began = time.monotonic()
        r = self.kernel.run(self.source(), f"designs/{self.name}.py", view=False)
        self.spent += time.monotonic() - began
        if not r["ok"]:
            raise Unsupported(f"CAAD couldn't build it ({r['error']['message'][:200]})")
        self.stale = False
        return r

    def shapes(self):
        return dict(self.kernel._current["parts"])

    def survives(self):
        """Build a step that rounds edges or hollows a body in another process first (see tryout.py)."""
        kind = self.features[self.now]["definition"]["operation"]["kind"] if self.now in self.features else None
        if kind not in ("fillet", "chamfer", "shell") or not self.tryout:
            return
        limit = 60 + 2 * self.spent  # it builds from the start
        said = self.tryout.ask(self.source(), f"designs/{self.name}.py", self.base | self.imports, limit)
        if said == "crash":
            raise Unsupported("OpenCascade crashes on it")
        if said == "slow":
            raise Unsupported(f"OpenCascade didn't finish it in {limit:.0f} seconds")

    def attempt(self, what, later=False):
        """Run `what`, and build; undo what it wrote when it fails. later=True: what it writes can't fail, so build with a later step."""
        blocks = [[p, list(c)] for p, c in self.blocks]
        parts, sk, used, mated, gone = {k: set(v) for k, v in self.parts.items()}, dict(self.sk), set(self.used), list(self.mated), set(self.gone)
        self.made.pop(self.now, None)
        try:
            if self.stale and not later:
                self.run()
            what()
            if later or self.blocks == blocks:
                self.stale = self.stale or self.blocks != blocks
            elif self.blocks:
                self.survives()
                self.run()
        except Exception:
            self.blocks, self.parts, self.sk, self.used, self.mated, self.gone = blocks, parts, sk, used, mated, gone
            self.made.pop(self.now, None)
            if any(p for p, _ in blocks):
                self.run()  # the model as it was, for the next step
            raise

    # Parameters

    def write_parameters(self):
        for p in self.params.values():
            if p["scope"] == self.scope and not p.get("owner"):
                self.user[p["id"]] = py_name(p["name"], self.taken, "param")
        waiting, done = dict(self.user), set()
        while waiting:  # in the order they need each other
            ready = [i for i in waiting if not any(r in waiting and r != i for r in self.refs(self.params[i]))] or list(waiting)[:1]
            for i in ready:
                self.head.append(f"{waiting.pop(i)} = {self.formula(self.params[i], own=True)}")
                done.add(i)

    @staticmethod
    def linked(p):
        """The parameters a formula refers to, in the order it numbers them."""
        try:
            return [r["target"]["value"] for r in p["definition"]["value"]["value"]["refs"]]
        except (KeyError, TypeError):
            return []

    def refs(self, p):
        return set(self.linked(p)) & set(self.user)

    @staticmethod
    def text(p):
        try:
            return p["definition"]["value"]["value"]["text"]
        except (KeyError, TypeError):
            return ""

    @staticmethod
    def value(p):
        """Its number, in mm or degrees (cadmpeg gives angles in radians)."""
        v = p["value"]["value"]
        return math.degrees(v) if ((p.get("kind") or {}).get("value") or {}).get("angle") == 1 else v

    def formula(self, p, own=False, depth=0):
        """The parameter's expression as Python: user parameters by name, others written out; else its number."""
        value = self.value(p)
        if not own and p["id"] in self.user:
            return self.user[p["id"]]
        text = re.sub(r"(?<=[\d.])\s*\[?(mm|deg)\]?(?![A-Za-z0-9_])", "", self.text(p)).replace("^", "**").replace(";", ",").strip()
        names = {q["name"]: q for q in self.params.values() if q["scope"] == p["scope"]}
        for i, r in enumerate(self.linked(p)):  # cadmpeg writes a parameter in a formula as $0, $1, ...
            if r in self.params:
                names[f"_ref{i}"] = self.params[r]
        text = re.sub(r"\$(\d+)", r"_ref\1", text)

        def sub(m):
            q = names.get(m[0])
            if q is None:
                raise ValueError(m[0])
            inner = self.formula(q, depth=depth + 1)
            return inner if inner.isidentifier() or re.fullmatch(r"[\d.]+", inner) else f"({inner})"
        try:
            if not text or depth > 8:
                raise ValueError
            code = re.sub(r"[A-Za-z_]\w*", sub, text)
            env = {n: self.value(self.params[i]) for i, n in self.user.items()}
            if any(not isinstance(n, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.operator, ast.unaryop, ast.Load))
                   for n in ast.walk(ast.parse(code, mode="eval"))) or abs(eval(code, {"__builtins__": {}}, env) - value) > 1e-6 * max(1, abs(value)):
                raise ValueError
            return num(ast.literal_eval(code)) if re.fullmatch(r"-?[\d.]+", code) else code
        except (ValueError, SyntaxError, TypeError, ZeroDivisionError, NameError):
            if text and not re.fullmatch(r"-?[\d.]+", text):
                self.notes.append(f"parameter {p['name']}: the formula `{self.text(p)}` is written as its number, {num(value)}")
            return num(value)

    def amount(self, v, sign=1):
        """(code, number) of a decoded amount, times `sign`."""
        if v["kind"] == "literal":
            return num(sign * v["value"]), sign * v["value"]
        if v["kind"] not in ("parameter", "negated"):
            raise Unsupported(f"an amount of kind {v['kind']}")
        p = self.params[v["value"]]
        if v["kind"] == "negated":
            sign = -sign
        code, value = self.formula(p), self.value(p)
        if sign < 0:
            code = num(-value) if re.fullmatch(r"-?[\d.]+", code) else f"-{code}" if code.isidentifier() else f"-({code})"
        return code, sign * value

    # Sketches

    @staticmethod
    def geometry(e):
        x = e["definition"]
        g = x["value"] if x["kind"] == "free" else x["value"].get("solved")
        return g or {"kind": "unread", "value": {}}

    def fixed(self, e):
        return e["definition"]["kind"] != "free"

    def plane(self, s):
        from build123d import Plane
        r = s["plane"].get("resolved")
        if not r:
            raise Unsupported("the sketch's plane couldn't be read")
        o, x, z = (tuple(round(v, 9) + 0.0 for v in xyz(r[k])) for k in ("origin", "x_axis", "z_axis"))
        for name in ("XY", "XZ", "YZ"):  # a base plane, moved along its normal
            p = getattr(Plane, name)
            along = p.z_dir.dot(Plane(o).origin)
            if (tuple(p.x_dir) == x and tuple(p.z_dir) == z) and (Plane(o).origin - p.z_dir * along).length < 1e-9:
                plane = Plane(origin=o, x_dir=x, z_dir=z)
                for offset, d in self.offsets(plane):  # on a construction plane: the formula it's placed with
                    if abs(along - d) < 1e-9:
                        return f"Plane.{name}.offset({offset})", plane
                    under = self.face_on(Plane(origin=plane.origin - plane.z_dir * d, x_dir=x, z_dir=z))
                    if under:
                        return f"plane_on(Plane.{name}, {under}).offset({offset})", plane
                face = self.face_on(plane) if abs(along) > 1e-9 else None
                if face:
                    return f"plane_on(Plane.{name}, {face})", plane
                return f"Plane.{name}" + (f".offset({num(along)})" if abs(along) > 1e-9 else ""), plane
        plane = Plane(origin=o, x_dir=x, z_dir=z)
        code = lambda o: "Plane(" + ", ".join(f"{k}=({', '.join(num(v) for v in t)})" for k, t in (("origin", o), ("x_dir", x), ("z_dir", z))) + ")"  # noqa: E731
        level = plane.origin.dot(plane.z_dir)
        face = self.face_on(plane) if abs(level) > 1e-9 else None
        if face:  # the face gives the height
            return f"plane_on({code(tuple(round(v, 9) + 0.0 for v in plane.origin - plane.z_dir * level))}, {face})", plane
        return code(o), plane

    def offsets(self, plane):
        """[(code, number)] of the construction planes this plane is on that are at an offset from something."""
        out = []
        for normal, level, value in self.datums:
            side = normal.dot(plane.z_dir)
            if abs(abs(side) - 1) < 1e-9 and abs(plane.origin.dot(normal) - level) < 1e-6:
                out.append(self.amount(value, 1 if side > 0 else -1))
        return out

    def datum(self, v):
        """Remember a construction plane at an offset, for the sketches on it. True when it is one."""
        from build123d import Vector
        e = v.get("element") or {}
        at = e.get("value") if isinstance(e.get("value"), dict) else {}
        inputs = at.get("inputs") or []
        if e.get("kind") != "plane" or len(inputs) != 1 or not at.get("resolved") or (inputs[0].get("value") or {}).get("kind") != "length" \
                or ((inputs[0].get("role") or {}).get("relation") or {}).get("kind") != "offset":
            return False
        normal = Vector(*xyz(at["resolved"]["normal"]))
        self.datums.append((normal, Vector(*xyz(at["resolved"]["origin"])).dot(normal), inputs[0]["value"]["value"]))
        return True

    def face_on(self, plane):
        """What plane_on() is given for this plane: a wall an earlier sketch draws in it, or a face the parts have in it. Fusion's file doesn't say (in a way we can read) which
        face a sketch was drawn on; any face in its plane moves with it as long as they stay in one plane."""
        from build123d import Axis
        if not self.built():
            return None
        for draft in (False, True):  # a wall drawn in an earlier sketch: surer than finding the face again
            for i, sk in self.sk.items():
                made = self.kernel._current["ns"].get(sk["name"])
                for e, name in sk["lines"].items() if made is not None else []:
                    if self.fixed(self.entities[e]) or bool(self.entities[e].get("construction")) != draft or self.geometry(self.entities[e])["kind"] != "line":
                        continue
                    a, b = (sk["plane"].from_local_coords((*uv(self.geometry(self.entities[e])["value"][x]), 0)) for x in ("start", "end"))
                    if abs(sk["plane"].z_dir.dot(plane.z_dir)) < 1e-9 and all(abs((p - plane.origin).dot(plane.z_dir)) < 1e-6 for p in (a, b)):
                        return f"{sk['name']}, {name}"
            if not draft:
                found = self.faces_in(plane)
                if found:  # by its place along the plane's normal rather than across it, or by size
                    up = next((k for k in "XYZ" if abs(plane.z_dir.dot(getattr(Axis, k).direction)) > 1 - 1e-6), None)
                    return min(found, key=lambda e: (not (up and re.search(rf"_by\(Axis\.{up}\)\[-?\d+\]$", e)), len(e)))
        return None

    def faces_in(self, plane):
        from build123d import GeomType
        found = []
        for i, (f, _, _) in enumerate(self.kernel._objs("face")):
            if f.geom_type == GeomType.PLANE and abs(abs(f.normal_at().dot(plane.z_dir)) - 1) < 1e-9 and abs((f.center() - plane.origin).dot(plane.z_dir)) < 1e-6:
                got = self.kernel.select("face", [i])["selectors"]
                found += [g["expr"] for g in got[:1] if not g["fragile"]]
        return found

    def built(self):
        return bool(self.blocks) and getattr(self.kernel, "_current", None) and self.kernel._current["shape"] is not None

    def traces(self, plane):
        """The curves of the earlier sketches in this plane (see c.trace): [(kind, key points, code, drawn whole, construction)],
        the lines that are drawn for real before the construction lines."""
        import caad
        c = caad.Constrained()
        c._line, c._plane = 0, plane
        out = []
        for i, sk in self.sk.items():
            made = self.kernel._current["ns"].get(sk["name"]) if self.built() else None
            for e, name in sk["lines"].items() if made is not None else []:
                if self.fixed(self.entities[e]):  # itself from elsewhere
                    continue
                try:
                    curve = eval(name, dict(self.kernel._current["ns"]))
                    t = c.trace(made, curve)
                except (TypeError, ValueError, NameError):
                    continue
                if isinstance(t, caad.Point):
                    continue
                whole = abs(abs(plane.z_dir.dot(sk["plane"].z_dir)) - 1) < 1e-9
                ends = [(t.start.x, t.start.y), (t.end.x, t.end.y)] if hasattr(t, "start") else []
                centre = [(t.center.x, t.center.y)] if hasattr(t, "center") else []
                kind = type(t).__name__.lower()
                out.append((bool(curve.construction), kind, ends if kind == "line" else [*centre, *ends, t.r], f"c.trace({sk['name']}, {name}", whole, bool(curve.construction)))
        return [x[1:] for x in sorted(out, key=lambda x: x[0])]

    def new(self, kind):
        while True:
            self.count[kind] = self.count.get(kind, 0) + 1
            name = f"{kind}{self.count[kind]}"
            if name not in self.taken:
                self.taken.add(name)
                return name

    def project_edges(self, plane):
        """The straight and round edges of the parts so far, flat on the sketch: [(kind, key points, part, index)]."""
        from build123d import GeomType, Vector
        out = []
        for i, (e, part, _) in enumerate(self.kernel._objs("edge")) if (getattr(self.kernel, "_current", None) or {}).get("shape") is not None else []:
            at = lambda v: (lambda q: (q.X, q.Y))(plane.to_local_coords(Vector(v)))  # noqa: E731
            if e.geom_type == GeomType.LINE:
                out.append(("line", [at(e.position_at(0)), at(e.position_at(1))], part, i))
            elif e.geom_type == GeomType.CIRCLE and abs(abs(e.normal().dot(plane.z_dir)) - 1) < 1e-6:
                out.append(("circle" if e.is_closed else "arc", [at(e.arc_center), at(e.position_at(0)), at(e.position_at(1)), e.radius], part, i))
        return out

    def write_sketch(self, s, part):
        import caad
        code, plane = self.plane(s)
        name = self.new("sk")
        mine = [e for e in self.entities.values() if e["sketch"] == s["id"]]
        curves = [e for e in mine if self.geometry(e)["kind"] in ("line", "circle", "arc")]
        odd = sorted({self.geometry(e)["kind"] for e in mine} - {"line", "circle", "arc", "point"})
        notes = [f"left out: {', '.join(odd)}"] if odd else []
        ends = {}  # curve id -> [point entities on it]
        for p in mine:
            if self.geometry(p)["kind"] == "point":
                for r in p.get("roles") or []:
                    ends.setdefault(r.get("of"), []).append(p)
        ref, at = {}, {}  # entity id -> code; code -> coordinates (points)
        body, names, projected, loose = [], {}, 0, 0
        projects = any(self.fixed(e) for e in curves)
        edges = self.project_edges(plane) if projects else []
        traces = self.traces(plane) if projects else []
        walls = lambda draft: [(code, ends) for kind, ends, code, _, d in traces if kind == "line" and d == draft]  # noqa: E731
        carriers, refs = {}, {}  # the fixed lines so far: name -> ends; the traces written for crossings: code -> name
        sure = {}  # the ends of those that follow earlier sketches: code -> coordinates
        tied = {"c.origin": (0, 0)} if "c.origin" in at else {}  # and of all that follow the model
        waiting = []  # projected lines to draw between crossings of the others
        near = lambda a, b: math.dist(a, b) < TOL  # noqa: E731

        def point(e, xy):  # the point of curve e at xy: an earlier one it shares, else its coordinates
            for p in ends.get(e["id"], []):
                if p["id"] in ref and near(at[ref[p["id"]]], xy):
                    return ref[p["id"]]
            return pair(xy)

        def known(e, made):  # made: {"line1.start": (x, y), ...}
            for k, xy in made.items():
                at[k] = xy
            for p in ends.get(e["id"], []):
                if p["id"] not in ref:
                    k = next((k for k, xy in made.items() if near(xy, uv(self.geometry(p)["value"]))), None)
                    if k:
                        ref[p["id"]] = k

        for p in mine:  # the origin, projected into the sketch
            if self.geometry(p)["kind"] == "point" and self.fixed(p) and near(uv(self.geometry(p)["value"]), (0, 0)):
                ref[p["id"]] = "c.origin"
                at["c.origin"] = (0, 0)

        patterns, copies = [], set()
        for con in self.constraints:
            if con["sketch"] == s["id"] and con["relation"]["kind"] == "pattern":
                try:
                    patterns.append(self.sketch_pattern(con["relation"]["value"], con["id"]))
                    copies |= {i for row in patterns[-1]["copies"] for i in row}
                except Unsupported:
                    pass  # its copies are drawn as they are, and it's reported below

        def join():
            nonlocal projected, loose
            left = list(waiting)
            while left:  # a line can hang on one that comes later, so go round until none is found
                stuck = []
                for e, n, a, b, made, draft in left:
                    ends = self.crossings(a, b, [*walls(False), *carriers.items(), *walls(True)], tied, body, refs)
                    if ends:
                        projected += 1
                        body.append(f"{n} = c.line({ends[0]}, {ends[1]}{draft})")
                        carriers[n] = (a, b)
                        tied.update(made)
                        known(e, made)
                    else:
                        stuck.append((e, n, a, b, made, draft))
                if len(stuck) == len(left):
                    break
                left = stuck
            for e, n, a, b, made, draft in left:
                loose += 1
                body.append(f"{n} = c.line({pair(a)}, {pair(b)}{draft})")
                body.append(f"c.fix({n}.start, {n}.end)")
                known(e, made)
            waiting.clear()

        for e in sorted((e for e in curves if e["id"] not in copies), key=lambda e: not self.fixed(e)):  # projected ones first: the rest is drawn to them
            if not self.fixed(e):
                join()  # the projected ones are done
            g = self.geometry(e)
            k, v = g["kind"], g["value"]
            n = names[e["id"]] = ref[e["id"]] = self.new(k)
            draft = ", construction=True" if e.get("construction") else ""
            if k == "line":
                a, b = uv(v["start"]), uv(v["end"])
                want, made = [a, b], {f"{n}.start": a, f"{n}.end": b}
                draw = lambda: f"{n} = c.line({point(e, a)}, {point(e, b)}{draft})"  # noqa: E731, B023
            elif k == "circle":
                want, made = [uv(v["center"]), v["radius"]], {f"{n}.center": uv(v["center"])}
                draw = lambda: f"{n} = c.circle({point(e, uv(v['center']))}, {num(v['radius'])}{draft})"  # noqa: E731, B023
            else:
                o, r = uv(v["center"]), v["radius"]
                a, b = ((o[0] + r * math.cos(t), o[1] + r * math.sin(t)) for t in (v["start"], v["end"]))
                if v["end"] < v["start"]:
                    a, b = b, a
                want, made = [o, a, b, r], {f"{n}.center": o, f"{n}.start": a, f"{n}.end": b}
                draw = lambda: f"{n} = c.arc({point(e, o)}, {point(e, a)}, {point(e, b)}{draft})"  # noqa: E731, B023
            if self.fixed(e):
                hit = None
                matches = lambda ek, ew: (near(ew[0], a) and near(ew[1], b) or near(ew[0], b) and near(ew[1], a)) if k == "line" else \
                    near(ew[0], want[0]) and abs(ew[-1] - v["radius"]) < TOL and (k == "circle" or {*[tuple(round(q, 2) for q in x) for x in ew[1:3]]} == {tuple(round(q, 2) for q in x) for x in (a, b)})  # noqa: E731, B023
                drawn = next(((tc, tw) for tk, tw, tc, whole, _ in traces if tk == k and whole and matches(tk, tw)), None)
                if drawn:  # the earlier sketch's curve itself: surer than finding the edge it made again
                    projected += 1
                    body.append(f"{n} = {drawn[0]}, construction={bool(e.get('construction'))})")
                    if k == "line":
                        if near(drawn[1][0], b):
                            made = {f"{n}.start": b, f"{n}.end": a}
                        carriers[n] = (a, b)
                        sure.update(made)
                        tied.update(made)
                    known(e, made)
                    continue
                tips = self.crossings(a, b, walls(False), sure, body, refs) if k == "line" else None
                if tips:
                    projected += 1
                    body.append(f"{n} = c.line({tips[0]}, {tips[1]}{draft})")
                    carriers[n] = (a, b)
                    sure.update(made)
                    tied.update(made)
                    known(e, made)
                    continue
                for ek, ew, owner, i in edges:
                    if ek != k:
                        continue
                    if matches(ek, ew):
                        got = self.kernel.select("edge", [i], one=True)["selectors"]
                        if got and not got[0]["fragile"] and (hit is None or len(got[0]["expr"]) < len(hit[0])):
                            hit = (got[0]["expr"], ew)
                if hit:
                    projected += 1
                    body.append(f"{n} = c.project({hit[0]}, construction={bool(e.get('construction'))}{', sort_ends=True' if k == 'line' else ''})")
                    if k == "line":
                        carriers[n] = (a, b)
                        if (round(b[0], 5), b[1]) < (round(a[0], 5), a[1]):
                            made = {f"{n}.start": b, f"{n}.end": a}
                        tied.update(made)
                elif k == "line":
                    waiting.append((e, n, a, b, made, draft))
                    continue
                else:
                    loose += 1
                    body.append(f"{n} = c.{k}(" + (f"{pair(a)}, {pair(b)}" if k == "line" else f"{pair(want[0])}, {num(want[1])}" if k == "circle" else ", ".join(pair(x) for x in want[:3])) + draft + ")")
                    body.append(f"c.fix({', '.join([f'{n}.center'] if k == 'circle' else [f'{n}.start', f'{n}.end'])})")
                    if k == "circle":
                        body.append(f"c.radius({n}, {num(want[1])})")
            else:
                body.append(draw())
            known(e, made)
        join()
        for pat in patterns:
            center = next((ref[i] for i in [pat["center"]] if i in ref), "c.origin" if near(pat["at"], (0, 0)) else pair(pat["at"]))
            n = self.new("pattern")
            body.append(f"{n} = c.circular_pattern([{', '.join(names[i] for i in pat['seeds'])}], {pat['count']}, {center}{pat['angle']})")
            for k, row in enumerate(pat["copies"]):
                for j, i in enumerate(row):
                    e, code_ = self.entities[i], f"{n}[{k}][{j}]"
                    ref[i] = names[i] = code_
                    known(e, {f"{code_}.{end}": turned(xy, pat["at"], pat["step"] * (k + 1)) for end in ("start", "end", "center")
                              for xy in [at.get(f"{names[pat['seeds'][j]]}.{end}")] if xy})
        onto, drilled = [], {}  # where holes go: points of their own, on what is drawn there
        for i in self.drills.get(s["id"], []):
            p = self.entities[i]
            n = drilled[i] = self.new("point")
            body.append(f"{n} = c.point{pair(uv(self.geometry(p)['value']))}")
            if i in ref:
                onto.append((f"c.coincident({n}, {ref[i]})", False))
            else:
                ref[i], at[n] = n, uv(self.geometry(p)["value"])
                if self.fixed(p):
                    onto.append((f"c.fix({n})", False))
        done = {pat["id"] for pat in patterns}
        fixed = {e["id"] for e in mine if self.fixed(e)}

        wanted, dropped = onto, []
        for con in self.constraints:
            if con["sketch"] != s["id"] or con["id"] in done:
                continue
            try:
                wanted += [(line, dim) for line, dim in self.relation(con["relation"], ref, at, fixed, body)]
            except Unsupported as e:
                dropped.append(str(e))
            except (KeyError, TypeError) as e:  # a form of it not met before costs the constraint, not the sketch
                dropped.append(f"{con['relation']['kind']} (its {e} couldn't be read)")
        kept, more, moved, dof = self.settle(caad, plane, body, list(dict.fromkeys(wanted)))
        dropped += more
        lines = [f"with BuildSketch({code}, mode=Mode.PRIVATE) as {name}:", "    with Constrained() as c:"]
        lines += [f"        {ln}" for ln in body + kept] or ["        pass"]
        if projected:
            notes.append(f"{projected} projected edges follow the model")
        if loose:
            notes.append(f"{loose} projected lines are fixed where they were")
        if dropped:
            notes.append(f"{len(dropped)} constraints left out: " + "; ".join(sorted(set(dropped))[:6]))
        if moved > TOL:
            notes.append(f"solving moved it by {moved:.3f} mm")
        self.sk[s["id"]] = {"name": name, "plane": plane, "code": code, "lines": names, "points": drilled}
        self.put(part, f"# Fusion: {self.features[s['owner']]['name']}\n" + "\n".join(lines))
        return notes, "partly" if odd or moved > TOL else "ok"

    def crossings(self, a, b, lines, at, body, refs):
        """Code for the ends of a projected line that follow the model: each the end of an earlier one (`at`), or where
        two of `lines` [(code, ends)] cross, the first ones preferred. None when they can't be found. Traces that get
        used are written to `body` and named in `refs`."""
        def off(p, q, r):
            return abs((r[0] - q[0]) * (p[1] - q[1]) - (r[1] - q[1]) * (p[0] - q[0])) / math.dist(q, r)

        def square(x, y):
            (p, q), (r, s) = x[1], y[1]
            return abs((q[0] - p[0]) * (s[1] - r[1]) - (q[1] - p[1]) * (s[0] - r[0])) > 1e-3 * math.dist(p, q) * math.dist(r, s)

        out = []
        for p in (a, b):
            code = next((k for k, xy in at.items() if math.dist(xy, p) < TOL), None)
            if code is None:
                here = sorted((x for x in lines if off(p, *x[1]) < TOL), key=lambda x: off(a, *x[1]) + off(b, *x[1]) > TOL)  # along the line itself first
                code = next(((x[0], y[0]) for i, x in enumerate(here) for y in here[i + 1:] if square(x, y)), None)
                if code is None:
                    return None
            out.append(code)
        for i, code in enumerate(out):
            if isinstance(code, tuple):
                for x in code:
                    if x.startswith("c.trace(") and x not in refs:
                        refs[x] = self.new("ref")
                        body.append(f"{refs[x]} = {x})")
                out[i] = f"c.crossing({', '.join(refs.get(x, x) for x in code)})"
        return out

    def sketch_pattern(self, v, record):
        """A circular sketch pattern, checked: its copies are where turning the originals puts them."""
        layout = v["layout"]
        if layout["kind"] != "circular" or layout["value"]["spacing"]["kind"] != "span":
            raise Unsupported("a sketch pattern")
        spacing, c = layout["value"]["spacing"]["value"], self.entities.get(layout["value"]["center"].get("value"))
        if c is None or self.geometry(c)["kind"] != "point" or any(self.fixed(self.entities[i]) for i in v["seeds"]):
            raise Unsupported("a sketch pattern")
        (count, n), (angle, span) = self.amount(spacing["count"]), self.amount(spacing["span"])
        n, whole, o = round(n), abs(abs(span) - 360) < 1e-9, uv(self.geometry(c)["value"])
        step = math.radians(span / n if whole else span / max(n - 1, 1))
        rows = [row["entities"] for row in sorted(v["instances"], key=lambda row: row["index"])]
        if len(rows) != n - 1:
            raise Unsupported("a sketch pattern with copies left out")

        def right(rows):
            pairs = [(k, self.geometry(self.entities[i]), self.geometry(self.entities[j])) for k, row in enumerate(rows) for i, j in zip(v["seeds"], row)]
            return all(a["kind"] == b["kind"] and all(math.dist(turned(x, o, step * (k + 1)), y) < TOL for x, y in zip(marks(a), marks(b)))
                       for k, a, b in pairs)
        if not right(rows):
            rows = rows[::-1]  # numbered clockwise: all the way round it's the same pattern
            if not whole or not right(rows):
                raise Unsupported("a sketch pattern whose copies aren't where they'd be")
        drawn = [k for k, i in enumerate(v["seeds"]) if self.geometry(self.entities[i])["kind"] != "point"]  # ends come with their curves
        if not drawn:
            raise Unsupported("a sketch pattern of points")
        return {"id": record, "seeds": [v["seeds"][k] for k in drawn], "copies": [[row[k] for k in drawn] for row in rows], "center": c["id"], "at": o, "count": count, "step": step,
                "angle": "" if whole else f", {angle}"}

    def relation(self, rel, ref, at, fixed, body):
        """A decoded constraint as [(code, is a dimension)]; Unsupported when CAAD has no counterpart."""
        k, v = rel["kind"], rel["value"]

        def item(o):
            if isinstance(o, str):
                o = {"kind": "entity", "value": o}
            if o["kind"] == "frame":
                axis = {"origin": "c.origin", "x_axis": "c.x_axis", "y_axis": "c.y_axis"}.get(o["value"])
                if axis:
                    if axis == "c.origin":
                        at.setdefault(axis, (0, 0))
                    return axis, "point" if o["value"] == "origin" else "line", None, True
            e = self.entities.get(o.get("value")) if o["kind"] == "entity" else None
            if e is None:
                raise Unsupported(f"{k}: refers to something unread")
            g = self.geometry(e)
            if e["id"] not in ref:
                if g["kind"] != "point":
                    raise Unsupported(f"{k}: on a {g['kind']}")
                xy = uv(g["value"])
                n = ref[e["id"]] = self.new("point")
                at[n] = xy
                body.append(f"{n} = c.point({num(xy[0])}, {num(xy[1])}{', construction=True' if e.get('construction') or self.fixed(e) else ''})")
                if self.fixed(e):
                    body.append(f"c.fix({n})")
            return ref[e["id"]], g["kind"], g["value"], e["id"] in fixed

        def two(a, b):
            a, b = item(a), item(b)
            return (a, b) if a[1] == "point" or b[1] != "point" else (b, a)
        if k in ("coincident", "concentric"):
            a, b = two(v["a"], v["b"])
            if a[3] and b[3]:
                return []
            center = lambda x: f"{x[0]}.center" if x[1] in ("circle", "arc") else x[0]  # noqa: E731
            if k == "concentric":
                return [] if center(a) == center(b) else [(f"c.coincident({center(a)}, {center(b)})", False)]
            if b[1] == "point":
                return [] if a[0] == b[0] else [(f"c.coincident({a[0]}, {b[0]})", False)]
            if a[1] == "point":
                return [] if a[0].split(".")[0] == b[0] else [(f"c.on({a[0]}, {b[0]})", False)]
            if a[1] == b[1] == "line":
                k = "collinear"
            else:
                raise Unsupported(f"coincident {a[1]} and {b[1]}")
        if k == "collinear":
            a, b = item(v["a"]), item(v["b"])
            if a[3] and b[3]:
                return []
            a, b = (b, a) if b[3] else (a, b)
            return [(f"c.on({b[0]}.start, {a[0]})", False), (f"c.on({b[0]}.end, {a[0]})", False)]
        if k in ("horizontal", "vertical"):
            got = [item(v[x]) for x in ("a", "b") if v.get(x)]
            return [] if all(g[3] for g in got) else [(f"c.{k}({', '.join(g[0] for g in got)})", False)]
        if k in ("parallel", "perpendicular", "tangent"):
            a, b = item(v["a"]), item(v["b"])
            return [] if a[3] and b[3] else [(f"c.{k}({a[0]}, {b[0]})", False)]
        if k == "equal":
            got = [item(m) for m in v["members"]]
            if len({g[1] == "line" for g in got}) > 1 or any(g[1] == "point" for g in got):
                raise Unsupported("equal: mixed shapes")
            return [] if all(g[3] for g in got) else [(f"c.equal({', '.join(g[0] for g in got)})", False)]
        if k == "midpoint":
            p, line = item(v["point"]), item(v["of"])
            if line[1] != "line":
                raise Unsupported("midpoint of an arc")
            return [(f"c.midpoint({p[0]}, {line[0]})", False)]
        if k == "native" and v["kind"] == "f3d:midpoint":
            p, line = two(*v["operands"][:2])
            if p[1] == "point" and line[1] == "line":
                return [(f"c.midpoint({p[0]}, {line[0]})", False)]
        if k == "symmetric":
            a, b, about = item(v["a"]), item(v["b"]), item(v["about"])
            if a[1] != b[1]:
                raise Unsupported("symmetric: different shapes")
            if a[1] == "point":
                return [(f"c.symmetric({a[0]}, {b[0]}, {about[0]})", False)]
            if a[1] == "circle":
                return [(f"c.symmetric({a[0]}.center, {b[0]}.center, {about[0]})", False), (f"c.equal({a[0]}, {b[0]})", False)]
            if about[1] != "line" or not about[2]:
                raise Unsupported("symmetric about this")
            p, q = uv(about[2]["start"]), uv(about[2]["end"])
            dx, dy = q[0] - p[0], q[1] - p[1]
            def image(z):
                t = ((z[0] - p[0]) * dx + (z[1] - p[1]) * dy) / (dx * dx + dy * dy)
                return (2 * (p[0] + t * dx) - z[0], 2 * (p[1] + t * dy) - z[1])
            straight = math.dist(image(at[f"{a[0]}.start"]), at[f"{b[0]}.start"]) < TOL
            other = ("start", "end") if straight else ("end", "start")
            return [(f"c.symmetric({a[0]}.{x}, {b[0]}.{y}, {about[0]})", False) for x, y in zip(("start", "end"), other)] + \
                ([(f"c.symmetric({a[0]}.center, {b[0]}.center, {about[0]})", False)] if a[1] == "arc" else [])
        if k == "fixed":
            a = item(v["of"])
            ends = {"point": [a[0]], "line": [f"{a[0]}.start", f"{a[0]}.end"], "circle": [f"{a[0]}.center"], "arc": [f"{a[0]}.start", f"{a[0]}.end"]}[a[1]]
            return [] if a[3] else [(f"c.fix({', '.join(ends)})", False)]
        if k == "radial":
            a = item(v["of"])
            code, value = self.amount(v["value"])
            if value < 0:
                code = self.amount(v["value"], -1)[0]
            return [(f"c.{'diameter' if v.get('measure') == 'diameter' else 'radius'}({a[0]}, {code})", True)]
        if k == "distance":
            a, b = two(v["a"], v["b"])
            code, value = self.amount(v["value"])
            if value < 0:
                code, value = self.amount(v["value"], -1)
            along = (v.get("along") or {}).get("kind", "aligned")
            for i in (0, 1):  # a round item is measured from its centre
                if (a, b)[i][1] in ("circle", "arc"):
                    x = ((a, b)[i][0] + ".center", "point", None, (a, b)[i][3])
                    a, b = (x, b) if i == 0 else (a, x)
            if a[1] == "line":
                a = (f"{a[0]}.start", "point", None, a[3])
            if b[1] == "line":
                return [(f"c.distance({a[0]}, {b[0]}, {code})", True)]
            if along == "aligned":
                same = a[0].rsplit(".", 1)
                if a[0].split(".")[0] == b[0].split(".")[0] and len(same) == 2 and {a[0].rsplit(".")[-1], b[0].rsplit(".")[-1]} == {"start", "end"}:
                    return [(f"c.length({same[0]}, {code})", True)]
                return [(f"c.distance({a[0]}, {b[0]}, {code})", True)]
            i = {"horizontal": 0, "vertical": 1, "u": 0, "v": 1}.get(along)
            if i is None:
                raise Unsupported(f"a distance along {along}")
            a, b = (a, b) if at[a[0]][i] <= at[b[0]][i] else (b, a)
            return [(f"c.{'hv'[i]}distance({a[0]}, {b[0]}, {code})", True)]
        if k == "angle":
            got = v.get("between") or {}
            if got and got.get("kind") != "between":
                raise Unsupported(f"an angle given by {got.get('kind')}")
            a, b = (item(q) for q in (got["value"] if got else (v["a"], v["b"])))
            if a[1] != "line" or b[1] != "line":
                raise Unsupported(f"an angle between a {a[1]} and a {b[1]}")
            return [(f"c.angle({a[0]}, {b[0]}, {self.amount(v['value'])[0]})", True)]
        if k == "offset":
            out = []
            code, value = self.amount(v["distance"])
            if value < 0:
                code = self.amount(v["distance"], -1)[0]
            for p, q in v["pairs"]:
                a, b = item(p), item(q)
                if a[1] == b[1] == "line":
                    out += [(f"c.parallel({a[0]}, {b[0]})", False), (f"c.distance({b[0]}.start, {a[0]}, {code})", True)]
                else:
                    raise Unsupported("offset of an arc")
            return out
        raise Unsupported({"pattern": "a sketch pattern (its copies are drawn, not linked)"}.get(k, f"{k} {v.get('kind', '') if isinstance(v, dict) else ''}".strip()))

    def settle(self, caad, plane, body, wanted):
        """The constraints the solver agrees with at the geometry as decoded: (kept, reasons for the rest, how far
        solving moved a point, degrees of freedom left)."""
        env = {**self.kernel._env(), **{n: self.value(self.params[i]) for i, n in self.user.items()}}
        wanted = sorted(wanted, key=lambda w: not w[1])  # dimensions first: when two say the same, the size stays
        dropped = []
        while True:
            c = caad.Constrained()
            c._line, c._plane = 0, plane
            env["c"] = c
            for line in body:
                exec(line, env)
            fixed = len(c._constraints)
            owner = {}
            entities = None
            for i, (line, _) in enumerate(wanted):
                first = len(c._constraints)
                try:
                    exec(line, env)
                except (TypeError, ValueError, AttributeError) as e:
                    dropped.append(f"{line} ({e})")
                    wanted.pop(i)
                    break
                for con in c._constraints[first:]:
                    owner[con[0]["id"]] = i
            else:
                entities = c._by_id()
                off = {owner[con[0]["id"]] for con in c._constraints[fixed:] if caad._residual(con[0], entities) > TOL}
                if off:
                    dropped += [f"{wanted[i][0]} (the drawing doesn't satisfy it)" for i in off]
                    wanted = [w for i, w in enumerate(wanted) if i not in off]
                    continue
                start = {e.id: (e.x, e.y) for e in c._entities if isinstance(e, caad.Point)}
                r = caad._solver()(c._primitives())
                bad = [owner[i] for i in r["conflicting"] if i in owner]
                if not bad:
                    bad = [owner[i] for i in r["redundant"] if i in owner]
                    if bad:  # already said by the others: leaving it out loses nothing
                        geometric = [i for i in bad if not wanted[i][1]]
                        i = max(geometric or bad)
                        if wanted[i][1]:
                            dropped.append(f"{wanted[i][0]} (already implied)")
                        wanted.pop(i)
                        continue
                if bad:
                    i = max(bad)
                    dropped.append(f"{wanted[i][0]} (conflicts)")
                    wanted.pop(i)
                    continue
                if r["status"] not in (0, 1):
                    if not wanted:
                        raise Unsupported("its geometry can't be solved")
                    dropped.append(f"{wanted.pop()[0]} (can't be solved)")
                    continue
                moved = max([math.dist(start[p["id"]], (p["x"], p["y"])) for p in r["primitives"] if p["id"] in start] or [0])
                return [w[0] for w in wanted], dropped, moved, r["dof"]

    # Regions and bodies

    def region(self, reg):
        """The decoded region as a face in the sketch's coordinates."""
        from build123d import Edge, Face, Plane, Wire

        def edge(m):
            g = self.geometry(self.entities[m["entity"]])
            k, v, part = g["kind"], g["value"], m.get("fragment")
            if k == "line":
                return Edge.make_line(*((uv(x) for x in part["ends"]) if part else (uv(v["start"]), uv(v["end"]))))
            if k not in ("circle", "arc"):
                raise Unsupported(f"its profile has a {k}")
            o = uv(v["center"])
            if k == "circle" and not part:
                return Edge.make_circle(v["radius"], Plane(o))
            s, t = (math.atan2(p[1] - o[1], p[0] - o[0]) for p in map(uv, part["ends"])) if part else (v["start"], v["end"])
            while t <= s + 1e-9:
                t += 2 * math.pi
            return Edge.make_circle(v["radius"], Plane(o), math.degrees(s), math.degrees(t))

        def wire(loop):
            ws = Wire.combine([edge(m) for m in loop], tol=TOL)
            if len(ws) != 1 or not ws[0].is_closed:
                raise Unsupported("its profile's outline isn't closed")
            return ws[0]
        return Face(wire(reg["outer"]), [wire(h) for h in reg.get("holes") or []])

    def profile(self, ref):
        """(sketch record, code) of the sketch regions a feature uses."""
        import caad
        got = picks(ref)
        if got and all(p["target"]["kind"] == "native" and (p.get("witness") or {}).get("surface") for p in got):
            return self.face_profile(got, ref.get("at"))
        if len(got) == 1 and got[0]["target"]["kind"] == "native":  # a profile cadmpeg couldn't tell: plain when its sketch has only one area
            within = (got[0]["target"].get("value") or {}).get("within") or {}
            sk = self.sk.get(within.get("value")) if within.get("kind") == "sketch" else None
            if sk and len(areas := caad._sketch_areas(self.kernel._current["ns"][sk["name"]])) == 1:
                if self.kernel._current["ns"][sk["name"]].sketch is None:  # closed only where its lines cross
                    cur = self.kernel._current
                    return sk, f"regions({sk['name']}, {self.kernel._region_codes(cur['src'], None, cur['ns'], cur['ns'][sk['name']], areas, sk['name'])[0]})"
                return sk, f"{sk['name']}.sketch"
            if sk:
                raise Unclear(sk)
        elif got and all(p["target"]["kind"] == "native" for p in got):  # several of them, or some of them known
            within = {w.get("value") for p in got if (w := (p["target"].get("value") or {}).get("within") or {}).get("kind") == "sketch"}
            if len(within) == 1 and next(iter(within)) in self.sk:
                raise Unclear(self.sk[within.pop()])
        if any(p["target"]["kind"] != "sketch_region" for p in got):
            for p in got:
                if words := self.words(p["target"].get("value")):
                    raise Unsupported(words)
            raise Unsupported("its profile isn't a sketch region")
        ids = {p["target"]["value"]["sketch"] for p in got}
        if len(ids) != 1 or next(iter(ids)) not in self.sk:
            raise Unsupported("its sketch wasn't imported" if len(ids) == 1 else "it uses several sketches at once")
        sk = self.sk[ids.pop()]
        faces = [self.region(p["target"]["value"]["region"]) for p in got]
        cur = self.kernel._current
        areas = caad._sketch_areas(cur["ns"][sk["name"]])
        if "codes" not in sk:
            sk["codes"] = self.kernel._region_codes(cur["src"], None, cur["ns"], cur["ns"][sk["name"]], areas, sk["name"])
            sk["within"] = [caad._region_point(a) for a in areas]
        chosen, total, rings = [], 0, [caad._rings(f) for f in faces]
        for a, code, p in zip(areas, sk["codes"], sk["within"]):
            if any(caad._inside(r, *p) for r in rings):
                chosen.append(code)
                total += a.area
        want = sum(f.area for f in faces)
        if abs(total - want) > max(1e-3 * want, 1e-3):
            raise Unsupported(f"its profile has an area of {want:.2f} mm² in Fusion and {total:.2f} here")
        if len(chosen) == len(areas) == 1 and cur["ns"][sk["name"]].sketch is not None:
            return sk, f"{sk['name']}.sketch"
        return sk, f"regions({sk['name']}, {', '.join(chosen)})"

    def face_profile(self, got, at=None):
        """The same for faces of the model: no sketch, but a plane with the way the faces look."""
        from build123d import Plane, Vector
        every = self.faces_now()[0]
        ix = sorted({self.flat_face(p, at=at) for p in got})
        out = [every[i][0].normal_at() for i in ix]
        if any(n.dot(out[0]) < 1 - 1e-6 for n in out):
            raise Unsupported("its faces look different ways")
        turned_ = out[0].dot(Vector(*xyz(got[0]["witness"]["surface"]["normal"]))) < 0
        code = self.kernel.select("face", ix)["selectors"][0]["expr"]
        return {"name": None, "plane": Plane(every[ix[0]][0].center(), z_dir=out[0]), "turned": turned_}, code

    def keys(self, shape, floor=0.02, among=None):
        """The final bodies (or those `among` them) this solid still holds, by overlap."""
        out = {}
        for k, f in self.finals.items():
            if among is not None and k not in among:
                continue
            v = overlap(shape, f)
            if v > floor * min(shape.volume, f.volume):
                out[k] = v
        return out

    def newborn(self, shape, among=None):
        """The bodies a new solid is: those this step made in Fusion, and the ones split off it later."""
        mine = self.born.get(self.now)
        if not mine:
            return set(self.keys(shape))
        mine = mine if among is None else among
        return set(mine) | set(self.keys(shape, among={k for k in self.finals if k not in mine and self.kinds.get(k, "split") == "split"}))

    def resolved(self, ref):
        return {r["value"] for p in picks(ref) for r in p.get("resolved") or [] if r["kind"] == "body"}

    def targets(self, bodies):
        """The parts a feature's chosen bodies are now."""
        hit = [p for p, held in self.parts.items() if held & bodies]
        return hit or (list(self.parts) if len(self.parts) == 1 else [])

    def add_part(self, held):
        """A new part holding these bodies, named after the first of them that is left at the end, else after its step."""
        last = sorted((k for k in held if k in self.finals), key=list(self.finals).index)
        step = self.features[self.now]["name"] if held and not last and self.now else None
        name = py_name((self.body_names.get(last[0]) if last else None) or step or (self.name if len(self.finals) == 1 else None), self.taken, "body")
        self.parts[name] = set(held)
        return name

    # Steps

    def frame(self, component):
        """Where a component's own coordinates are in the design (the first place it is used)."""
        at = self.paths.get(component) or [((), UNIT)]
        return matrix(at[0][1])

    def shift(self, source, part=None, bodies=()):
        """From the coordinates of a component to those a part (or these bodies) is in: a Location, or None when they are the same."""
        of = {self.component.get(b) for b in (self.parts[part] if part else bodies)} - {None}
        to = next(iter(of)) if len(of) == 1 else self.scope
        if to == source:
            return None
        way = self.frame(to).inverse() * self.frame(source)
        return None if same_place(way, matrix(UNIT)) else way

    def earlier(self, part):
        """Ways from the design's coordinates to a part's for the places its component may have had before."""
        yield None
        held = [matrix(m) for m in [m for at in self.paths.values() for _, m in at] + [o["transform"] for o in self.occurrences.values()]]
        for f in self.features.values():
            o = f["definition"]["operation"]
            if o["kind"] == "native" and o["value"].get("kind") == "f3d:Position":
                for k, row in (o["value"].get("native_options") or {}).items():
                    v = plain_value(row)
                    if k.startswith("f3d:row:") and isinstance(v, list) and len(v) > 1 and isinstance(v[1], list) and len(v[1]) == 16:
                        held.append(matrix([[x * (10 if j == 3 else 1) for j, x in enumerate(v[1][i:i + 4])] for i in (0, 4, 8)]))  # in cm
        for m in held:
            yield m.inverse()
        for a in held:
            for b in held:
                yield (a * b).inverse()

    def has_it(self, part, tool):
        """Is this a finished body from a STEP file, that a cut runs along the inside of?"""
        return bool(self.parts[part] & self.from_file) and self.shapes()[part].distance_to(tool) < 1e-3

    def cut_fits(self, shape, tool, part):
        there = [self.finals[k] for k in self.parts[part] if k in self.finals]
        took = overlap(shape, tool)
        return bool(there) and took > 1e-6 and sum(overlap(tool, f) for f in there) < 0.01 * took

    def drawn_in(self, v):
        """The component whose coordinates a feature's profile is in: its sketch's, which can be another than its body's."""
        ids = {p["target"]["value"]["sketch"] for p in ((v.get("profile") or {}).get("picks") or {}).get("value") or [] if p["target"]["kind"] == "sketch_region"} \
            if ((v.get("profile") or {}).get("picks") or {}).get("kind") == "named" else set()
        owner = next((f for f, s in self.sketch_of.items() if s["id"] in ids), self.now)
        c = (self.features.get(owner) or {}).get("component")
        return c if c in self.paths else self.scope

    def boolean(self, out, code, tool, name):
        """Write `code` (a call without its closing bracket) for each part it changes, or for new parts."""
        b = out["boolean"]
        op = (b.get("op") or b)["kind"]
        tag = f"# Fusion: {name}\n"
        if op in ("new_body", "new_component"):
            for s in ([tool] if len(tool.solids()) == 1 else [tool]):
                self.put(self.add_part(self.newborn(s)), f"{tag}{code})")
            return
        if op not in OPS:
            raise Unsupported(f"the operation {op}")
        targets = b.get("targets") or {}
        hit = self.targets(self.resolved(targets)) if targets.get("kind") == "selected" else list(self.parts)
        shapes = self.shapes()
        ways = {p: self.shift(self.drawn_in(self.features[self.now]["definition"]["operation"].get("value") or {}), p) for p in hit}
        for p in hit if op == "cut" else []:  # a component that has moved since: where it was, told by what the cut left
            if p in shapes and overlap(shapes[p], tool.moved(ways[p]) if ways[p] else tool) < 1e-6:
                ways[p] = next((w for w in self.earlier(p) if self.cut_fits(shapes[p], tool.moved(w) if w else tool, p)), ways[p])
        moved = {p: tool.moved(w) if w else tool for p, w in ways.items()}
        hit = [p for p in hit if p in shapes and (overlap(shapes[p], moved[p]) > 1e-6 or op == "join" and touching(shapes[p], moved[p]))]
        if hit and any(ways[p] for p in hit):  # drawn in the coordinates of another component
            if len(hit) > 1 and op == "join":
                raise Unsupported("it joins bodies of several components")
            for p in hit:
                w = ways[p]
                one = f"{code}, mode=Mode.PRIVATE){f'.moved({at_code(w)})' if w else ''}"
                self.put(p, f"{tag}add({one}{', mode=' + OPS[op] if OPS[op] else ''})")
            return
        if not hit and op == "cut" and any(self.has_it(p, moved[p]) for p in ways if p in shapes):
            return ["the body it cuts has no timeline of its own: its STEP file has the cut already"]
        if not hit:
            raise Unsupported("it doesn't touch any of its bodies")
        if op == "join" and len(hit) > 1:
            first, *rest = sorted(hit, key=lambda p: not self.parts[p] & set(self.finals))  # the one that is left
            self.put(first, f"{tag}{code})")
            for p in rest:  # used up by it
                self.put(first, f"{tag}add({p}.part)")
                self.used.add(p)
                self.parts.pop(p)
            return
        if len(hit) == 1:  # what a cut splits off is still this part
            self.parts[hit[0]] |= self.born.get(self.now) or set()
        for p in hit:
            self.put(p, f"{tag}{code}{', mode=' + OPS[op] if OPS[op] else ''})")

    @staticmethod
    def starts_at(v, plane):
        """How far along the plane's normal the flat face is that an extrude starts at."""
        from build123d import Vector
        got = [(p.get("witness") or {}).get("surface") or {} for p in picks(v["faces"])]
        if not got or any(q.get("kind") != "plane" or abs(abs(Vector(*xyz(q["normal"])).dot(plane.z_dir)) - 1) > 1e-6 for q in got):
            raise Unsupported("it starts at a face that isn't parallel to its sketch")
        far = [(Vector(*xyz(q["origin"])) - plane.origin).dot(plane.z_dir) for q in got]
        if max(far) - min(far) > TOL:
            raise Unsupported("it starts at faces at different heights")
        return far[0]

    @staticmethod
    def stop(end, plane):
        """How far along the plane's normal a side goes that ends at a flat face or plane square to it; None when it ends another way."""
        from build123d import Vector
        if end["kind"] == "to_plane":
            at = end["value"].get("resolved")
        elif end["kind"] == "to_geometry":
            got = picks(end["value"]["target"])
            at = (got[0].get("witness") or {}).get("surface") if len(got) == 1 else None
            at = at if at and at["kind"] == "plane" else None
        else:
            return None
        if not at:
            raise Unsupported("what it ends at couldn't be read")
        if abs(abs(Vector(*xyz(at["normal"])).dot(plane.z_dir)) - 1) > 1e-6:
            raise Unsupported("it ends at a face that isn't parallel to its sketch")
        return (Vector(*xyz(at["origin"])) - plane.origin).dot(plane.z_dir)

    def guessed(self, v, name, sk):
        """An extrude whose sketch areas cadmpeg couldn't read: those that fit the finished bodies, or Unsupported."""
        import caad
        b = v["output"]["boolean"]
        op = (b.get("op") or b)["kind"]
        targets = b.get("targets") or {}
        if op not in ("cut", "join", "new_body"):
            raise Unsupported("its profile couldn't be read")
        cur = self.kernel._current
        areas = caad._sketch_areas(cur["ns"][sk["name"]])
        if len(areas) > 60:
            raise Unsupported("its profile couldn't be read")
        codes = self.kernel._region_codes(cur["src"], None, cur["ns"], cur["ns"][sk["name"]], areas, sk["name"])
        now = self.shapes()
        hit = [] if op == "new_body" else self.targets(self.resolved(targets)) if targets.get("kind") == "selected" else list(self.parts)
        here = [now[p] for p in hit if p in now]
        wanted = self.born.get(self.now) or set() if op == "new_body" else {k for p in hit for k in self.parts[p]}
        there = [self.finals[k] for k in wanted if k in self.finals] or (list(self.finals.values()) if op == "new_body" and not wanted else [])
        if not there:
            raise Unsupported("its profile couldn't be read, and the finished bodies don't tell")
        chosen = []
        for code in codes:
            tool = self.extrude(v, name, (sk, f"regions({sk['name']}, {code})"), True)
            left = sum(overlap(tool, f) for f in there) / tool.volume
            is_ = sum(overlap(tool, h) for h in here) / tool.volume
            if op == "cut" and is_ > 0.02 and left < 0.02 or op != "cut" and left > 0.5 and is_ < 0.5:
                chosen.append(code)
        if not chosen:
            raise Unsupported("its profile couldn't be read, and no area of its sketch fits the finished bodies")
        profile = f"{sk['name']}.sketch" if len(chosen) == len(areas) == 1 else f"regions({sk['name']}, {', '.join(chosen)})"
        return [*self.extrude(v, name, (sk, profile)), "which areas of its sketch it uses couldn't be read: worked out from the finished part"]

    def extrude(self, v, name, profile=None, dry=False):
        """`profile`: what profile() gives, when it's known already. dry=True: only the solid it makes."""
        from build123d import Location, Solid
        try:
            sk, profile = profile or self.profile(v["profile"])
        except Unclear as e:
            return self.guessed(v, name, e.sketch)
        if (v.get("direction") or {}).get("kind") != "profile_normal":
            raise Unsupported("it isn't along its sketch's normal")
        begin = None  # how far along the normal the face is that it starts at
        if v["origin"]["kind"] == "faces":
            begin = self.starts_at(v["origin"]["value"], sk["plane"])
        elif v["origin"]["kind"] not in ("profile_plane", "offset"):
            raise Unsupported(f"it starts at {v['origin']['kind']}")
        draft, taper = v.get("draft") or {}, ""
        if draft:
            if draft.get("neutral") != "origin" or not draft.get("end") or draft.get("start"):
                raise Unsupported("it has a taper on two sides")
            taper = f", taper={self.amount(draft['end'])[0]}"
        body = v["output"].get("body") or {"kind": "solid"}
        if body["kind"] == "thin" and sk["name"] and not body.get("ends"):
            t = body["thickness"]
            if t["kind"] != "one_side" or t["value"]["side"]["kind"] not in ("inside", "outside"):
                raise Unsupported("it makes a thin wall on both sides of its outline")
            side = t["value"]["side"]["kind"]
            profile = f"wall({profile}, {self.amount(t['value']['value'])[0]}{'' if side == 'inside' else ', side=' + json.dumps(side)})"
        elif body["kind"] != "solid":
            raise Unsupported("it makes a thin wall or a surface")
        sign = -1 if bool((v["direction"].get("reversed") or {}).get("value")) != bool(sk.get("turned")) else 1
        span = v["span"]
        if span["kind"] == "symmetric" and span.get("measure") in ("per_side", "whole", "total") and span["amount"]["kind"] in ("parameter", "negated", "literal"):
            code, side = self.amount(span["amount"])
            if side < 0:
                code, side = self.amount(span["amount"], -1)
            if span["measure"] != "per_side":
                code, side = num(side / 2) if re.fullmatch(r"-?[\d.]+", code) else f"({code}) / 2", side / 2
            if v["origin"]["kind"] != "profile_plane" or draft or sk["name"] is None:
                raise Unsupported("it's symmetric about a place of its own")
            import caad
            flat, z = eval(profile, {**self.kernel._env(), "wall": caad.wall, "regions": caad.regions}).faces(), sk["plane"].z_dir
            solids = [Solid.extrude(f.moved(Location(z * -side)), z * 2 * side) for f in flat]
            tool = solids[0] if len(solids) == 1 else solids[0].fuse(*solids[1:])
            if dry:
                return tool
            self.boolean(v["output"], f"extrude({profile}, amount={code}, both=True", tool, name)
            return []
        if span["kind"] != "between":
            raise Unsupported(f"its extent is {span['kind']}")
        notes, stop = [], self.stop(span["end"], sk["plane"])
        if stop is not None:
            notes.append(f"it ends at a face or plane in Fusion; here {num(abs(stop))} mm long")
            span, sign = {**span, "end": {"kind": "amount", "value": {"kind": "literal", "value": stop - (begin or 0)}}}, 1
        if begin is not None:
            if v["origin"]["value"].get("offset"):
                begin += self.amount(v["origin"]["value"]["offset"], sign)[1]
            notes.append(f"it starts at a face in Fusion; here {num(abs(begin))} mm from its sketch")
            v = {**v, "origin": {"kind": "offset", "value": {"kind": "literal", "value": begin * sign}}}
        through = span["end"]["kind"] == "through_all" and span["start"]["kind"] == "at_origin"
        if span["end"]["kind"] != "amount" and not through:
            raise Unsupported(f"it ends at {span['end']['kind']}")
        size = sum(p.bounding_box().diagonal for p in self.shapes().values()) + sk["plane"].origin.length if through else 0
        end, b = (None, sign * size) if through else self.amount(span["end"]["value"], sign)
        start, a = "0", 0.0
        if span["start"]["kind"] == "amount":  # a second side, measured the other way: -5 starts 5 mm along
            start, a = self.amount(span["start"]["value"], -sign)
        elif span["start"]["kind"] != "at_origin":
            raise Unsupported(f"it starts at {span['start']['kind']}")
        if through and sk["name"] is None:
            raise Unsupported("it goes from a face through everything")
        import caad
        sketch = eval(profile, {**self.kernel._env(), "wall": caad.wall, "regions": caad.regions})
        flat = sketch if isinstance(sketch, list) else [sketch] if sk["name"] is None else sketch.faces()
        z = sk["plane"].z_dir
        length = b - a
        if through or abs(a) < 1e-9:
            amount = end
        else:
            amount = num(b - a) if re.fullmatch(r"-?[\d.]+", end) and re.fullmatch(r"-?[\d.]+", start) else f"{end} - ({start})"
        if v["origin"]["kind"] == "offset":  # both ends move along
            o, off = self.amount(v["origin"]["value"], sign)  # measured the way it goes
            start, a = (o, off) if abs(a) < 1e-9 else (num(a + off) if re.fullmatch(r"-?[\d.]+", o) and re.fullmatch(r"-?[\d.]+", start) else f"{o} + ({start})", a + off)
        if abs(a) > 1e-9:
            shift = [num(q) if abs(q) not in (0, 1) else "0" if q == 0 else start if q > 0 else (start[1:] if start.startswith("-") else f"-{start}" if start.replace(".", "").isalnum() else f"-({start})")
                     for q in (z.X, z.Y, z.Z)] if all(abs(abs(q) - round(abs(q))) < 1e-9 for q in z) else [num(q * a) for q in z]
            by = f".moved(Location(({', '.join(shift)})))"
            profile = f"[f{by} for f in {profile}]" if isinstance(sketch, list) else profile + by
            flat = [f.moved(Location(z * a)) for f in flat]
        solids = [Solid.extrude(f, z * length) for f in flat]
        tool = solids[0] if len(solids) == 1 else solids[0].fuse(*solids[1:])
        if dry:
            return tool
        far = f"until=Until.LAST, dir={'-' if sign < 0 else ''}{sk['name']}.sketch.faces()[0].normal_at()"
        notes += self.boolean(v["output"], f"extrude({profile}, {far if through else f'amount={amount}'}{taper}", tool, name) or []
        return notes

    def axis(self, v, sk):
        """(code, build123d axis) of what a revolve or pattern turns about; the code's direction may be the opposite one."""
        from build123d import Axis, Vector
        r = axis_of(v)
        if not r:
            raise Unsupported("its axis couldn't be read")
        o, d = Vector(*xyz(r["origin"])), Vector(*xyz(r["direction"])).normalized()
        want = Axis(o, d)
        for q in v.get("inputs") or []:  # a line of a sketch
            for p in picks((q.get("reference") or {}).get("value")) if (q.get("reference") or {}).get("kind") == "picks" else []:
                e = self.entities.get(p["target"].get("value")) if p["target"]["kind"] == "sketch_entity" else None
                line = self.sk.get(e["sketch"], {}).get("lines", {}).get(e["id"]) if e else None
                made = self.kernel._current["ns"].get(line) if line else None
                if made is not None and self.geometry(e)["kind"] == "line":
                    import caad
                    name = self.sk[e["sketch"]]["name"]
                    got = caad.axis(self.kernel._current["ns"][name], made)
                    if got.is_coaxial(want, 0.01, TOL) or got.is_coaxial(want.reverse(), 0.01, TOL):
                        return f"axis({name}, {line})", got
        for k in "XYZ":
            got = getattr(Axis, k)
            if (abs(got.direction.dot(d)) > 1 - 1e-9) and (o - got.direction * o.dot(got.direction)).length < 1e-6:
                return f"Axis.{k}", got
        return f"Axis(({', '.join(num(q) for q in o)}), ({', '.join(num(q) for q in d)}))", want

    def minus(self, code):
        """-code, without doubling a sign."""
        return "0" if code == "0" else code[1:] if re.fullmatch(r"-[\w.]+", code) else f"-{code}" if re.fullmatch(r"[\w.]+", code) else f"-({code})"

    def revolve(self, v, name):
        import caad
        if (v["output"].get("body") or {}).get("kind", "solid") != "solid":
            raise Unsupported("it makes a surface")
        sk, profile = self.profile(v["profile"])
        about, ax = self.axis(v["axis"], sk)
        same = ax.direction.dot(ax.direction.__class__(*xyz(axis_of(v["axis"])["direction"]))) > 0
        span = v["span"]
        if span["kind"] == "symmetric":
            half, h = self.amount(span["amount"])
            if span.get("measure") != "per_side":
                raise Unsupported(f"its angle is measured {span.get('measure')}")
            start, a, arc, b = self.minus(half), -h, num(2 * h) if re.fullmatch(r"-?[\d.]+", half) else f"2 * {half}" if half.isidentifier() else f"2 * ({half})", 2 * h
        elif span["kind"] == "between" and span["end"]["kind"] == "amount" and span["start"]["kind"] in ("at_origin", "amount"):
            start, a = self.amount(span["start"]["value"], -1) if span["start"]["kind"] == "amount" else ("0", 0.0)
            end, e = self.amount(span["end"]["value"])
            arc, b = end, e
            if abs(a) > 1e-9:
                b = e - a
                arc = num(b) if re.fullmatch(r"-?[\d.]+", end) and re.fullmatch(r"-?[\d.]+", start) else f"{end} - ({start})"
        else:
            raise Unsupported(f"its extent is {span['kind']}")
        if abs(b) > 360 - 1e-6 and re.fullmatch(r"-?[\d.]+", arc):  # all the way round: from anywhere
            start, a, arc, b = "0", 0.0, None, 360
        elif not same:
            start, a, arc, b = self.minus(start), -a, self.minus(arc), -b
        if b < 0:  # turned the other way: the same solid from its other end
            start, a = (arc if start == "0" else num(a + b) if re.fullmatch(r"-?[\d.]+", start + arc) else f"{start} + {arc}" if not arc.startswith("-") else f"{start} - {self.minus(arc)}"), a + b
            arc, b = self.minus(arc), -b
        sketch = eval(profile, {**self.kernel._env(), "wall": caad.wall, "regions": caad.regions})
        if abs(a) > 1e-9:
            sketch = sketch.rotate(ax, a)
            profile = f"{profile}.rotate({about}, {start})"
        from build123d import Solid
        solids = [Solid.revolve(f, b, ax) for f in sketch.faces()]
        tool = solids[0] if len(solids) == 1 else solids[0].fuse(*solids[1:])
        self.boolean(v["output"], f"revolve({profile}, axis={about}{f', revolution_arc={arc}' if arc else ''}", tool, name)

    def words(self, entity):
        """Why the text a profile is made of isn't written, or None when it isn't text."""
        e = self.entities.get(entity) if isinstance(entity, str) else None
        t = self.texts.get(e.get("native_ref")) if e else None
        return t and f"it is the text {' '.join(t['text'].split())!r} in the font {t['font_family']}, and text isn't imported yet"

    def loft(self, v, name):
        import caad
        from build123d import loft
        if (v["output"].get("body") or {}).get("kind", "solid") != "solid":
            raise Unsupported("it makes a surface")
        if v.get("guides") or v.get("cross"):
            raise Unsupported("it follows rails or a centre line")
        if ((v.get("shape") or {}).get("closed") or {}).get("value"):
            raise Unsupported("it closes on itself")
        codes, shapes = [], []
        for q in v["sections"]:
            if q["form"]["kind"] != "profile":
                raise Unsupported(f"one of its sections is a {q['form']['kind']}")
            if (q.get("condition") or {}).get("kind", "free") != "free":
                raise Unsupported(f"it leaves a section by a rule ({q['condition']['kind']})")
            form = copy.deepcopy(q["form"])
            for p in picks(form):  # Fusion goes from outline to outline: a hole in a section isn't in the result
                if p["target"]["kind"] == "sketch_region":
                    p["target"]["value"]["region"]["holes"] = []
            sk, code = self.profile(form)
            codes.append(code)
            shapes.append(eval(code, {**self.kernel._env(), "wall": caad.wall, "regions": caad.regions}))
        self.boolean(v["output"], f"loft([{', '.join(codes)}]", loft(shapes), name)

    def combine(self, v, name):
        op = v["op"]["kind"]
        if op not in OPS:
            raise Unsupported(f"the operation {op}")
        if ((v.get("native_options") or {}).get("f3d:combine_new_component") or {}).get("value", {}).get("value"):
            raise Unsupported("it makes a new component")
        target = self.targets(self.resolved(v["target"]))
        every = [self.targets({r["value"]}) for p in picks(v["tools"]) for r in p.get("resolved") or [] if r["kind"] == "body"]
        if len(target) != 1 or not every or any(len(t) != 1 or t == target for t in every):
            raise Unsupported("its bodies couldn't be told apart")
        tools = list(dict.fromkeys(t[0] for t in every))
        for t in tools:
            self.put(target[0], f"# Fusion: {name}\nadd({t}.part{', mode=' + OPS[op] if OPS[op] else ''})")
            if v.get("tools_after") == "consumed":
                self.used.add(t)
                self.parts.pop(t)
        self.parts[target[0]] |= self.born.get(self.now) or set()  # what a cut splits off is still this part

    def faces_now(self):
        """The model's faces as they are now, and (number, centre, normal) of the flat ones."""
        from build123d import GeomType
        cur = self.kernel._current
        if self.flats[0] is not cur:
            every = self.kernel._objs("face")
            self.flats = cur, every, [(i, f.center(), f.normal_at()) for i, (f, _, _) in enumerate(every) if f.geom_type == GeomType.PLANE]
        return self.flats[1:]

    def flat_face(self, p, what="faces", at=None):
        """The number of the flat face a pick is, on the model as it is now. `at`: the moment its reference is of."""
        from build123d import Vector, Vertex
        s = (p.get("witness") or {}).get("surface")
        if not s or s["kind"] != "plane":
            raise Unsupported(f"one of its {what} isn't flat")
        o, n = Vector(*xyz(s["origin"])), Vector(*xyz(s["normal"]))
        every, flats = self.faces_now()
        level = [i for i, c, m in flats if abs(m.dot(n)) > 1 - 1e-6 and abs((c - o).dot(n)) < TOL]
        near = level
        if len(level) > 1:
            was = next((w for r in p.get("resolved") or [] if r["kind"] == "face" and (w := self.past.face(r["value"], self.now, at))), None)
            if was and was[1]:  # its outline, as Fusion had it
                corners = [Vertex(*c) for c in was[1]]
                near = [i for i in level if all(every[i][0].distance_to(c) < TOL for c in corners)]
                same = [i for i in near if len(own := every[i][0].vertices()) == len(corners) and all(min(math.dist(tuple(q), c) for c in was[1]) < TOL for q in own)]
                near = same or near
                mine = [i for i in near if was[0] in self.parts.get(every[i][1], ())]
                near = mine or near
            if not was or len(near) != 1:  # the surface's own origin may be off the face
                near = [i for i in near or level if every[i][0].distance_to(Vertex(*o)) < TOL] or near or level
        if len(near) != 1:
            raise Unsupported(f"{len(near) or 'none'} of the faces here match one of its {what}")
        return near[0]

    def shell(self, v, name):
        thickness = v["thickness"]
        if thickness["kind"] != "one_side":
            raise Unsupported("its wall goes both ways")
        if v.get("faces"):
            raise Unsupported("some walls have a thickness of their own")
        removed = (v.get("removed") or {}).get("picks") or {}
        chosen = (removed.get("value") or {}).get("resolved") if removed.get("kind") == "rule" else None
        found, every = {}, self.faces_now()[0]
        for p in chosen or (picks(v["removed"]) if removed else []):
            i = self.flat_face(p, "open faces")
            found.setdefault(every[i][1], []).append(i)
        if not found:
            found = {p: [] for p in self.targets(self.resolved(v.get("bodies") or {}))}
        if not found:
            raise Unsupported("its body couldn't be told apart")
        t = self.amount(thickness["value"]["value"])[0]
        out = ", outside=True" if thickness["value"]["side"]["kind"] == "outside" else ""
        lines = [(part, (self.kernel.select("face", sorted(set(ix)))["selectors"][0]["expr"] + ", ") if ix else "") for part, ix in found.items()]
        for part, faces in lines:
            self.put(part, f"# Fusion: {name}\nshell({faces}thickness={t}{out})")

    @staticmethod
    def hole_points(v):
        """The sketch points a hole step is at, [] when it is placed another way."""
        at = v["positions"]
        if at["kind"] != "points":
            return []
        return [p["target"]["value"] for p in picks(at["value"]["points"]) if p["target"]["kind"] == "sketch_entity"]

    def hole(self, v, name):
        from build123d import Plane, Solid, Vector
        notes, shape = [], v["shape"]
        if shape["kind"] != "bore":
            raise Unsupported(f"its shape is {shape['kind']}")

        def half(amount):
            code, value = self.amount(amount)
            return num(value / 2) if re.fullmatch(r"-?[\d.]+", code) else f"{code} / 2" if code.isidentifier() else f"({code}) / 2", value / 2
        radius, r = half(shape["diameter"])
        through = v["extent"]["kind"] == "through_all"
        if not through and v["extent"]["kind"] != "amount":
            raise Unsupported(f"it ends at {v['extent']['kind']}")
        depth, d = (None, None) if through else self.amount(v["extent"]["value"])
        head, bottom = shape["head"], shape["bottom"]
        args, call = [f"radius={radius}"], "Hole"
        if head["kind"] in ("counterbore", "spotface"):
            call = "CounterBoreHole"
            args += [f"counter_bore_radius={half(head['value']['diameter'])[0]}", f"counter_bore_depth={self.amount(head['value']['depth'])[0]}"]
        elif head["kind"] == "countersink":
            call = "CounterSinkHole"
            args += [f"counter_sink_radius={half(head['value']['diameter'])[0]}", f"counter_sink_angle={self.amount(head['value']['angle'])[0]}"]
        elif head["kind"] != "plain":
            raise Unsupported(f"its head is {head['kind']}")
        if bottom["kind"] == "drill_point" and not through:
            angle, a = self.amount(bottom["value"]["angle"])
            if bottom["value"].get("depth_to") == "tip":
                d -= r / math.tan(math.radians(a / 2))
                depth = num(d)
            if call == "Hole":
                call = "drilled_hole"
                args += [f"tip_angle={angle}"] if abs(a - 118) > 1e-6 else []
            else:
                notes.append("its bottom is flat here, pointed in Fusion")
        elif bottom["kind"] not in ("flat", "drill_point"):
            raise Unsupported(f"its bottom is {bottom['kind']}")
        if v.get("thread"):
            notes.append("its thread isn't made")
        args += [f"depth={depth}"] if depth else []

        down = Vector(*xyz(v["direction"]["resolved"]))
        ids = self.hole_points(v)
        sk = self.sk.get(self.entities[ids[0]]["sketch"]) if ids else None
        if ids:
            if any(self.entities[i]["sketch"] not in self.sk for i in ids):
                raise Unsupported("its sketch wasn't imported")
            places = [self.sk[self.entities[i]["sketch"]]["plane"].from_local_coords((*uv(self.geometry(self.entities[i])["value"]), 0)) for i in ids]
        elif v["positions"]["kind"] == "placed":
            places = [Vector(*xyz(p["resolved"])) for p in v["positions"]["value"]]
        else:
            raise Unsupported("its positions couldn't be read")
        for p in picks(v["start"]) if v.get("start") else []:  # from this face, also when the points are drawn elsewhere
            s = (p.get("witness") or {}).get("surface")
            if s and s["kind"] == "plane":
                places = [q + down * (Vector(*xyz(s["origin"])) - q).dot(down) for q in places]
                if sk and abs((places[0] - sk["plane"].origin).dot(down)) > 1e-6:
                    sk = None
        size = d or sum(p.bounding_box().diagonal for p in self.shapes().values()) + places[0].length
        tools = [Solid.make_cylinder(r, size, Plane(q, z_dir=down)) for q in places]
        targets = v.get("targets") or {}
        shapes = self.shapes()
        hit = self.targets(self.resolved(targets)) if targets.get("kind") == "selected" else list(self.parts)
        hit = [p for p in hit if p in shapes and any(overlap(shapes[p], t) > 1e-6 for t in tools)]
        if not hit:
            raise Unsupported("it doesn't touch any of its bodies")
        used = sk
        if used and (abs(abs(sk["plane"].z_dir.dot(down)) - 1) > 1e-6 or not set(ids) <= set(sk["points"])):  # of one sketch, square to it
            used = None
        only = "".join(f", {used['points'][i]}" for i in ids) if used and set(ids) != set(used["points"]) else ""
        if not used:  # a sketch of its own for its positions
            used = self.hole_sketch(places, down, hit[0], name)
            notes.append("its positions are numbers in a sketch of their own")
        at = f"*points({used['name']}{only}{', reverse=True' if used['plane'].z_dir.dot(down) > 0 else ''})"
        for part in hit:
            self.put(part, f"# Fusion: {name}\nwith Locations({at}):\n    {call}({', '.join(args)})")
        return notes

    def hole_sketch(self, places, down, part, name):
        """A sketch with a point at each of `places`, square to the drilling direction."""
        from build123d import Plane
        base = next((p for p in (Plane.XY, Plane.XZ, Plane.YZ) if abs(abs(p.z_dir.dot(down)) - 1) < 1e-9), None) or Plane((0, 0, 0), z_dir=-down)
        origin = base.z_dir * places[0].dot(base.z_dir)
        axes = {k: dict(zip("xyz", q)) for k, q in (("origin", origin), ("x_axis", base.x_dir), ("z_axis", base.z_dir))}
        code, plane = self.plane({"plane": {"resolved": axes}})
        sk = self.new("sk")
        body = [f"        {self.new('point')} = c.point{pair(tuple(plane.to_local_coords(q))[:2])}" for q in places]
        self.put(part, "\n".join([f"# Fusion: {name}, where its holes go", f"with BuildSketch({code}, mode=Mode.PRIVATE) as {sk}:", "    with Constrained() as c:", *body]))
        return {"name": sk, "plane": plane}

    def edge_picks(self, sets):
        """[(part, [edge index], size)] of a fillet's or chamfer's edge sets, found on the model as it is now."""
        from build123d import Vertex
        every, every_face = self.kernel._objs("edge"), self.kernel._objs("face")
        out = []
        for s in sets:
            found = {}
            for p in picks(s["edges"]):
                w = p.get("witness")
                if not w:
                    raise Unsupported("one of its edges couldn't be read")
                if "point" not in w:  # a face: all the edges around it
                    i = self.flat_face(p)
                    around = every_face[i][0].edges()
                    found.setdefault(every_face[i][1], []).extend(k for k, (e, part, _) in enumerate(every) if part == every_face[i][1] and any(e.is_same(x) for x in around))
                    continue
                q = Vertex(*xyz(w["point"]))
                near = [(e.distance_to(q), i, part) for i, (e, part, _) in enumerate(every)]
                best = [n for n in near if n[0] < TOL]
                ends = [Vertex(*xyz(x)) for x in w.get("endpoints") or []]
                best = [n for n in best if all(every[n[1]][0].distance_to(x) < TOL for x in ends)]
                if len(best) != 1:
                    raise Unsupported(f"{'none' if not best else len(best)} of the edges here match one of its edges")
                found.setdefault(best[0][2], []).append(best[0][1])
            out += [(part, sorted(set(ix)), s) for part, ix in found.items()]
        return out

    def edges_code(self, part, ix):
        """The selector of these edges: by the sketch curves that made them when there are any, all at once or one by one."""
        every, shape = self.kernel._objs("edge"), self.shapes()[part]
        env, objs = self.kernel._env(), shape.edges()

        def made(ix):
            want = [every[i][0] for i in ix]
            for expr in self.kernel._sketch_edges(want, objs, part):
                got = eval(expr, env)
                if self.kernel._same_set(got if isinstance(got, list) else [got], want):
                    return expr
            return None
        whole = made(ix)
        if whole:
            return whole
        each = [made([i]) for i in ix] if len(ix) > 1 else [None]
        return f"[{', '.join(each)}]" if all(each) else self.kernel.select("edge", ix)["selectors"][0]["expr"]

    def rounded(self, v, name, kind):
        key = {"fillet": "radius", "chamfer": "length"}[kind]
        written = []
        for part, ix, s in self.edge_picks(v["sets"]):
            section = s.get("section") or {}
            size = s.get("size") or section.get("size") or {"kind": "variable"}
            if (section.get("profile") or {}).get("kind", "circular") != "circular":
                raise Unsupported(f"its rounding is {section['profile']['kind']}, not circular")
            if kind == "chamfer" and size["kind"] in ("distances", "distance_angle"):
                written.append((part, self.uneven(part, ix, size, name)))
                continue
            if size["kind"] not in ("distance", "radius", "constant", "equal_distance"):
                raise Unsupported(f"its size is {size['kind']}")
            written.append((part, f"# Fusion: {name}\n{kind}({self.edges_code(part, ix)}, {key}={self.amount(size['value'])[0]})"))
        for part, code in written:
            self.put(part, code)

    def uneven(self, part, ix, size, name):
        """A chamfer with two sizes, or a size and an angle. The file doesn't say which side the first is measured on: the
        one that leaves the corners the finished body has."""
        from build123d import chamfer
        v = size["value"]
        keys = ("first", "second") if size["kind"] == "distances" else ("distance", "angle")
        (a, a_), (b, b_) = (self.amount(v[k]) for k in keys)
        word = "length2" if keys[1] == "second" else "angle"
        head = f"# Fusion: {name}\nchamfer({self.edges_code(part, ix)}, length={a}"
        shape = self.shapes()[part]
        if word == "length2" and abs(a_ - b_) < 1e-9:
            return f"{head})"
        every = self.kernel._objs("edge")
        edges = [every[i][0] for i in ix]
        before = [tuple(p) for p in shape.vertices()]
        ends = [tuple(p) for k in self.parts[part] if k in self.finals for p in self.finals[k].vertices()]
        near = lambda p, there: any(math.dist(p, q) < 1e-3 for q in there)  # noqa: E731
        fits = []
        for i, (f, *_) in enumerate(self.kernel._objs("face")):  # numbered over all parts
            if all(any(e.is_same(g) for g in f.edges()) for e in edges):
                other = b_
                if word == "angle":  # CAAD's angle is for faces square to each other: work out the size on the other one
                    g = next((g for g in shape.faces() if not g.is_same(f) and any(edges[0].is_same(e) for e in g.edges())), None)
                    if g is None:
                        continue
                    here = edges[0].position_at(0.5)
                    between = 180 - f.normal_at(here).get_angle(g.normal_at(here))
                    if abs(between - 90) > 1e-6:
                        if between + b_ > 179:
                            continue
                        other = a_ * math.sin(math.radians(b_)) / math.sin(math.radians(180 - b_ - between))
                if word == "angle" and other == b_ and abs(b_ - 45) < 1e-9 or other != b_ and abs(other - a_) < 1e-9:
                    return f"{head})"  # the same on both sides
                try:
                    got = chamfer(edges, a_, reference=f, **{word if other == b_ else "length2": other})
                except Exception:
                    continue
                made = [p for p in map(tuple, got.vertices()) if not near(p, before)]
                fits.append((sum(near(p, ends) for p in made) / max(1, len(made)), i, None if other == b_ else other))
        fits.sort(reverse=True, key=lambda q: q[0])
        if not fits or fits[0][0] == 0 or len(fits) > 1 and fits[0][0] - fits[1][0] < 1e-9:
            raise Unsupported("the side its first size is on couldn't be told")
        side = self.kernel.select("face", [fits[0][1]])["selectors"][0]["expr"]
        if fits[0][2] is not None:
            self.notes.append(f"its angle of {b}° is written as a second size, for the angle its faces are at now")
            word, b = "length2", num(fits[0][2])
        return f"{head}, {word}={b}, reference={side})"

    def primitive(self, v, name):
        """A ball, box, cylinder or ring made without a sketch."""
        import build123d as b3
        kind, s = v["shape"]["kind"], v["shape"]["value"]

        def radius(q):
            if q["kind"] != "diameter":
                return self.amount(q["value"] if q["kind"] == "radius" else q)
            code, d = self.amount(q["value"])
            return num(d / 2) if re.fullmatch(r"-?[\d.]+", code) else f"{code} / 2" if re.fullmatch(r"\w+", code) else f"({code}) / 2", d / 2
        r = (v.get("placement") or {}).get("resolved")
        if not r:
            raise Unsupported("its place couldn't be read")
        at = b3.Plane(xyz(r["origin"]), xyz(r["x_axis"]), xyz(r["z_axis"])).location
        if kind == "sphere":
            sizes, call, at = [radius(s["radius"])], "Sphere({}", b3.Location(at.position)
        elif kind == "cylinder":
            sizes, call = [radius(s["radius"]), self.amount(s["height"])], "Cylinder({}, {}, align=(Align.CENTER, Align.CENTER, Align.MIN)"
        elif kind == "box":  # from a corner
            sizes, call = [self.amount(q) for q in s["size"]], "Box({}, {}, {}, align=Align.MIN"
        elif kind == "torus" and len(s["radii"]) == 2:
            sizes, call = [radius(q) for q in s["radii"]], "Torus({}, {}"
        else:
            raise Unsupported(f"this kind of primitive ({kind})")
        # A negative height went the other way when it was made: its place is given for that
        sizes = [(c if d >= 0 else c[1:] if re.fullmatch(r"-[\w.]+", c) else f"-({c})", abs(d)) for c, d in sizes]
        call += ", mode=Mode.PRIVATE)"  # else the part gets it at the origin too
        code = call.format(*(c for c, _ in sizes))
        if any(abs(q) > 1e-9 for q in (*at.position, *at.orientation)):
            code = f"{at_code(at)} * {code}"
        tool = eval(call.format(*(repr(d) for _, d in sizes)), vars(b3)).moved(at)
        self.boolean(v["output"], f"add({code}", tool, name)

    def seeds(self, v):
        """[(part, the name or names its result has, how it was combined)] of the steps a pattern repeats. A step gets a
        name for it: `cut1 = extrude(...)`."""
        out = {}
        for p in picks(v["seeds"]["features"]):
            f = p["target"].get("value") if p["target"]["kind"] == "feature_result" else None
            title = self.features[f]["name"] if f in self.features else "a step"
            if not self.made.get(f):
                raise Unsupported(f"{title}, which it repeats, wasn't imported")
            for part, block, chunk in self.made[f]:
                chunks = self.blocks[block][1]
                m = re.search(r"^( *)(?:(\w+) = )?(extrude|revolve|Hole|CounterBoreHole|CounterSinkHole|drilled_hole)\(", chunks[chunk], re.M)
                if not m:
                    if "BuildSketch(" in chunks[chunk]:  # where a hole goes, a sketch of its own
                        continue
                    raise Unsupported(f"it repeats {title}, which can't be repeated by itself")
                mode = "Mode.SUBTRACT" if m[3] not in ("extrude", "revolve") else (re.search(r"mode=(Mode\.\w+)", chunks[chunk]) or [None, None])[1]
                named = m[2]
                if not named:
                    named = self.new("cut" if mode == "Mode.SUBTRACT" else "boss")
                    chunks[chunk] = chunks[chunk][:m.start(3)] + f"{named} = " + chunks[chunk][m.start(3):]
                out.setdefault((part, mode), []).append(named)
        return [(part, names[0] if len(names) == 1 else f"[{', '.join(names)}]", mode) for (part, mode), names in out.items()]

    def run_of(self, run, turn=False):
        """(count, its code, spacing or whole angle, its code, on both sides) of a pattern in one direction."""
        sides, s = run["sides"], run["spacing"]
        if run.get("increments") or s["kind"] not in ("pitch", "span"):
            raise Unsupported("its spacing is uneven")
        if sides["kind"] not in ("one", "symmetric"):
            raise Unsupported(f"its copies go {sides['kind']}")
        both = sides["kind"] == "symmetric"
        count, n = self.amount(s["value"]["count"])
        size, d = self.amount(s["value"][s["kind"]])
        n = round(n)
        plain = re.fullmatch(r"-?[\d.]+", count) and re.fullmatch(r"-?[\d.]+", size)
        wrap = lambda c: c if re.fullmatch(r"[\w.]+", c) else f"({c})"  # noqa: E731
        if turn == (s["kind"] == "span") or n < 2:
            pass
        elif turn:  # an angle from each to the next: the whole angle
            size, d = (num(d * (n - 1)) if plain else f"{wrap(size)} * ({count} - 1)"), d * (n - 1)
        elif both:  # as far as this on each side: the longer one, for an even count
            size, d = (num(d / (n // 2)) if plain else f"{wrap(size)} / ({count} // 2)"), d / (n // 2)
        else:
            size, d = (num(d / (n - 1)) if plain else f"{wrap(size)} / ({count} - 1)"), d / (n - 1)
        return n, count, d, size, both

    def way(self, v):
        """(code, vector) of a pattern's direction."""
        from build123d import Axis, Vector
        r = v.get("resolved")
        if not r:
            raise Unsupported("its direction couldn't be read")
        d = Vector(*xyz(r)).normalized()
        for k in "XYZ":
            got = getattr(Axis, k).direction
            if abs(got.dot(d)) > 1 - 1e-9:
                return ("" if got.dot(d) > 0 else "-") + f"Axis.{k}", d
        return f"Vector({', '.join(num(q) for q in d)})", d

    def pattern(self, v, name):
        kind, what = v["layout"]["kind"], v["seeds"]["kind"]
        if kind == "mirror":
            return self.mirrored(v, name)
        if kind not in ("linear", "circular") or what not in ("features", "bodies"):
            raise Unsupported(f"a {kind} pattern of {what}")
        inst = v.get("instances") or {}
        skip = []
        for i in inst.get("value") or []:
            if i["change"]["kind"] != "skipped":
                raise Unsupported("some of its copies are placed by hand")
            skip.append(tuple(i["index"]))
        layout = v["layout"]["value"]
        if kind == "circular":
            about, ax = self.axis(layout["axis"], None)
            n, count, d, size, both = self.run_of(layout["angular"], turn=True)
            if ax.direction.dot(ax.direction.__class__(*xyz(axis_of(layout["axis"])["direction"]))) < 0:
                d, size = -d, self.minus(size) if abs(abs(d) - 360) > 1e-6 else size
            args = f"{about}, count={count}" + (f", angle={size}" if abs(abs(d) - 360) > 1e-6 or not re.fullmatch(r"-?[\d.]+", size) else "") + (", both=True" if both else "")
            skipped = [i[0] for i in skip]
        else:
            if (layout.get("seed_only") or {}).get("value"):
                raise Unsupported("its second direction repeats only the original")
            runs = []
            for k in ("first", "second"):
                r = layout.get(k)
                if r and self.count_of(r["run"]) > 1:
                    got = self.run_of(r["run"])
                    if abs(got[2]) > 1e-9:  # spaced 0 apart: copies in the same place
                        runs.append((k, *self.way(r["direction"]), *got))
            if not runs:
                raise Unsupported("all its copies are in the same place")
            _, code, d1, n, count, d, size, both = runs[0]
            args = f"{code}, count={count}, spacing={size}" + (", both=True" if both else "")
            if len(runs) > 1:
                _, code2, d2, n2, count2, e, size2, both2 = runs[1]
                args += f", direction2={code2}, count2={count2}, spacing2={size2}" + (", both2=True" if both2 else "")
            here = [0] if runs[0][0] == "first" else [1]
            if any(any(q for k, q in enumerate(i) if k not in here) for i in skip) and len(runs) == 1:
                skip = [i for i in skip if not any(q for k, q in enumerate(i) if k not in here)]
            skipped = [i[here[0]] for i in skip] if len(runs) == 1 else skip
        args += f", skip=[{', '.join(str(i) for i in skipped)}]" if skipped else ""
        call = f"{kind}_pattern"
        if what == "features":
            for part, named, mode in self.seeds(v):
                self.put(part, f"# Fusion: {name}\n{call}({named}, {args}{f', mode={mode}' if mode else ''})")
            return None
        from caad import circular_pattern, linear_pattern
        hit = self.targets(self.resolved(v["seeds"]["bodies"]))
        if not hit:
            raise Unsupported("its body couldn't be told apart")
        import build123d
        from build123d import Location
        env = {**vars(build123d), **self.kernel._env(), "linear_pattern": linear_pattern, "circular_pattern": circular_pattern}
        shapes, new = self.shapes(), set(self.born.get(self.now) or ())
        for old in hit:
            copies = eval(f"{call}(one, {args})", {**env, "one": shapes[old]})
            left = sorted(new, key=lambda k: int(re.search(r"\d+$", k)[0]) if re.search(r"\d+$", k) else 0)
            for i, c in enumerate(copies):
                mine = {k for k in left if k in self.finals and overlap(c, self.finals[k]) > 0.5 * min(c.volume, self.finals[k].volume)} or set(left[:1])
                left = [k for k in left if k not in mine]
                part = self.add_part(mine or set(self.keys(c)))
                self.put(part, f"# Fusion: {name}\nadd({call}({old}.part, {args}, mode=Mode.PRIVATE)[{i}])")
            same = {k for k in left if k in self.finals and overlap(shapes[old], self.finals[k]) > 0.999 * self.finals[k].volume}
            if same:  # a second direction that repeats 0 apart
                self.parts[old] |= same
                new -= same
                self.notes.append(f"{name} has {len(same)} more bodies in the same place as {old} in Fusion: left out here")
        return ["each copy is a part of its own: a change of its count doesn't add or remove parts"]

    def count_of(self, run):
        c = (run["spacing"].get("value") or {}).get("count")
        return round(self.amount(c)[1]) if c else 1

    def mirrored(self, v, name):
        from build123d import Plane
        layout = v["layout"]
        if v["seeds"]["kind"] not in ("bodies", "features"):
            raise Unsupported(f"a mirror of {v['seeds']['kind']}")
        r = layout["value"]["plane"].get("resolved")
        if not r:
            raise Unsupported("its mirror plane couldn't be read")
        o, n = Plane(xyz(r["origin"])).origin, Plane(origin=(0, 0, 0), z_dir=xyz(r["normal"])).z_dir
        code = None
        for base in ("XY", "XZ", "YZ"):
            p = getattr(Plane, base)
            if abs(abs(p.z_dir.dot(n)) - 1) < 1e-9:
                d = p.z_dir.dot(o)
                code = f"Plane.{base}" + (f".offset({num(d)})" if abs(d) > 1e-9 else "")
        code = code or f"Plane(origin=({', '.join(num(q) for q in o)}), z_dir=({', '.join(num(q) for q in n)}))"
        if v["seeds"]["kind"] == "features":
            for part, named, mode in self.seeds(v):
                self.put(part, f"# Fusion: {name}\nmirror({named}, about={code}{f', mode={mode}' if mode else ''})")
            return
        hit = self.targets(self.resolved(v["seeds"]["bodies"]))
        if not hit or v["seeds"].get("join") and len(hit) != 1:
            raise Unsupported("its body couldn't be told apart")
        if not v["seeds"].get("join"):  # a part of its own for each
            shapes, left = self.shapes(), set(self.born.get(self.now) or ())
            for old in hit:
                image = shapes[old].mirror(Plane(origin=o, z_dir=n))
                mine = {k for k in left if len(hit) == 1 or k in self.finals and overlap(image, self.finals[k]) > 0.5 * min(image.volume, self.finals[k].volume)}
                left -= mine
                self.put(self.add_part(mine or set(self.keys(image))), f"# Fusion: {name}\nmirror({old}.part, about={code})")
            return
        self.put(hit[0], f"# Fusion: {name}\nmirror(about={code})")
        self.run()
        self.parts[hit[0]] |= set(self.keys(self.shapes()[hit[0]]))

    def split(self, v, name):
        from build123d import Keep, Plane
        if v["mode"]["kind"] != "by_tools" or v["mode"]["tools"]["kind"] not in ("geometry", "plane") or (v["mode"].get("kept") or {}).get("kind") != "all":
            raise Unsupported("this kind of split")
        hit = self.targets(self.resolved(v["mode"]["targets"]))
        if len(hit) != 1:
            raise Unsupported("its body couldn't be told apart")
        old, whole = hit[0], self.shapes()[hit[0]]
        planes = []
        tools = v["mode"]["tools"]
        if tools["kind"] == "plane":
            refs = [i["reference"] for i in tools.get("inputs") or []]
            if len(refs) != 1 or refs[0]["kind"] != "picks" or tools.get("after"):
                raise Unsupported("its plane couldn't be read")
            tools = refs[0]["value"]
        else:
            tools = tools["tools"]
        for p in picks(tools):
            base = {"xy_plane": "XY", "xz_plane": "XZ", "yz_plane": "YZ"}.get((p["target"].get("value") or {}).get("entity")) if p["target"]["kind"] == "principal" else None
            flat = (p.get("witness") or {}).get("surface") or {}
            if base:
                planes.append((f"Plane.{base}", getattr(Plane, base)))
                continue
            if p["target"]["kind"] == "native" and flat.get("kind") == "plane" and flat.get("u_axis"):
                planes.append(self.plane({"plane": {"resolved": {"origin": flat["origin"], "x_axis": flat["u_axis"], "z_axis": flat["normal"]}}}))
                continue
            e = self.entities.get(p["target"].get("value")) if p["target"]["kind"] == "sketch_entity" else None
            if e is None or self.geometry(e)["kind"] != "line" or e["sketch"] not in self.sk:
                raise Unsupported("its tool isn't a sketch line or a flat face")
            sk, g = self.sk[e["sketch"]], self.geometry(e)["value"]
            a, b = (sk["plane"].from_local_coords((*uv(g[k]), 0)) for k in ("start", "end"))
            line = sk["lines"][e["id"]]
            ln = self.kernel._current["ns"].get(line)
            if ln is not None and math.dist((ln.start.x, ln.start.y), uv(g["start"])) > TOL:
                a, b = b, a
            planes.append((f"plane_through({sk['name']}, {line})", Plane(a, x_dir=b - a, z_dir=(b - a).cross(sk["plane"].z_dir))))
        pieces = [(s, ()) for s in whole.solids()]
        for i, (_, plane) in enumerate(planes):
            pieces = [(q, sides + (side,)) for s, sides in pieces for side in ("TOP", "BOTTOM") for q in solids_of(s.split(plane, getattr(Keep, side)))]
        groups = {}  # final body with the most of it -> pieces: what Fusion made of the split
        lineage = {}
        order = list(self.finals)
        for s, sides in pieces:
            held = self.keys(s)
            if not held:
                raise Unsupported("a piece isn't in any finished body")
            k = min(held, key=order.index)
            groups.setdefault(k, []).append((s, sides))
            lineage.setdefault(k, set()).update(held)
        if len(groups) < 2:
            raise Unsupported("the pieces couldn't be told apart")
        main = min(groups, key=order.index)
        tag = f"# Fusion: {name}"
        sides = {k: {x[1] for x in g} for k, g in groups.items()}
        cut = lambda which: "\n".join(f"split(bisect_by={code}, keep=Keep.{side})" for (code, _), side in zip(planes, which))  # noqa: E731
        others = [k for k in groups if k != main]
        new = {k: self.add_part(lineage[k]) for k in others}
        self.parts[old] = lineage[main]
        if len(sides[main]) == 1 and len(others) == 1:  # the old part is one side of every plane; the new one is the rest
            self.put(new[others[0]], f"{tag}: a new body\nadd({old}.part)")
            for line in cut(next(iter(sides[main]))).split("\n"):
                self.put(old, f"{tag}\n{line}")
            self.put(new[others[0]], f"{tag}\nadd({old}.part, mode=Mode.SUBTRACT)")
        elif all(len(x) == 1 for x in sides.values()) and len({next(iter(sides[k])) for k in others}) == 1 and sides[main] != sides[others[0]]:
            first = new[others[0]]  # the pieces on the other side, then each apart
            self.put(first, f"{tag}: a new body\nadd({old}.part)")
            for line in cut(next(iter(sides[others[0]]))).split("\n"):
                self.put(first, f"{tag}\n{line}")
            for k in others[1:]:
                self.run()
                far = self.apart(first, groups[k])
                self.put(new[k], f"{tag}: a new body\nadd({far})")
                self.put(first, f"{tag}\nadd({new[k]}.part, mode=Mode.SUBTRACT)")
            for line in cut(next(iter(sides[main]))).split("\n"):
                self.put(old, f"{tag}\n{line}")
        else:
            raise Unsupported("it splits the body in a way CAAD can't write yet")

    def apart(self, part, group):
        """Code for one of a part's separate solids."""
        if len(group) != 1:
            raise Unsupported("a new body has several pieces")
        solids = self.shapes()[part].solids()
        c = group[0][0].center()
        for axis, at in (("X", c.X), ("Y", c.Y), ("Z", c.Z)):
            mids = [getattr(s.center(), axis) for s in solids]
            if all(at <= m + 1e-6 for m in mids) and sum(abs(m - at) < 1e-6 for m in mids) == 1:
                return f"{part}.solids().sort_by(Axis.{axis})[0]"
            if all(at >= m - 1e-6 for m in mids) and sum(abs(m - at) < 1e-6 for m in mids) == 1:
                return f"{part}.solids().sort_by(Axis.{axis})[-1]"
        raise Unsupported("the new bodies can't be told apart")

    def insert(self, v, name):
        occ = self.occurrences[v["occurrence"]]
        child = self.components.get(occ["prototype"])
        if child is None and (self.products.get(occ["prototype"]) or {}).get("storage", {}).get("kind") == "embedded":
            return  # a component made here: its bodies come with their own steps, and place_parts() puts them there
        if not child or not child.parts:
            raise Unsupported("the design it links to isn't in the file" if child is None else "the inserted component wasn't imported")
        self.imported = getattr(self, "imported", set())
        at = next((m for path, m in self.paths.get(occ["prototype"], []) if path and path[-1] == v["occurrence"]), occ["transform"])
        for part in [p for p in child.parts if p not in child.used]:
            local = py_name(f"{part}_1", self.taken)
            self.imported.add((child.name, part))
            self.taken.add(part)
            self.put(local, f"# Fusion: {name}\ninsert({part}.part)")
            to = product_of(at, child.where.get(part, UNIT))
            self.put(None, f"place({local}, {location(to)})")
            self.parts[local] = set()
            self.where[local] = to
            self.placed.setdefault(v["occurrence"], []).append((local, to))

    def moves(self, body):
        """Where the timeline's later steps move a body, all together."""
        whole = UNIT
        for i in self.order[self.order.index(self.now) + 1:] if self.now in self.order else []:
            f = self.features[i]
            o = f["definition"]["operation"]
            if o["kind"] == "transform_bodies" and not self.off(f["id"]) and body in self.quietly(o["value"].get("bodies")):
                whole = product_of(o["value"]["transformation"]["resolved"], whole)
        return whole

    def quietly(self, ref):
        try:
            return self.resolved(ref)
        except Unsupported:
            return set()

    def stored(self, v, name):
        """Bodies the file has without a timeline (a base feature: a part from elsewhere): STEP files. One part, but
        a part of its own for each body that a later step uses by itself."""
        mine = [b for b in v.get("bodies") or [] if b in self.finals]
        if not mine:
            raise Unsupported("its bodies aren't in the finished design")
        own = [b for b in mine if b in self.used_alone] if len(mine) > 1 else []
        for group in [[b] for b in own] + [[b for b in mine if b not in own]]:
            if group:
                self.stored_part(group, name)

    def stored_part(self, mine, name):
        from build123d import Compound, export_step
        # The file has a body where it ends up; the timeline moves it there
        solids = [copy.copy(self.finals[b]) if is_unit(m := self.moves(b)) else self.finals[b].moved(matrix(m).inverse()) for b in mine]
        product = self.products.get(self.component.get(mine[0])) or {}
        part = py_name((self.body_names.get(mine[0]) if len(mine) == 1 else None) or product.get("source_name") or product.get("label") or product.get("part_number")
                       or (self.name if len(mine) == len(self.finals) else None) or name, self.taken, "body")
        with tempfile.TemporaryDirectory() as work:
            path = os.path.join(work, "part.step")
            export_step(solids[0] if len(mine) == 1 else Compound(children=solids), path)
            with open(path, "rb") as f:
                data = f.read()
        if len(data) > BIGGEST:
            raise Unsupported(f"it is a STEP file of {len(data) / 1e6:.0f} MB, more than the {BIGGEST / 1e6:.0f} MB a project takes")
        file = f"imports/{self.name}_{part}.step" if part != self.name else f"imports/{part}.step"
        self.imports[file] = data
        self.kernel.set_project(self.base | self.imports)
        self.parts[part] = set(mine)
        self.from_file |= set(mine)
        self.put(part, f"# Fusion: {name}\ninsert(import_step({json.dumps(file)}){', mode=Mode.REPLACE' if len(mine) > 1 else ''})")  # REPLACE: its bodies aren't merged

    def apart_or_whole(self, ref):
        """The parts that are exactly the bodies chosen."""
        bodies = self.resolved(ref)
        hit = self.targets(bodies)
        if not hit:
            raise Unsupported("its bodies aren't here")
        if any(len(self.parts[p] & set(self.finals)) > 1 and not self.parts[p] & set(self.finals) <= bodies for p in hit):
            raise Unsupported("it takes some of the bodies that are one part here")
        return hit

    def move(self, v, name):
        if (v.get("mode") or {}).get("kind", "move") != "move" or not v["transformation"].get("resolved"):
            raise Unsupported("this kind of move")
        m = v["transformation"]["resolved"]
        hit = self.apart_or_whole(v["bodies"])
        if is_unit(m):
            return
        for p in hit:
            self.put(p, f"# Fusion: {name}\nadd({p}.part.moved({location(m)}), mode=Mode.REPLACE)")

    def copied(self, v, name):
        """Bodies copied and pasted: a part of its own for each."""
        hit = self.apart_or_whole(v["source"])
        shapes, left = self.shapes(), set(self.born.get(self.now) or ())
        for old in hit:
            mine = left if len(hit) == 1 else {k for k in left if k in self.finals and abs(self.finals[k].volume - shapes[old].volume) < 1e-6 * shapes[old].volume}
            mine = mine if len(hit) == 1 else set(sorted(mine)[:1])
            left = left - mine
            way = self.shift(next(iter({self.component.get(b) for b in self.parts[old]} - {None}), self.scope), bodies=mine)
            self.put(self.add_part(mine), f"# Fusion: {name}\nadd({old}.part{f'.moved({at_code(way)})' if way else ''})")

    def removed(self, v, name):
        if v.get("retain", "delete_selected") != "delete_selected":
            raise Unsupported("it keeps the bodies chosen and removes the others")
        self.gone |= self.resolved(v["bodies"])
        for p in self.apart_or_whole(v["bodies"]):
            self.used.add(p)
            self.parts.pop(p)

    def place_parts(self):
        """Parts of components made in this design go where the assembly has them; more copies become parts of their own."""
        for part, held in list(self.parts.items()):
            of = {self.component.get(b) for b in held} - {None, self.scope}
            if len(of) != 1 or part in self.used or part in self.where:
                continue
            for n, (path, m) in enumerate(self.paths.get(next(iter(of)), [])):
                local = part
                if n:
                    local = py_name(f"{part}_{n + 1}", self.taken)
                    self.put(local, f"insert({part}.part)")
                    self.parts[local] = set()
                if not is_unit(m):
                    self.put(None, f"place({local}, {location(m)})")
                    self.where[local] = m
                for k in range(len(path)):
                    self.placed.setdefault(path[k], []).append((local, m))

    def frames_of(self, connector):
        """One side of a joint: (its occurrence here or None for this design, the places its frame may have in the design)."""
        from build123d import Plane
        r = connector.get("resolved")
        if not r:
            raise Unsupported("one of its sides couldn't be read; the part is placed where Fusion has it")
        frame = Plane(origin=xyz(r["origin"]), x_dir=xyz(r["x_axis"]), z_dir=xyz(r["z_axis"])).location
        seen = [str(o["occurrence"].get("value")) for i in connector["inputs"] for p in picks(i["reference"]["value"])
                for o in (p.get("context") or {}).get("value") or [] if o["occurrence"].get("kind") == "occurrence"]
        if not seen:
            return None, [frame]
        held = next((o for o in reversed(seen) if o in self.placed), None)
        if held is None:
            raise Unsupported("a component it joins has no parts here")
        # The frame is in the coordinates of the component picked, which can be one inside the inserted design
        ways = [m for at in self.paths.values() for path, m in at if path and path[-1] == held]
        child = self.components.get(self.occurrences[held]["prototype"])
        inside = [m for at in child.paths.values() for _, m in at] if child else []
        return held, [matrix(m) * frame for m in ways] + [matrix(product_of(w, m)) * frame for w in ways for m in inside]

    def joint(self, v, name):
        """A joint: a mate between a round edge or flat face of each side that gives exactly the position Fusion has.
        The mate's values are worked out here; write() checks where the kernel then puts every part."""
        kind = (v["kind"]["value"].get("motion") or {}).get("kind", "rigid") if v["kind"]["kind"] == "motion" else "rigid"
        mate = {"revolute": "revolute", "rigid": "fastened", "slider": "slider"}.get(kind)
        there = "; the parts are placed where Fusion has them"
        if mate is None:
            raise Unsupported(f"CAAD has no {kind} joint{there}")
        if len(v["connectors"]) != 2:
            raise Unsupported(f"one of its sides couldn't be read{there}")
        (oa, fa), (ob, fb) = (self.frames_of(c) for c in reversed(v["connectors"]))  # Fusion moves the first to the second
        if oa == ob:
            raise Unsupported("both its sides are in one component")
        axis = next((a for a in fa for b in fb if on_line(a, b)), None)
        if axis is None:
            raise Unsupported(f"its sides don't line up where Fusion has the parts{there}")
        everywhere = {p for held in self.placed.values() for p, _ in held}
        sides = [[p for p, _ in self.placed[o]] if o else [p for p in self.parts if p not in self.used and p not in everywhere] for o in (oa, ob)]
        most = MOVING if kind != "rigid" else STILL
        if any(len(s) > most for s, o in zip(sides, (oa, ob)) if o):
            raise Unsupported(f"what it joins is more than {most} parts here{there}")
        if self.stale:
            self.run()
        if any(self.group(p) & {*sides[1]} for p in sides[0]):
            raise Unsupported(f"it closes a loop of joints, which CAAD can't have yet{there}")
        got = self.mating(mate, sides, axis)
        if got is None:
            raise Unsupported(f"no round edge or flat face of each side gives the same position{there}")
        a, b, code = got
        for p, side, o in ((a, sides[0], oa), (b, sides[1], ob)):  # the rest of an inserted component moves with the part joined
            for q in side if o else []:
                if q in self.group(p):
                    continue
                rest = self.mating("fastened", ([p], [q]), None)
                if rest is None:
                    raise Unsupported(f"its component is several parts here that can't be joined to each other{there}")
                self.link(p, q, py_name(f"{q}_fixed", self.taken, "mate"), rest[2])
        self.link(a, b, py_name(name, self.taken, "joint"), code, name)

    def group(self, part):
        seen, todo = {part}, [part]
        while todo:
            p = todo.pop()
            for m in self.mated:
                if p in m:
                    todo += [q for q in m if q not in seen]
                    seen |= m
        return seen

    def link(self, a, b, mate, code, fusion=None):
        """Write a mate. Its parts now follow one place() row, or the design's first part, which is fixed."""
        row = lambda p: next((x for x in self.blocks if x[0] is None and x[1][0].startswith(f"place({p}, ")), None)  # noqa: E731
        order = [*self.source_order()]
        roots = []
        for g in (self.group(a), self.group(b)):
            rows = [r for r in map(row, sorted(g, key=order.index)) if r]
            roots.append((order[0] in g, rows))
        keep = 1 if roots[1][0] or not roots[0][0] and not roots[0][1] and roots[1][1] else 0
        first, rows = roots[keep]
        for r in roots[1 - keep][1]:
            self.blocks.remove(r)
        if not first and not rows:  # nothing says where these are: as drawn
            self.blocks.append([None, [f"place({(a, b)[keep]}, Location((0, 0, 0)))"]])
        self.mated.append({a, b})
        self.blocks.append([None, [(f"# Fusion: {fusion}\n" if fusion else "") + f"{mate} = {code}"]])

    def source_order(self):
        return dict.fromkeys(p for p, _ in self.blocks if p in self.parts)

    def mating(self, mate, sides, axis):
        """(part, part, code) of a mate that keeps the parts where they are. `axis`: the joint's, for one that turns or
        slides; a fastened mate takes any geometry that lines up, the nearest to `axis` first."""
        from build123d import GeomType
        caad = sys.modules["caad"]
        at = {p: matrix(self.where.get(p, UNIT)) for s in sides for p in s}
        if mate == "fastened":
            for p in sides[0]:
                for q in sides[1]:
                    if same_place(at[p], at[q]):
                        return p, q, f"fastened({p}, {q})"
        found = ([], [])
        for what in ("edge", "face"):
            for i, (g, part, _) in enumerate(self.kernel._objs(what)):
                n = 0 if part in sides[0] else 1 if part in sides[1] else None
                if n is None or g.geom_type not in ((GeomType.CIRCLE, *(() if mate == "revolute" else (GeomType.LINE,))) if what == "edge" else (GeomType.PLANE, GeomType.CYLINDER)):
                    continue
                geo = caad._geometry(g, "a joint")
                world = at[part] * line_of(geo)
                if mate == "revolute" and not on_line(world, axis) or mate == "slider" and abs(abs(axes(world)[2].dot(axes(axis)[2])) - 1) > 1e-9:
                    continue  # a slide only needs the direction
                far = (world.position - axis.position).length if axis else 0.0
                found[n].append((2 if g.geom_type == GeomType.LINE else int(what == "face" or not g.is_closed), round(far, 3), what, i, part, geo, world))
        near = [sorted(f, key=lambda x: x[:4])[:NEAREST] for f in found]
        for x in sorted(((a, b) for a in near[0] for b in near[1] if on_line(a[6], b[6])), key=lambda x: (x[0][0] + x[1][0], x[0][1] + x[1][1])):
            (_, _, wa, ia, p, ga, _), (_, _, wb, ib, q, gb, _) = x
            between = at[p].inverse() * at[q]
            for flip in (False, True):
                a, b = caad._frames(ga, gb, flip, False, caad._centred(mate, ga, gb))
                m = a.inverse() * between * b
                z = turn_of(m)
                if z is None or mate == "slider" and abs(z) > 1e-6:
                    continue
                along = m.position.Z
                names = [("angle", z), ("offset", along)] if mate != "slider" else [("position", along)]
                more = "".join(f", {k}={num(round(y, 6))}" for k, y in names if abs(y) > 1e-6) + (", flip=True" if flip else "")
                ea, eb = (self.kernel.select(w, [i], one=True)["selectors"][0]["expr"] for w, i in ((wa, ia), (wb, ib)))
                return p, q, f"{mate}({ea}, {eb}{more})"
        return None

    def check_joints(self, before, first):
        """The kernel puts every part where Fusion has it, or the joints are left out: {} or {step name: why}."""
        if len(self.blocks) == len(before[0]) and not self.mated:
            return
        try:
            at = self.run()["assembly"]
            wrong = [p for p in self.where if p in self.parts and p not in self.used
                     and not all(abs(x - y) < 2e-3 for r, q in zip(placed_at(at, p) or [[9e9] * 4] * 3, self.where[p]) for x, y in zip(r, q))]
            why = f"the joints would put {', '.join(wrong[:3])} somewhere else" if wrong else None
        except Unsupported as e:
            why = str(e)
        if why:
            self.blocks, self.mated, self.stale = before[0], [], True
            self.steps[first:] = [(n, "missing", [f"{why}; the parts are placed where Fusion has them"] if s == "ok" else t) for n, s, t in self.steps[first:]]

    def step(self, f):
        o = f["definition"]["operation"]
        if (f.get("suppressed") or {}).get("value"):
            raise Unsupported("it's suppressed in Fusion, so it isn't built")
        kind, v = o["kind"], o.get("value")
        if kind == "extrude":
            return self.extrude(v, f["name"])
        elif kind in ("fillet", "chamfer"):
            self.rounded(v, f["name"], kind)
        elif kind == "hole":
            return self.hole(v, f["name"])
        elif kind == "shell":
            self.shell(v, f["name"])
        elif kind == "pattern":
            return self.pattern(v, f["name"])
        elif kind == "revolve":
            self.revolve(v, f["name"])
        elif kind == "combine":
            self.combine(v, f["name"])
        elif kind == "loft":
            self.loft(v, f["name"])
        elif kind == "primitive":
            self.primitive(v, f["name"])
        elif kind == "split":
            self.split(v, f["name"])
        elif kind == "place":
            self.insert(v, f["name"])
        elif kind == "stored":
            self.stored(v, f["name"])
        elif kind == "transform_bodies":
            self.move(v, f["name"])
        elif kind == "extract":
            self.copied(v, f["name"])
        elif kind == "delete_bodies":
            self.removed(v, f["name"])
        elif kind == "native" and v.get("kind") in ("f3d:Position", "f3d:Snapshot"):
            return  # a captured position: the parts are placed where they ended up
        elif kind == "native" and v.get("kind") == "f3d:Canvas":
            self.notes.append(f"{f['name']}: a picture to draw over, not imported")
        elif kind == "datum":
            if self.datum(v):
                return
            return ["a construction plane, axis or point: not written, what uses it has its position"]
        elif kind == "joint":
            self.joint(v, f["name"])
        else:
            raise Unsupported(f"CAAD's importer doesn't know this kind of step yet ({kind})")

    def off(self, i):
        """Does Fusion not build this step (suppressed, or after the timeline marker)?"""
        return i in self.rolled or bool((self.features[i].get("suppressed") or {}).get("value"))

    def left_over(self):
        """Finished bodies no part holds."""
        return [k for k in self.finals if k not in self.gone and not any(k in held for held in self.parts.values())]

    def write(self, timeline):
        self.write_parameters()
        self.order = [m["value"] for m in timeline if m.get("value") in self.features]
        for i in self.order:  # what later steps use up, also when those can't be written
            o = self.features[i]["definition"]["operation"]
            if self.off(i):
                continue
            if o["kind"] == "delete_bodies" and o["value"].get("retain", "delete_selected") == "delete_selected":
                self.gone |= self.quietly(o["value"]["bodies"])
            elif o["kind"] == "combine" and o["value"].get("tools_after") == "consumed":
                self.gone |= self.quietly(o["value"]["tools"])
        for i in self.order:
            if not self.off(i) and self.features[i]["definition"]["operation"]["kind"] in ("transform_bodies", "extract", "delete_bodies", "combine", "split", "extrude", "revolve", "hole"):
                self.used_alone |= named_bodies(self.features[i]["definition"]["operation"])
        for member in timeline:
            f = self.features.get(member.get("value"))
            if f and f["definition"]["operation"]["kind"] == "hole":
                try:
                    at = self.hole_points(f["definition"]["operation"]["value"])
                except Unsupported:
                    continue
                for i in at:
                    mine = self.drills.setdefault(self.entities[i]["sketch"], [])
                    mine += [i] * (i not in mine)
        pending = []  # sketches before the first body: they go into its block
        first = None
        before, first_joint = [], []

        def joints_last():  # they move parts, so they wait until all are in place
            late = []
            for member in timeline:
                f = self.features.get(member.get("value"))
                if f is None:
                    continue
                if f["definition"]["operation"]["kind"] == "joint":
                    late.append(f)
                else:
                    yield f
            self.now = None
            for p, held in list(self.parts.items()):  # used up by a step that didn't come across
                if held and held <= self.gone:
                    self.notes.append(f"{p}: a step that isn't here uses it up or removes it in Fusion, so it isn't in the result")
                    self.used.add(p)
                    self.parts.pop(p)
                    self.stale = True
            whole = {b for f in self.features.values() if f["definition"]["operation"]["kind"] == "stored" for b in f["definition"]["operation"]["value"].get("bodies") or []}
            built = self.shapes() if self.built() else {}
            for p in self.parts:  # only sketches: the body it was to be didn't come across
                if p not in built and not self.stale:
                    self.parts[p] = set()
            for k in self.left_over():
                if k in self.hidden or k in whole:  # a base feature that couldn't be brought in: too big
                    continue
                try:
                    self.attempt(lambda k=k: self.stored_part([k], "finished shape, without its steps"))
                    self.shapes_only.append(k)
                except Unsupported:
                    pass
            try:
                self.attempt(self.place_parts, later=True)
            except Unsupported as e:
                self.steps.append(("Components", "missing", [str(e)]))
            before.append([[p, list(c)] for p, c in self.blocks])
            first_joint.append(len(self.steps))
            yield from late
        for at, f in enumerate(joints_last()):
            self.now = f["id"]
            progress(self.name, f["name"], at, len(self.order))
            quick = f["definition"]["operation"]["kind"] in ("stored", "place", "datum", "native", "joint")
            try:
                if f["id"] in self.rolled:
                    raise Unsupported("it comes after the timeline marker in Fusion, so it isn't built")
                if f["id"] in self.sketch_of:
                    if first is None and not self.parts:
                        first = self.add_part({next(iter(self.finals))} if self.finals else set())
                    got = []
                    part = self.blocks[-1][0] if self.blocks and self.blocks[-1][0] in self.parts else first or next(iter(self.parts))
                    self.attempt(lambda: got.append(self.write_sketch(self.sketch_of[f["id"]], part)))
                    self.steps.append((f["name"], got[0][1], got[0][0]))
                else:
                    if first and not pending and f["definition"]["operation"]["kind"] != "datum":
                        pending.append(f)
                        held = self.parts.pop(first)
                        self.taken.discard(first)
                        try:
                            self.attempt(lambda: self.step(f), later=quick)
                        except Exception:
                            self.parts[first] = held
                            self.taken.add(first)
                            pending.clear()
                            raise
                    else:
                        said = []
                        self.attempt(lambda: said.extend(self.step(f) or []), later=quick)
                        self.steps.append((f["name"], "partly" if said else "ok", said))
                        continue
                    self.steps.append((f["name"], "ok", []))
            except Unsupported as e:
                self.steps.append((f["name"], "missing", [str(e)]))
            except Exception as e:  # noqa: BLE001 - a record of a shape not met before: the rest still comes across
                self.steps.append((f["name"], "missing", [f"the importer failed on it ({type(e).__name__}: {str(e)[:150]})"]))
        self.check_joints(before, first_joint[0])
        return self

    def compare(self):
        """[(part, volume here, Fusion's volume, same)] for the finished bodies."""
        if not self.blocks:
            return [(self.body_names.get(k) or "a body", 0.0, self.finals[k].volume, False) for k in self.left_over() if k not in self.hidden]
        self.run()
        shapes, out = self.shapes(), []
        for part, held in self.parts.items():
            shape = shapes.get(part)
            mine = sorted(held & set(self.finals), key=list(self.finals).index) if shape is not None else []
            solids = shape.solids() if shape is not None else []
            pairs = [(k, s) for k in mine for s in solids if same_solid(s, self.finals[k])]
            if len(solids) > 1 and len({k for k, _ in pairs}) == len(mine):  # bodies of their own in Fusion, one part here
                out += [(part, s.volume, self.finals[k].volume, True) for k, s in pairs]
                continue
            for k in mine[:1]:
                f = self.finals[k]
                a, b = shape.bounding_box(), f.bounding_box()
                there = all(abs(x - y) < 0.01 for x, y in zip((*a.min, *a.max), (*b.min, *b.max)))
                same = there and abs(shape.volume - f.volume) < MATCH * f.volume and abs(shape.area - f.area) < 2 * MATCH * f.area
                same = same and (alike(shape, f) or overlap(shape, f) > (1 - MATCH) * f.volume)
                if there and not same and abs(shape.volume - f.volume) < 0.01 * f.volume:
                    (v, area, c), (w, area_, c_) = meshed(shape), meshed(f)
                    if abs(v - w) < MATCH * w and abs(area - area_) < MATCH * area_ and (c - c_).length < 0.01:
                        out.append((part, v, w, True))
                        continue
                out.append((part, shape.volume, f.volume, same))
            if shape is None:
                out += [(part, 0.0, self.finals[k].volume, False) for k in held if k in self.finals and k not in self.gone]
        out += [(self.body_names.get(k) or "a body", 0.0, self.finals[k].volume, False) for k in self.left_over() if k not in self.hidden]
        return out


def solids_of(r):
    if r is None:
        return []
    return [q for x in r for q in solids_of(x)] if isinstance(r, (list, tuple)) else list(r.solids())


def once(s, what, work):
    """work(), kept on the shape. Moving a shape copies what is kept on it, so it only counts for this one, where it is now."""
    here = id(s), tuple(s.position), tuple(s.orientation)
    kept = getattr(s, what, None)
    if not kept or kept[0] != here:
        kept = here, work()
        setattr(s, what, kept)
    return kept[1]


def box(s):
    """(min, max) of a shape's bounding box."""
    def work():
        b = s.bounding_box()
        return tuple(b.min), tuple(b.max)
    return once(s, "_caad_box", work)


def measures(s):
    return once(s, "_caad_measures", lambda: (s.volume, s.area, s.center()))


def meshed(s):
    """(volume, area, centre) from a fine mesh. OpenCascade's own figures can be out by a part in a hundred for a body whose
    lofted faces came through STEP: it measures those by their edges as drawn on the surface, a mesh by the edges in space."""
    from copy import deepcopy
    import numpy as np
    from build123d import Vector
    points, triangles = deepcopy(s).tessellate(box_diagonal(s) * 1e-5, 0.05)
    p = np.array([tuple(q) for q in points])
    mid = p.mean(axis=0)
    t = p[np.array(triangles)] - mid
    v = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])) / 6
    area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() / 2
    centre = mid + (t.sum(axis=1) * v[:, None]).sum(axis=0) / 4 / v.sum()
    return float(v.sum()), float(area), Vector(*map(float, centre))


def box_diagonal(s):
    lo, hi = box(s)
    return sum((q - p) ** 2 for p, q in zip(lo, hi)) ** 0.5


def overlap(a, b):
    (a0, a1), (b0, b1) = box(a), box(b)
    if any(p > q for p, q in zip((*a0, *b0), (*b1, *a1))):
        return 0.0
    if same_solid(a, b):  # OpenCascade can find nothing in common between two solids whose every face coincides
        return a.volume
    return sum(s.volume for s in solids_of(a.intersect(b)))


def same_solid(a, b):
    (a0, a1), (b0, b1) = box(a), box(b)
    if any(abs(p - q) >= 1e-3 for p, q in zip((*a0, *a1), (*b0, *b1))):
        return False
    (va, sa, ca), (vb, sb, cb) = measures(a), measures(b)
    return abs(va - vb) < 1e-6 * vb and abs(sa - sb) < 1e-6 * sb and (ca - cb).length < 1e-4


def alike(a, b):
    """The same volume, area and centre to a part in ten thousand: surer than an overlap, which can take OpenCascade minutes for
    two complex solids that nearly coincide."""
    (va, sa, ca), (vb, sb, cb) = measures(a), measures(b)
    return abs(va - vb) < 1e-4 * vb and abs(sa - sb) < 1e-4 * sb and (ca - cb).length < 1e-3


def touching(a, b):
    """Share some area: enough to become one body."""
    if a.distance_to(b) > 1e-6:
        return False
    return a.fuse(b).area < a.area + b.area - 1e-6


def matrix(m):
    """A decoded transform (rows of 3 × 4) as a Location."""
    from build123d import Plane
    return Plane(origin=[r[3] for r in m], x_dir=[r[0] for r in m], z_dir=[r[2] for r in m]).location


def axes(loc):
    from build123d import Plane
    p = Plane(loc)
    return p.x_dir, p.y_dir, p.z_dir


def on_line(a, b):
    """Are the Z axes of two Locations one line (either way round)?"""
    za, zb, apart = axes(a)[2], axes(b)[2], b.position - a.position
    return abs(abs(za.dot(zb)) - 1) < 1e-9 and (apart - za * apart.dot(za)).length < 2e-3


def same_place(a, b):
    return (a.position - b.position).length < 1e-5 and all(x.dot(y) > 1 - 1e-12 for x, y in zip(axes(a), axes(b)))


def turn_of(m):
    """The turn about Z in degrees of a Location that only turns about Z and moves along it, else None."""
    x, _, z = axes(m)
    if z.Z < 1 - 1e-9 or math.hypot(m.position.X, m.position.Y) > 1e-3:
        return None
    return math.degrees(math.atan2(x.Y, x.X))


def line_of(geo):
    from build123d import Plane
    return Plane(origin=geo[1], z_dir=geo[2]).location


def placed_at(assembly, part):
    """The rows of a part's 3 × 4 transform in the kernel's result."""
    m = ((assembly or {}).get("placements") or {}).get(part)
    return [m[i:i + 4] for i in (0, 4, 8)] if m else None


def location(m):
    """A decoded transform (rows of a 3 × 4 matrix) as a Location in code."""
    return at_code(matrix(m))


def at_code(p):
    at, turn = tuple(p.position), tuple(p.orientation)
    return f"Location(({', '.join(num(q) for q in at)})" + (f", ({', '.join(num(q) for q in turn)})" if any(abs(q) > 1e-9 for q in turn) else "") + ")"


# --- A whole file ----------------------------------------------------------------------------------

def progress(design, step, at, of):
    """Called before each step of a timeline; the command sets its own."""


def convert(kernel, doc, step, name, linked=(), taken=()):
    """{file name: source} and the designs, components first. A design's `imports` are the STEP files it needs. `linked`:
    the files of the designs it links to (and of those they link to), named as in Fusion; an .f3z has them inside. `taken`: names of designs that are there already."""
    import build123d
    read, kept = build123d.import_step, {}

    def import_step(path):  # every step builds the design again: read each file once
        key = os.path.abspath(path)
        if key not in kept:
            kept[key] = read(path)
        return copy.copy(kept[key])
    build123d.import_step = import_step
    project = Project(linked, taken)
    try:
        return converted(kernel, doc, step, name, project)
    finally:
        build123d.import_step = read
        if project.tryout:
            project.tryout.close()


class Project:
    """What the designs of one import share."""

    def __init__(self, linked, taken=()):
        self.files, self.imports, self.taken, self.designs = {}, {}, set(taken), []
        self.linked = {plain(os.path.splitext(os.path.basename(p))[0]): p for p in linked}
        self.read = {}  # path -> its design, None while it is being read
        self.tryout = Tryout() if hasattr(os, "fork") else None


def plain(name):
    """A design's name for comparing: files can't hold every character of it."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def converted(kernel, doc, step, name, project):
    doc = {**doc, "geometry": {**doc["geometry"], "bodies": [b for b in doc["geometry"]["bodies"] if not b["id"].startswith("f3d:tspline:")]}}  # a form's own control shape
    solid = read_bodies(step, doc)
    bodies = [b for b in doc["geometry"]["bodies"] if b["kind"] == "solid"]
    products = {p["id"]: p for p in doc["model"]["product_definitions"]}
    occurrences = {o["id"]: o for o in doc["model"]["occurrences"]}
    used = {o["prototype"] for o in occurrences.values()}
    # The files in it: the exported design and, in an .f3z, the ones it links to. Components made inside a design are part of its file.
    own_file = [i for i, p in products.items() if (p.get("storage") or {}).get("kind") == "file"]
    root = next((i for i in own_file if i.endswith("#root")), None) or next((i for i in own_file if i not in used), None) or next(iter(products), None)
    of = lambda record: scope(record, own_file, root)  # noqa: E731
    timelines = {}
    known = {f["id"] for f in doc["design"]["features"]}
    for c in doc["design"]["containers"]:
        members = c["value"].get("members") or []
        first = next((m["value"] for m in members if m.get("value") in known), None)
        if first and c["value"].get("kind") == "timeline":
            timelines.setdefault(of(first), []).extend(members)
    linked = {s: {o["prototype"] for i, o in occurrences.items() if o["prototype"] in timelines and s == holder(i, products, of)} for s in timelines}
    order = []
    while len(order) < len(timelines):  # a design after those in it
        ready = [s for s in timelines if s not in order and linked[s] <= {*order, s}] or [s for s in timelines if s not in order]
        order.append(ready[0])
    done, files, taken, imports = {}, project.files, project.taken, project.imports
    for i, p in products.items():  # designs it links to, from files of their own
        storage = p.get("storage") or {}
        if storage.get("kind") != "external" or i not in used:
            continue
        title = re.sub(r"\.[0-9a-f]{8}-[0-9a-f-]{27}$", "", os.path.splitext(os.path.basename(storage.get("path") or ""))[0]).lstrip("_")
        path = project.linked.get(plain(title))
        if path and path not in project.read:
            project.read[path] = None
            project.read[path] = converted(kernel, *decode(path), title, project)[1][-1]
        if path and project.read[path]:
            done[i] = project.read[path]
    for s in order:
        product = products.get(s) or {}
        title = product.get("name") or next((f["name"].removeprefix("Component Insert ").rsplit(":", 1)[0] for f in doc["design"]["features"]
                                             if f.get("name") and f["definition"]["operation"]["kind"] == "place" and doc_occurrence(doc, f) == s), None)
        own = py_name(name if s == root else title or product.get("label"), taken, "design")
        mine = {b["id"]: b for b in bodies if of(b["id"]) == s}
        d = done[s] = Design(kernel, doc, s, own, {k: solid[k] for k in mine}, mine, done)
        d.base = {f"designs/{n}.py": src for n, src in files.items()} | imports | {"pyproject.toml": "[tool.caad]\nformat = 1\n"}
        kernel.set_project(d.base)
        d.tryout = project.tryout
        d.write(timelines[s])
        d.result = d.compare()
        files[own] = d.source()
        imports |= d.imports
        project.designs.append(d)
    return files, project.designs


def holder(occurrence, products, of):
    """The file whose component holds this occurrence."""
    p = next((i for i, p in products.items() if occurrence in (p.get("occurrences") or [])), None)
    return p if p and (products[p].get("storage") or {}).get("kind") == "file" else of(p or occurrence)


def doc_occurrence(doc, f):
    want = f["definition"]["operation"]["value"].get("occurrence")
    return next((o["prototype"] for o in doc["model"]["occurrences"] if o["id"] == want), None)


def scope(record, scopes, root):
    """The component a record belongs to: its id carries the member file of a linked design."""
    m = re.match(r"f3d:([^@:#]+\.f3d)@", record)
    return next((s for s in scopes if m[1] in s), None) if m else root


def report(designs):
    lines = []
    for d in designs:
        good = sum(s[1] == "ok" for s in d.steps)
        lines.append(f"{d.name}: {good} of {len(d.steps)} timeline steps came across" + ("" if good == len(d.steps) else ", see below"))
        for name, state, notes in d.steps:
            if state != "ok" or notes:
                lines.append(f"  {'MISSING ' if state == 'missing' else ''}{name}: {'; '.join(notes)}")
        for k in d.shapes_only:
            part = next((p for p, held in d.parts.items() if k in held), None)
            lines.append(f"  {part}: only its finished shape came across, as a STEP file, not the steps that made it")
        hidden = [k for k in d.left_over() if k in d.hidden]
        if hidden:
            lines.append(f"  Not brought in: {len(hidden)} hidden {'body' if len(hidden) == 1 else 'bodies'}, used up by a step or hidden by somebody. If needed: show in Fusion and export again")
        lines += [f"  Note: {n}" for n in dict.fromkeys(d.notes)]
        for part, here, there, same in d.result:
            lines.append(f"  {part}: {'same as Fusion' if same else 'DIFFERENT from Fusion'} ({here:.1f} mm³, Fusion {there:.1f})")
    return "\n".join(lines)

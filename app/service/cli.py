"""caad: check, render and export CAAD designs from the command line, with or without a page open.

  caad list                                  the workspace's projects and designs
  caad check DESIGN                          build it: timeline, errors, size, volume, whether it is a valid solid
  caad render DESIGN [-o FILE] [--view V]    a picture: six views in one, or one of iso, front, top, ...
  caad export DESIGN [--format stl|step|3mf] [--part NAME]   into the project's exports/
  caad import FILE.f3z [LINKED.f3d…] [--project P] [--name N] [--force]   a Fusion design with its timeline, and what didn't come across
  caad tool NAME ['{"json": "arguments"}']   ask the open page: get_selection, get_notes, render, highlight, ...
  caad guide [SECTION]                       how to write designs (build123d and CAAD's conventions)
  caad url                                   the links that open CAAD in a browser (they hold the access token)
  caad status                                is the service running, are pages open

DESIGN is a path in the workspace, any path to the file, or just its name when only one design has it.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TEMP = tempfile.gettempdir()  # before the kernel makes its own, which goes when it ends
SKIP = {"node_modules", "venv", "__pycache__", "dist", "build"}


def config():
    folder = os.environ.get("CAAD_CONFIG") or os.path.expanduser("~/.config/caad")
    given = {}
    if os.path.exists(os.path.join(folder, "config.json")):
        with open(os.path.join(folder, "config.json")) as f:
            given = json.load(f)
    token = os.path.join(folder, "token")
    full = lambda path: os.path.realpath(os.path.expanduser(path))
    return {"port": 7350, "interfaces": ["tailscale0"], **given, "token": open(token).read().strip() if os.path.exists(token) else None,
            "workspace": full(given.get("workspace", "~/cad-models")), "folders": {n: full(p) for n, p in given.get("folders", {}).items()}}


CONFIG = config()
ROOT = CONFIG["workspace"]
FOLDERS = CONFIG["folders"]  # more folders by name, as if they were in the workspace (files.mjs)


def fail(text):
    raise SystemExit(text)  # printed as an error; the exit code is 1


def read(path):
    with open(path, encoding="utf-8", newline=None) as f:
        return f.read()


def walk():
    for top in (ROOT, *FOLDERS.values()):
        for folder, names, files in os.walk(top):
            names[:] = sorted(n for n in names if n not in SKIP and not n.startswith(".") and not (folder == ROOT and n in FOLDERS))
            for name in sorted(files):
                if not name.startswith("."):
                    yield os.path.join(folder, name)


def inside(path):
    """The name ("" for the workspace itself) and path of the folder a file is in, or None."""
    return max(((n, top) for n, top in (("", ROOT), *FOLDERS.items()) if path == top or path.startswith(top + os.sep)), key=lambda x: len(x[1]), default=None)


def shown(path):
    """A file's path in the workspace, as the page has it."""
    name, top = inside(path) or ("", ROOT)
    return os.path.normpath(os.path.join(name, os.path.relpath(path, top))).replace(os.sep, "/")


def located(path):
    """The file a workspace path names."""
    name, _, rest = path.replace(os.sep, "/").partition("/")
    return os.path.normpath(os.path.join(FOLDERS[name], rest) if name in FOLDERS else os.path.join(ROOT, path))


def is_design(path):
    return path.endswith(".py") and re.search(r"^\s*with\s+BuildPart\s*\(", read(path), re.M)


def find(design):
    for path in (located(design), os.path.abspath(design)):
        if os.path.isfile(path):
            path = os.path.realpath(path)
            if not inside(path):
                fail(f"{path} isn't in the workspace {' or '.join((ROOT, *FOLDERS.values()))}")
            return path
    name = design.removesuffix(".py") + ".py"
    hits = [p for p in walk() if os.path.basename(p) == name and is_design(p)]
    if len(hits) == 1:
        return hits[0]
    fail(f"More than one design is called {name}: " + ", ".join(map(shown, hits)) if hits
         else f"There is no design {design} in {ROOT} (caad list shows them)")


def project_of(path):
    """The folder of the project a design is in, or None."""
    folder = os.path.dirname(path)
    while inside(folder):
        toml = os.path.join(folder, "pyproject.toml")
        if os.path.exists(toml) and re.search(r"^\s*\[tool\.caad\]", read(toml), re.M):
            return folder
        folder = os.path.dirname(folder)
    return None


def open_design(design):
    """The kernel with the design's project in it, as the page does it; the design's path and source."""
    path = find(design)
    sys.path.insert(0, HERE)
    from kernel_native import load
    kernel = load()
    files, project = {}, project_of(path)
    if project:
        for p in walk():
            rel = os.path.relpath(p, project).replace(os.sep, "/")
            if rel.startswith("../"):
                continue
            if p.endswith(".py"):
                files[rel] = read(p)
            elif rel.startswith("imports/") and re.search(r"\.(step|stp)$", p, re.I):
                with open(p, "rb") as f:
                    files[rel] = f.read()
    kernel.set_project(files)
    return kernel, path, read(path)


def build(kernel, path, src):
    rel = shown(path)
    r = kernel.run(src, rel)
    if not r["ok"]:
        e = r["error"]
        where = f" at feature {e['feature']}" if e.get("feature") is not None else ""
        print(f"{rel}: FAILED{where}{f' (line {e['line']})' if e.get('line') else ''}: {e['message']}")
    return rel, r


def check(a):
    kernel, path, src = open_design(a.design)
    rel, r = build(kernel, path, src)
    if r["ok"]:
        print(f"{rel}: built OK in {r['times']['build']} s")
    problems = not r["ok"]
    if r["mesh"]:
        for name, shape in kernel._current["parts"]:
            box, solids = shape.bounding_box(), len(shape.solids())
            valid = shape.is_valid
            problems |= not valid
            print(f"  {name}: {box.size.X:.2f} × {box.size.Y:.2f} × {box.size.Z:.2f} mm, from ({box.min.X:.2f}, {box.min.Y:.2f}, {box.min.Z:.2f}); "
                  f"{shape.volume:.0f} mm³; {'valid' if valid else 'NOT VALID'}, {solids} solid{'' if solids == 1 else 's (separate pieces)'}")
    if r["timeline"]:
        print("  Timeline:")
        for f in r["timeline"]["features"]:
            sketch = f.get("sketch") or {}
            dof = sketch.get("dof")
            notes = [None if dof is None else "fully constrained" if dof == 0 else f"{dof} degrees of freedom left", sketch.get("message")]
            print(f"  {f['index']:>3}  line {f['line']:<4} {f['status']:<8} {f['label']}" + "".join(f"  ({n})" for n in notes if n))
    for p in r.get("params") or []:
        if isinstance(p, dict) and "name" in p:
            print(f"  {p['name']} = {p.get('expr', p.get('value'))}")
    return 1 if problems else 0


def render(a):
    kernel, path, src = open_design(a.design)
    _, r = build(kernel, path, src)
    if not r["mesh"]:
        fail("There is no solid to draw.")
    import render as pictures
    colors = dict(r.get("colors") or {})
    size = {"width": a.width, "height": a.height} if a.width and a.height else {}
    mesh = pictures.assembled(r["mesh"], r.get("assembly"))
    image = pictures.sheet(mesh, colors, **size) if a.view == "sheet" else pictures.draw(mesh, colors, a.view, **size)
    out = a.out or os.path.join(TEMP, f"caad-{os.path.basename(path).removesuffix('.py')}-{a.view}.png")
    image.save(out)
    print(out)
    return 0 if r["ok"] else 1


def export(a):
    kernel, path, src = open_design(a.design)
    rel = shown(path)
    try:
        r = kernel.export_part(src, rel, a.format, a.part)
    except ValueError as e:
        fail(str(e))
    name = os.path.basename(path).removesuffix(".py")
    base = os.path.join(project_of(path) or os.path.dirname(path), "exports")  # the same places as the page's Export
    for f in r["files"]:
        out = os.path.join(base, f"{name}.step") if a.format == "step" and not a.part else os.path.join(base, name, f"{f['part'] or name}.{a.format}")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as g:
            g.write(f["data"])
        print(out)
    if r["skipped"]:
        print(f"Left out, no solid: {', '.join(r['skipped'])}", file=sys.stderr)
    return 0


def fusion(a):
    """A Fusion file as designs of a project (docs/13)."""
    if not a.json:
        return bring_in(a)
    try:
        return bring_in(a)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(json.dumps({"error": e.code}), flush=True)
        raise


def bring_in(a):
    if not os.path.isfile(a.file) or not a.file.lower().endswith((".f3d", ".f3z")):
        fail(f"{a.file} is no Fusion file (.f3d or .f3z)")
    folder = located(a.project) if a.project else next((os.path.dirname(p) for p in walk() if os.path.basename(p) == "pyproject.toml" and project_of(p)), None)
    if not folder or project_of(os.path.join(folder, "x")) != folder:
        fail(f"There is no project {a.project or ''} in {ROOT}")
    sys.path.insert(0, HERE)
    import fusion_import as importer
    from kernel_native import load
    tell = (lambda **line: print(json.dumps(line), flush=True)) if a.json else (lambda **line: None)
    importer.progress = lambda design, step, at, of: tell(progress={"design": design, "step": step, "at": at, "of": of})
    there = os.path.join(folder, "designs")
    taken = {n[:-3] for n in os.listdir(there) if n.endswith(".py")} if a.json and os.path.isdir(there) else ()  # the page's: never in place of one
    doc, step = importer.decode(a.file)
    files, designs = importer.convert(load(), doc, step, a.name or os.path.splitext(os.path.basename(a.file))[0], a.linked, taken)
    paths = {os.path.join(folder, "designs", f"{n}.py"): src for n, src in files.items()}
    paths |= {os.path.join(folder, *rel.split("/")): data for d in designs for rel, data in d.imports.items()}
    there = [shown(p) for p in paths if os.path.exists(p)]
    if there and not a.force:
        fail(f"{', '.join(there)} already exist{'s' if len(there) == 1 else ''}: give another --name, or --force to replace")
    for p, data in paths.items():
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())
    if a.json:
        rel = lambda name: shown(os.path.join(folder, "designs", f"{name}.py"))
        tell(result={"report": importer.report(designs), "designs": [{"path": rel(d.name), "name": d.name, "steps": len(d.steps),
            "missing": [[s, "; ".join(notes)] for s, state, notes in d.steps if state == "missing"],
            "partly": [[s, "; ".join(notes)] for s, state, notes in d.steps if state != "missing" and notes],
            "bodies": [[part, bool(same)] for part, _, _, same in d.result],
            "shapes": [p for p, held in d.parts.items() if held & set(d.shapes_only)]} for d in designs]})
        return 0
    print(importer.report(designs))
    print("Written: " + ", ".join(map(shown, paths)))
    return 0 if all(s[1] != "missing" for d in designs for s in d.steps) and all(x[3] for d in designs for x in d.result) else 1


def list_designs(a):
    print(f"Workspace {ROOT}")
    for name, top in FOLDERS.items():
        print(f"{name}/ is {top}" + ("" if os.path.isdir(top) else ", which isn't there (yet)"))
    for p in walk():
        rel = shown(p)
        if os.path.basename(p) == "pyproject.toml":
            print(f"{os.path.dirname(rel) or '.'}/  (project)")
        elif is_design(p):
            print(f"  {rel}  parts: {', '.join(re.findall(r'^with\s+BuildPart\s*\(.*\)\s+as\s+(\w+)', read(p), re.M))}")
        elif re.search(r"\.(py|step|stp|stl|3mf|gcode)$", p, re.I):
            print(f"  {rel}")
    return 0


def service(method, call, body=None):
    request = urllib.request.Request(f"http://127.0.0.1:{CONFIG['port']}/api/{call}", method=method, headers={"Authorization": f"Bearer {CONFIG['token']}"},
                                     data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(request, timeout=130) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        fail(e.read().decode())
    except urllib.error.URLError as e:
        fail(f"The CAAD service isn't running on port {CONFIG['port']}: {e.reason}")


def tool(a):
    r = service("POST", "tool", {"name": a.name, "arguments": json.loads(a.arguments)})
    for i, c in enumerate(r["content"]):
        if c["type"] == "text":
            print(c["text"])
        else:
            handle, out = tempfile.mkstemp(prefix=f"caad-{a.name}-", suffix=".png")
            with os.fdopen(handle, "wb") as f:
                f.write(base64.b64decode(c["data"]))
            print(f"Picture: {out}")
    return 1 if r.get("isError") else 0


def guide(a):
    sections = re.split(r"\n(?=## )", read(os.path.join(os.path.dirname(HERE), "public", "agent", "guide.md")))
    if not a.section:
        print("\n".join(sections))
        return 0
    hits = [s for s in sections if a.section.lower() in s.split("\n")[0].lower()]
    print("\n".join(hits) or "Sections:\n" + "\n".join(s.split("\n")[0] for s in sections))
    return 0 if hits else 1


def url(a):
    if not CONFIG["token"]:
        fail("There is no access token yet: start the service first.")
    hosts = ["127.0.0.1"]
    for name in CONFIG["interfaces"]:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", name], capture_output=True, text=True).stdout
        hosts += re.findall(r"inet ([\d.]+)", out)
    for host in hosts:
        print(f"http://{host}:{CONFIG['port']}/?token={CONFIG['token']}")
    return 0


def status(a):
    s = service("GET", "status")
    print(f"Running on port {CONFIG['port']}; models in {s['workspace']}; {s['pages']} page(s) open")
    if CONFIG.get("autopush"):
        ahead = subprocess.run(["git", "-C", ROOT, "rev-list", "--count", "@{upstream}..HEAD"], capture_output=True, text=True)
        n = ahead.stdout.strip()
        print("Backup: can't tell, the models' branch has no upstream to push to" if ahead.returncode
              else "Backup: every saved version is pushed" if n == "0" else f"Backup: {n} version(s) not pushed yet (see: journalctl --user -u caad)")
    return 0


def main():
    parser = argparse.ArgumentParser(prog="caad", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(required=True, metavar="COMMAND")
    def command(name, run, *arguments):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        for names, options in arguments:
            p.add_argument(*names, **options)
    design = (["design"], {})
    command("list", list_designs)
    command("check", check, design)
    command("render", render, design, (["-o", "--out"], {}), (["--width"], {"type": int}), (["--height"], {"type": int}),
            (["--view"], {"default": "sheet", "choices": ["sheet", "iso", "back-iso", "below", "front", "back", "right", "left", "top", "bottom"]}))
    command("export", export, design, (["--format"], {"default": "stl", "choices": ["stl", "step", "3mf"]}), (["--part"], {}))
    command("import", fusion, (["file"], {}), (["linked"], {"nargs": "*"}), (["--project"], {}), (["--name"], {}), (["--force"], {"action": "store_true"}),
            (["--json"], {"action": "store_true", "help": argparse.SUPPRESS}))  # for the service: progress and result as JSON lines
    command("tool", tool, (["name"], {}), (["arguments"], {"nargs": "?", "default": "{}"}))
    command("guide", guide, (["section"], {"nargs": "?"}))
    command("url", url)
    command("status", status)
    a = parser.parse_args()
    raise SystemExit(a.run(a))


main()

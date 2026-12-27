"""Pictures of a built design without a browser, for agents: shaded faces with their edges, in the parts' colours."""
import numpy as np
from PIL import Image, ImageColor, ImageDraw

PALETTE = ["orange", "mediumseagreen", "hotpink", "gold", "lightslategray", "coral", "yellowgreen", "tan", "indianred", "silver"]
VIEWS = {  # where the camera is, seen from the model
    "iso": (1, -1.2, 0.9), "back-iso": (-1, 1.2, 0.9), "below": (1, -1.2, -0.9), "front": (0, -1, 0), "back": (0, 1, 0),
    "right": (1, 0, 0), "left": (-1, 0, 0), "top": (0, 0, 1), "bottom": (0, 0, -1)}
SHEET = ["iso", "back-iso", "front", "right", "top", "below"]
BACKGROUND, EDGE = (246, 247, 249), (40, 44, 52)
OVERSAMPLE = 2


def _axes(view):
    back = np.array(VIEWS[view], float)
    back /= np.linalg.norm(back)
    up = np.array([0, 1, 0] if abs(back[2]) > 0.99 else [0, 0, 1], float)
    right = np.cross(up, back)
    right /= np.linalg.norm(right)
    return np.array([right, np.cross(back, right), back])


def assembled(mesh, assembly):
    """The mesh with every part where its mates and place() rows put it (the kernel has them where they were drawn)."""
    placements = (assembly or {}).get("placements") or {}
    if not mesh.get("parts") or not placements:
        return mesh
    positions = np.array(mesh["positions"], float).reshape(-1, 3)
    indices, edges = np.array(mesh["indices"], int), list(mesh["edges"])
    for part in mesh["parts"]:
        m = placements.get(part["name"])
        if not m:
            continue
        m = np.array(m, float).reshape(4, 4)
        first, count = part["faces"]
        mine = np.unique(np.concatenate([indices[a:a + n] for a, n in mesh["faces"][first:first + count]] or [np.array([], int)]))
        positions[mine] = positions[mine] @ m[:3, :3].T + m[:3, 3]
        first, count = part["edges"]
        for i in range(first, first + count):
            points = np.array(edges[i]["points"], float).reshape(-1, 3)
            edges[i] = {**edges[i], "points": (points @ m[:3, :3].T + m[:3, 3]).ravel()}
    return {**mesh, "positions": positions.ravel(), "edges": edges}


def draw(mesh, colors, view="iso", width=900, height=700):
    w, h = width * OVERSAMPLE, height * OVERSAMPLE
    axes = _axes(view)
    points = np.array(mesh["positions"], float).reshape(-1, 3) @ axes.T
    triangles = np.array(mesh["indices"], int).reshape(-1, 3)
    lo, hi = points.min(0), points.max(0)
    scale = 0.88 * min(w / max(hi[0] - lo[0], 1e-6), h / max(hi[1] - lo[1], 1e-6))
    middle = (lo + hi) / 2

    def screen(p):
        return np.stack([w / 2 + (p[:, 0] - middle[0]) * scale, h / 2 - (p[:, 1] - middle[1]) * scale, p[:, 2]], 1)

    base = np.zeros((len(triangles), 3))
    parts = mesh.get("parts") or [{"name": None, "faces": [0, len(mesh["faces"])]}]
    for i, part in enumerate(parts):
        rgb = ImageColor.getrgb(colors.get(part["name"]) or PALETTE[i % len(PALETTE)])[:3]
        first, count = part["faces"]
        for start, length in mesh["faces"][first:first + count]:
            base[start // 3:(start + length) // 3] = rgb
    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(normals, axis=1)
    keep = size > 1e-12
    normals[keep] /= size[keep, None]
    light = np.array([-0.35, 0.55, 0.76])
    shade = 0.45 + 0.55 * np.clip(normals @ light, 0, 1)

    image = np.empty((h, w, 3))
    image[:] = BACKGROUND
    depth = np.full((h, w), -np.inf)
    flat = screen(points)[triangles]
    for i in np.flatnonzero(keep & (normals[:, 2] > 0)):
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = flat[i]
        area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
        if abs(area) < 1e-9:
            continue
        x0, x1 = max(int(min(ax, bx, cx)), 0), min(int(max(ax, bx, cx)) + 2, w)
        y0, y1 = max(int(min(ay, by, cy)), 0), min(int(max(ay, by, cy)) + 2, h)
        x, y = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        b = ((x - ax) * (cy - ay) - (cx - ax) * (y - ay)) / area
        c = ((bx - ax) * (y - ay) - (x - ax) * (by - ay)) / area
        z = az + b * (bz - az) + c * (cz - az)
        hit = (b >= -1e-6) & (c >= -1e-6) & (b + c <= 1 + 1e-6) & (z > depth[y0:y1, x0:x1])
        depth[y0:y1, x0:x1][hit] = z[hit]
        image[y0:y1, x0:x1][hit] = base[i] * shade[i]

    slack = np.linalg.norm(hi - lo) * 0.004 + 1.5 / scale  # an edge lies on its faces: a little in front still counts
    for edge in mesh["edges"]:
        line = screen(np.array(edge["points"], float).reshape(-1, 3) @ axes.T)
        for p, q in zip(line[:-1], line[1:]):
            n = int(max(abs(q[0] - p[0]), abs(q[1] - p[1]))) + 2
            at = p + (q - p) * np.linspace(0, 1, n)[:, None]
            for dx, dy in ((0, 0), (1, 0), (0, 1)):
                x, y = at[:, 0].astype(int) + dx, at[:, 1].astype(int) + dy
                ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
                x, y, z = x[ok], y[ok], at[ok, 2]
                seen = z >= depth[y, x] - slack
                image[y[seen], x[seen]] = EDGE
    return Image.fromarray(image.astype(np.uint8)).resize((width, height), Image.LANCZOS)


def sheet(mesh, colors, width=1500, height=900):
    """Six views in one picture, each with its name."""
    w, h = width // 3, height // 2
    out = Image.new("RGB", (width, height), BACKGROUND)
    pen = ImageDraw.Draw(out)
    for i, view in enumerate(SHEET):
        x, y = i % 3 * w, i // 3 * h
        out.paste(draw(mesh, colors, view, w, h), (x, y))
        pen.rectangle([x, y, x + w, y + h], outline=(205, 208, 214))
        pen.text((x + 10, y + 8), view, fill=(60, 64, 72))
    return out

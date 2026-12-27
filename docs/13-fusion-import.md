# CAAD — Importing Fusion designs

**Date:** 2026-12-26
**Status:** First version built (this fork): `caad import` and the **Import** button, with the PC service
**Part of:** [04 — Roadmap](04-roadmap.md); builds on [05 — Feature model](05-feature-model.md), [06 — Sketches](06-sketches.md) and [08 — Parts and mates](08-parts-and-mates.md)

## Problem

A STEP file from Fusion is only the finished shape. The timeline (sketches, dimensions, parameters, features) is in `.f3d` files, and in `.f3z` files, which hold several. Autodesk doesn't document the format. We want the timeline as a normal CAAD design: code you'd have written, editable in the page.

## How

1. **[cadmpeg](https://github.com/cadmpeg/cadmpeg)** (a separate program, Apache-2.0) decodes the file to JSON: timeline, sketches with constraints, parameters with formulas, chosen regions, edges and bodies, and the finished bodies as STEP. It is pinned by version and checksum (`service/cadmpeg.sh`) and runs without network, seeing only the file.
2. **`service/fusion_import.py`** writes the timeline step by step and builds after each one, because selectors, projected edges and target bodies only make sense on the model as it is at that step.
3. **The finished parts are compared with Fusion's bodies**: volume, area, bounding box and overlap. OpenCascade can measure a lofted face that came through STEP wrongly (by 1%), so bodies that nearly agree are measured again from a fine mesh. The report names every step that didn't come across. Nothing is guessed silently.

## How Fusion maps to CAAD

| Fusion | CAAD |
| :-- | :-- |
| User parameter | A parameter at the top; formulas keep their names |
| Dimension with its own number | The number in the sketch |
| Sketch | `BuildSketch` + `Constrained`, on its base plane, or moved with what it was drawn on (below) |
| Projected edge | The earlier sketch's curve it comes from (`c.trace`), or a line between crossings of those; else `c.project(<edge>)` when a robust selector finds that edge; else a fixed line |
| Circular sketch pattern | `c.circular_pattern(...)` |
| Extrude of chosen regions | `extrude(regions(sk, [curves around it], ...))`; one per part it changes |
| Two-sided extrude | The sketch moved to where it starts. The second side is measured the other way, so −5 starts 5 mm along |
| Body | A part of its own, under Fusion's name |
| Construction plane at an offset | The sketches on it are on `<what it is offset from>.offset(<its formula>)`; other construction planes, axes and points only give positions |
| Split body | The new body starts as a copy; each copy is cut: `plane_through` a sketch line, a main plane, or the plane of a flat face |
| Revolve | `revolve(<regions>, axis=…)`: about Z, X, Y, a line of a sketch (`axis(sk, line)`), else a fixed axis. Symmetric or two-sided: the sketch turned to where it starts (`.rotate(axis, -60)`) |
| Pattern of steps | The step gets a name, `cut1 = extrude(…)`, and is repeated: `linear_pattern(cut1, …)`, `circular_pattern(cut1, …)`. A total distance becomes a spacing |
| Pattern of bodies | A part for each copy; its place keeps the formula, the number of parts doesn't |
| Mirror | Of steps: `mirror(cut1, about=…)`. Of a body: into the same part, or a part of its own |
| Combine | `add(<tool>.part, mode=…)` in the target; a tool that Fusion uses up is a `Mode.PRIVATE` part (docs/08) |
| Copy a body | A part of its own that starts with `add(<the other>.part)` |
| Move a body | `add(<part>.part.moved(Location(...)), mode=Mode.REPLACE)` |
| Remove a body | The part becomes `Mode.PRIVATE`: there for its steps, not in the result |
| Cut drawn in one component, through a body of another | The cut, moved to where that body was at the time |
| Fillet, chamfer | The same feature; its edges by the sketch curves that made them (`edges_of(plate, sk1, circle1)`), else by position. Two sizes, or a size and an angle: the file doesn't say which side the first is on, so the side that gives the finished corners is taken |
| Shell | `shell(<open faces>, thickness=…)`, inwards or outwards |
| Hole | CAAD's hole at `points()` of its sketch; plain, counterbore, countersink, and pointed when blind (`drilled_hole`). Placed without a sketch: a sketch of its own with the positions as numbers |
| Loft between sketch areas and faces | `loft([<regions>, …])`, from outline to outline: Fusion ignores holes in a section |
| Sphere, box, cylinder, torus | `add(<where> * Sphere(r, mode=Mode.PRIVATE))`: placed by number |
| Thin extrude | `extrude(wall(<regions>, thickness), …)` |
| Extrude of a face, tapered, symmetric, or from or to a parallel face or plane | `extrude(<face>, …)`, `taper=`, `both=True`, and fixed lengths (reported) |
| Base feature: bodies without a timeline (a bought part) | A STEP file in `imports/` and one part that inserts it, up to 45 MB |
| Component made inside the design | Its bodies are parts, put where the assembly has it. Used more than once: a part for each |
| Linked design | A design of its own, inserted. From the `.f3z`, or from files given with it, found by Fusion's name |
| Revolute, rigid and slider joint | `revolute()`, `fastened()`, `slider()` between a round edge or a flat or round face of each side (below) |

A sketch constraint is kept only when the decoded drawing satisfies it and the solver finds no conflict. Dimensions go first, so when two say the same the size stays. A redundant one is left out.

Which bodies a step made, and which one a combine used up, comes from the bodies the file keeps after every step. So does which face a step uses (`Past`): a pick gives only the face's plane and an id, the id leads to its outline and its body as they were then, and that tells it from other faces at the same height.

A fillet, chamfer or shell is built in another process first (`service/tryout.py`): on some shapes OpenCascade crashes or never comes back. Then the step is reported as missing.

## Following size changes

The decoder gives where a sketch's plane and projected lines are, not what they were attached to, so the importer works it out from where they are. In this order, since the first holds best when sizes change:

1. **What an earlier sketch draws there.** A plane is moved onto the wall a sketch line makes (`plane_on(Plane.YZ, sk1, line8)`), a projected line is that sketch's line, or runs between crossings of them. Drawn lines go before construction lines, earlier sketches before later ones.
2. **What the model has there**: a face (`plane_on(Plane.YZ, <face>)`) or an edge, when a selector finds it by more than its number in a list. Edges are read with `sort_ends=True`: their direction isn't stable.
3. **The position as a number**, reported as fixed.

Two things that only happen to be in the same place can't be told apart, so check a design after a big change. Lines Fusion has fixed stay fixed, and what its sketches leave free doesn't move by itself.

## Joints

A mate in CAAD is between geometry of two parts; a Fusion joint is between two frames. The importer looks for an edge or face of each part on the joint's axis, nearest to its frames, and works out the angle and offset that leave both parts where Fusion has them. The rest of an inserted component is fastened to the part that is joined. All joints are written last, then the kernel's positions are compared with Fusion's: when they differ, no joint is kept. A part without a joint, or whose joint can't be written, is placed by number and doesn't follow. CAAD's mates are a tree, so a joint that closes a loop is left out.

## What the decoder doesn't say

- **Which body is which.** cadmpeg lists bodies product by product and writes them to the STEP file in another order. The importer follows the STEP file's own product structure, and stops when a name doesn't agree.
- **Which area of a sketch an extrude used**, at times. Then the areas that fit the finished part are taken, and the report says so.

- **Which bodies are left.** The file keeps some that a step used up or removed. The timeline tells most of them; other hidden bodies that no step here made aren't brought in, and the report counts them.
- **Where a component was before it was moved**, unless the position was captured or is one the file still has. A cut made there is then reported as missing.

## What isn't built

- A suppressed step, or one after the timeline marker: reported, not built, as in Fusion.
- A cut in a body without a timeline (a base feature) that its STEP file has already.
- A body whose steps didn't come across: its finished shape comes in as a STEP file, and the report says so. Steps that come later don't apply to it, since it has them already.

## Not yet

- Steps: offset faces; cut and paste; patterns along a path, of faces, or of fillets and other patterns; surfaces; sweep, pipe, thread; lofts with guides, or that keep a direction at an end, start at a point or an edge, or close on themselves; extrudes from a face; derived designs; cylindrical, ball, planar and pin-slot joints, and joint limits. Each is reported as missing, and later steps that need it may be too.
- Edges for fillets and chamfers that no sketch curve made (where two features meet), and projected edges no sketch draws, are found by position (the highest, the shortest), so a big change of size can pick others.
- Holes: threads, slots, "to" a face, and the pointed bottom of a blind counterbore or countersink. Shells: walls both ways or of several thicknesses, open faces that aren't flat.
- A line that joins two holes of an area leaves a slit of no width; the report calls such a part different.
- Splines and text in sketches; the distance between concentric arcs.
- Import from the page (Files). Now it is a command, for the person or their agent.

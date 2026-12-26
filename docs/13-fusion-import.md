# CAAD — Importing Fusion designs

**Date:** 2026-12-26
**Status:** First version built (this fork): `caad import`, for the PC service
**Part of:** [04 — Roadmap](04-roadmap.md); builds on [05 — Feature model](05-feature-model.md), [06 — Sketches](06-sketches.md) and [08 — Parts and mates](08-parts-and-mates.md)

## Problem

A STEP file from Fusion is only the finished shape. The timeline (sketches, dimensions, parameters, features) is in `.f3d` files, and in `.f3z` files, which hold several. Autodesk doesn't document the format. We want the timeline as a normal CAAD design: code you'd have written, editable in the page.

## How

1. **[cadmpeg](https://github.com/cadmpeg/cadmpeg)** (a separate program, Apache-2.0) decodes the file to JSON: timeline, sketches with constraints, parameters with formulas, chosen regions, edges and bodies, and the finished bodies as STEP. It is pinned by version and checksum (`service/cadmpeg.sh`) and runs without network, seeing only the file.
2. **`service/fusion_import.py`** writes the timeline step by step and builds after each one, because selectors, projected edges and target bodies only make sense on the model as it is at that step.
3. **The finished parts are compared with Fusion's bodies**: volume, bounding box and overlap. The report names every step that didn't come across. Nothing is guessed silently.

## How Fusion maps to CAAD

| Fusion | CAAD |
| :-- | :-- |
| User parameter | A parameter at the top; formulas keep their names |
| Dimension with its own number | The number in the sketch |
| Sketch | `BuildSketch` + `Constrained`, at a fixed plane |
| Projected edge | `c.project(<edge>)` when a robust selector finds that edge in the model, else a fixed line |
| Circular sketch pattern | `c.circular_pattern(...)` |
| Extrude of chosen regions | `extrude(regions(sk, points...))`; one per part it changes |
| Two-sided extrude | The sketch moved to where it starts. The second side is measured the other way, so −5 starts 5 mm along |
| Body | A part of its own, under Fusion's name |
| Split body | The new body starts as a copy; each copy is cut (`plane_through` a sketch line) |
| Mirror into the same body, fillet, chamfer | The same feature |
| Linked design | A design of its own, inserted; its revolute joint a `revolute()` mate, checked against Fusion's position |

A sketch constraint is kept only when the decoded drawing satisfies it and the solver finds no conflict. Dimensions go first, so when two say the same the size stays. A redundant one is left out.

## Not yet

- Steps: shell, hole, revolve, patterns of features or bodies, combine, sweep, loft, thread, taper, thin and surface extrudes, extrudes to or from a face, joints other than revolute. Each is reported as missing, and later steps that need it may be too.
- Sketches don't follow the face they were drawn on: the decoder gives the plane's position, not what it was attached to.
- `regions()` finds a region by a point, so a big change of size can leave the point outside its region.
- Splines and text in sketches; the distance between concentric arcs.
- Import from the page (Files). Now it is a command, for the person or their agent.

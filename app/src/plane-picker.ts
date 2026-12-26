// Choosing what to sketch on, in the view (docs/09): the origin's planes and the part's plane features as see-through
// squares with their names (the origin's side by side, with its axes), and the part's flat faces. A face under the pointer comes before the planes, which reach
// out past the part, so both can be clicked; a plane's name can always be clicked.
import * as THREE from "three";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
import { token } from "./theme";
import type { Pick, PointerTool, Viewer } from "./viewer";

export type PlaneChoice = { expr: string; label: string; /** Its corners: -x-y, +x-y, +x+y, -x+y. */ corners: THREE.Vector3[] };

/** The origin's planes: each from just beside the origin to `size` along its two axes, so they stand side by side
 * without cutting through each other. */
export function originPlanes(size: THREE.Vector3): PlaneChoice[] {
  type Axis = "x" | "y" | "z";
  const gap = GAP * Math.min(size.x, size.y, size.z);
  const square = (x: Axis, y: Axis) => [[0, 0], [1, 0], [1, 1], [0, 1]].map(([a, b]) => {
    const p = new THREE.Vector3();
    p[x] = a ? size[x] : gap;
    p[y] = b ? size[y] : gap;
    return p;
  });
  return [
    { expr: "Plane.XY", label: "Top (XY)", corners: square("x", "y") },
    { expr: "Plane.XZ", label: "Front (XZ)", corners: square("x", "z") },
    { expr: "Plane.YZ", label: "Right (YZ)", corners: square("y", "z") },
  ];
}
const GAP = 0.1; // of the smallest side

/** A round dot for a point (three.js draws them square). */
function disc(): THREE.Texture {
  const c = document.createElement("canvas");
  c.width = c.height = 32;
  const g = c.getContext("2d")!;
  g.fillStyle = "#fff";
  g.beginPath();
  g.arc(16, 16, 15, 0, 2 * Math.PI);
  g.fill();
  return new THREE.CanvasTexture(c);
}

export class PlanePicker implements PointerTool {
  private group = new THREE.Group();
  private fills: THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>[] = [];
  private outlines: THREE.LineSegments<THREE.BufferGeometry, THREE.LineBasicMaterial>[] = [];
  private el = document.createElement("div");
  private buttons: HTMLButtonElement[] = [];
  private marks: (LineSegments2 | THREE.Points<THREE.BufferGeometry, THREE.PointsMaterial>)[] = [];
  private hovered = -1;
  private stop: () => void;

  constructor(private viewer: Viewer, private planes: PlaneChoice[], size: THREE.Vector3, private choose: (choice: PlaneChoice | Pick) => void) {
    this.axes(size);
    this.el.className = "plane-labels";
    planes.forEach((p, i) => {
      const [a, b, c, d] = p.corners;
      const fill = new THREE.Mesh(new THREE.BufferGeometry().setFromPoints([a, b, c, a, c, d]),
        new THREE.MeshBasicMaterial({ color: token(p.expr.startsWith("Plane.") ? "--muted" : "--plane"), transparent: true, side: THREE.DoubleSide, depthWrite: false }));
      const outline = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints([a, b, b, c, c, d, d, a]), new THREE.LineBasicMaterial({ color: token(p.expr.startsWith("Plane.") ? "--muted" : "--plane"), transparent: true }));
      fill.renderOrder = 7;
      outline.renderOrder = 8;
      fill.userData.plane = i;
      this.fills.push(fill);
      this.outlines.push(outline);
      this.group.add(fill, outline);
      const button = document.createElement("button");
      button.textContent = p.label;
      button.dataset.plane = p.expr;
      button.title = `Sketch on ${p.label}`;
      button.onmouseenter = () => this.hover(i, null);
      button.onmouseleave = () => this.hover(-1, null);
      button.onclick = () => this.choose(p);
      this.buttons.push(button);
      this.el.append(button);
    });
    viewer.canvas.after(this.el);
    this.stop = viewer.onView(() => this.place());
    viewer.overlays.add(this.group);
    this.paint();
    this.place();
  }

  /** The origin: a dot, and X, Y and Z along the planes' sides. */
  private axes(size: THREE.Vector3) {
    for (const [axis, color] of [["x", "--axis-x"], ["y", "--axis-y"], ["z", "--axis-z"]] as const) {
      const end = new THREE.Vector3();
      end[axis] = size[axis];
      const line = new LineSegments2(new LineSegmentsGeometry().setPositions([0, 0, 0, ...end.toArray()]), this.viewer.lineMaterial({ color: token(color), linewidth: 2.5 }));
      line.renderOrder = 8;
      this.marks.push(line);
    }
    const dot = new THREE.Points(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3()]), new THREE.PointsMaterial({ color: token("--text"), size: 11, sizeAttenuation: false, map: disc(), transparent: true, depthTest: false }));
    dot.renderOrder = 9;
    this.marks.push(dot);
    this.group.add(...this.marks);
  }

  /** Each name just inside the corner of its plane that is highest on the screen (another one when that is taken). */
  private place() {
    const taken: { x: number; y: number }[] = [];
    this.planes.forEach((p, i) => {
      const mid = p.corners[0].clone().add(p.corners[2]).multiplyScalar(0.5);
      const spots = p.corners.map((c) => this.viewer.toScreen(c.clone().lerp(mid, 0.16))).sort((a, b) => a.y - b.y);
      const at = spots.find((s) => taken.every((t) => Math.abs(t.x - s.x) > 90 || Math.abs(t.y - s.y) > 28)) ?? spots[0];
      taken.push(at);
      this.buttons[i].style.transform = `translate(${at.x}px, ${at.y}px) translate(-50%, -50%)`;
    });
  }

  private paint() {
    this.fills.forEach((f, i) => {
      const on = i === this.hovered;
      const color = token(on ? "--accent" : this.planes[i].expr.startsWith("Plane.") ? "--muted" : "--plane");
      f.material.color.set(color);
      this.outlines[i].material.color.set(color);
      f.material.opacity = on ? 0.4 : 0.28;
      this.outlines[i].material.opacity = on ? 1 : 0.8;
      this.buttons[i].classList.toggle("on", on);
    });
    this.viewer.render();
  }

  private hover(plane: number, face: Pick | null) {
    this.viewer.hoverPick(face);
    this.viewer.canvas.style.cursor = plane >= 0 || face ? "pointer" : "";
    if (plane === this.hovered) return;
    this.hovered = plane;
    this.paint();
  }

  private hit(ev: PointerEvent): { plane: number; face: Pick | null } {
    const face = this.viewer.pickFace(ev);
    if (face?.type === "PLANE") return { plane: -1, face };
    const h = this.viewer.raycast(ev, this.fills)[0];
    return { plane: h ? (h.object.userData.plane as number) : -1, face: null };
  }

  move(ev: PointerEvent) { const h = this.hit(ev); this.hover(h.plane, h.face); }

  click(ev: PointerEvent) {
    const h = this.hit(ev);
    if (h.face) this.choose(h.face);
    else if (h.plane >= 0) this.choose(this.planes[h.plane]);
  }

  dispose() {
    this.stop();
    this.el.remove();
    this.viewer.overlays.remove(this.group);
    for (const o of [...this.fills, ...this.outlines, ...this.marks]) {
      if (o instanceof THREE.Points) o.material.map?.dispose();
      o.geometry.dispose();
      o.material.dispose();
    }
    this.viewer.hoverPick(null);
    this.viewer.canvas.style.cursor = "";
    this.viewer.render();
  }
}

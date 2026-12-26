// The handles that move a part the ways its mate leaves free (docs/08, Dragging). They are fixed to the model, not to
// the camera, and share one look: a line or arc over the way the part can go, with a mark where a range stops it (thin
// where nothing does), a shaded area from 0 to where the part is, and a round grip just outside the part, its value
// next to it. Only the grip moves the part: a drag anywhere else turns the view.
import * as THREE from "three";
import { LineSegments2 } from "three/examples/jsm/lines/LineSegments2.js";
import { LineSegmentsGeometry } from "three/examples/jsm/lines/LineSegmentsGeometry.js";
import { token } from "./theme";
import type { FeatureGrip } from "./kernel";
import type { Viewer } from "./viewer";

type Range = [number, number] | null;
export type HandleSpec = {
  /** The part that moves: the grip sits just outside it. */
  part: string;
  /** The values the handle changes, as they are now. */
  values: number[];
  /** Shown when the pointer rests on a grip. */
  title: string;
  drag: (values: number[]) => void;
  /** Released after a drag (perhaps back where it started). */
  end: (values: number[]) => void;
};

const svg = (d: string) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`;
const TWO_WAYS = svg("M4 12h16M8 8l-4 4 4 4M16 8l4 4-4 4");
const ONE_WAY = svg("M4 12h15M12 5l7 7-7 7");
const FOUR_WAYS = svg("M3 12h18M12 3v18M6 9l-3 3 3 3M18 9l3 3-3 3M9 6l3-3 3 3M9 18l3 3 3-3");
const rad = THREE.MathUtils.degToRad;
const clamp = (v: number, r: Range) => (r ? Math.min(Math.max(v, r[0]), r[1]) : v);
const atEnd = (v: number, r: Range) => (r && v >= r[1] ? " · max" : r && v <= r[0] ? " · min" : "");

/** How far along `dir` from `anchor` the point nearest a pointer's ray is; null when looking straight along it. */
function alongRay(ray: THREE.Ray, anchor: THREE.Vector3, dir: THREE.Vector3): number | null {
  const w = anchor.clone().sub(ray.origin), b = dir.dot(ray.direction), s = 1 - b * b;
  return s < 0.01 ? null : (b * ray.direction.dot(w) - dir.dot(w)) / s;
}

/** The step a drag goes in at a place: round values, finer when zoomed in. */
function roundStep(viewer: Viewer, at: THREE.Vector3): number {
  const px = 2 * viewer.pixelSize(at);
  return [0.01, 0.1, 0.5, 1, 5, 10, 50].find((s) => s >= px) ?? 100;
}

type Drawn = THREE.Mesh | LineSegments2;
/** Where a grip is, the direction its arrows point (null: every way) and its label. */
type Spot = { at: THREE.Vector3; along: THREE.Vector3 | null; text: string };

export abstract class Handle {
  protected at: number[]; // the values shown
  protected dragging = false;
  /** A grip is held down: the handle must stay. */
  held = false;
  /** Grips past the view's edge stay just inside it, so they can always be dragged. */
  protected keepInView = false;
  private group = new THREE.Group();
  private moving: Drawn[] = []; // drawn again when the values change
  private el = document.createElement("div"); // clips the grips to the view
  private grips: { button: HTMLButtonElement; label: HTMLSpanElement }[] = [];
  private stop: () => void = () => {};

  constructor(protected viewer: Viewer, protected spec: HandleSpec) { this.at = [...spec.values]; }

  /** What stays while dragging. */
  protected abstract drawFixed(): void;
  /** What follows the values. */
  protected abstract drawMoving(): Drawn[];
  protected abstract spot(grip: number): Spot;
  /** A grip is pressed: the values for where the pointer goes next (null: can't tell from here). */
  protected abstract press(grip: number, ev: PointerEvent): (ev: PointerEvent) => number[] | null;

  /** Called by each handle's constructor, when it is ready to draw. */
  protected start(icons: string[]) {
    this.el.className = "handle";
    icons.forEach((icon, i) => {
      const button = document.createElement("button"), label = document.createElement("span");
      button.className = "grip";
      button.title = this.spec.title;
      button.setAttribute("aria-label", this.spec.title);
      button.tabIndex = -1; // dragged with the pointer; the values are typed in the mate's dialog
      button.innerHTML = icon;
      label.className = "label";
      this.el.append(label, button);
      this.grips.push({ button, label });
      this.bind(button, i);
    });
    this.viewer.canvas.after(this.el);
    this.viewer.overlays.add(this.group);
    this.stop = this.viewer.onView(() => this.place());
    this.drawFixed();
    this.show(this.at);
  }

  dispose() {
    this.stop();
    this.el.remove();
    this.viewer.overlays.remove(this.group);
    this.clear(this.group.children as Drawn[]);
    this.viewer.render();
  }

  private clear(objects: Drawn[]) {
    for (const o of [...objects]) { this.group.remove(o); o.geometry.dispose(); (o.material as THREE.Material).dispose(); }
  }

  private show(values: number[]) {
    this.at = values;
    this.clear(this.moving);
    this.moving = this.drawMoving();
    this.place();
    this.viewer.render();
  }

  /** Put the grips where they are on the screen, their arrows along the way they go. */
  private place() {
    this.grips.forEach(({ button, label }, i) => {
      const { at, along, text } = this.spot(i);
      const p = this.viewer.toScreen(at), { clientWidth: w, clientHeight: h } = this.viewer.canvas;
      if (this.keepInView) { p.x = Math.min(Math.max(p.x, 22), w - 22); p.y = Math.min(Math.max(p.y, 22), h - 22); }
      let turn = 0;
      if (along) {
        const step = along.clone().setLength(20 * this.viewer.pixelSize(at));
        const a = this.viewer.toScreen(at.clone().sub(step)), b = this.viewer.toScreen(at.clone().add(step));
        turn = Math.atan2(b.y - a.y, b.x - a.x);
      }
      button.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, -50%) rotate(${turn}rad)`;
      label.textContent = text;
      const left = this.keepInView && p.x + 26 + label.offsetWidth > w; // no room on its right
      label.style.transform = left ? `translate(${p.x - 22}px, ${p.y}px) translate(-100%, -50%)` : `translate(${p.x + 22}px, ${p.y}px) translate(0, -50%)`;
    });
  }

  /** A line through points (world): solid where it is in front, faint where a part hides it. */
  protected line(points: THREE.Vector3[], width: number): Drawn[] {
    const pos = points.slice(1).flatMap((p, i) => [...points[i].toArray(), ...p.toArray()]);
    return [true, false].map((depthTest) => {
      const material = this.viewer.lineMaterial({ color: token("--accent"), linewidth: width, depthTest, transparent: true, opacity: depthTest ? 1 : 0.3, depthWrite: false });
      const line = new LineSegments2(new LineSegmentsGeometry().setPositions(pos), material);
      line.renderOrder = depthTest ? 11 : 10;
      this.group.add(line);
      return line;
    });
  }

  /** A shaded area: a fan from the first point over the others. */
  protected area(points: THREE.Vector3[]): Drawn[] {
    const fan = points.slice(2).flatMap((p, i) => [points[0], points[i + 1], p]);
    const material = new THREE.MeshBasicMaterial({ color: token("--accent"), transparent: true, opacity: 0.18, side: THREE.DoubleSide, depthTest: false, depthWrite: false });
    const mesh = new THREE.Mesh(new THREE.BufferGeometry().setFromPoints(fan), material);
    mesh.renderOrder = 9;
    this.group.add(mesh);
    return [mesh];
  }

  private bind(button: HTMLButtonElement, grip: number) {
    let move: ((ev: PointerEvent) => number[] | null) | null = null;
    button.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault(); // the focus stays in an open dialog
      move = this.press(grip, ev);
      this.held = true;
      button.setPointerCapture(ev.pointerId);
      button.classList.add("dragging");
    });
    button.addEventListener("pointermove", (ev) => {
      const v = move?.(ev);
      if (!v || v.every((x, i) => x === this.at[i])) return;
      this.dragging = true;
      this.show(v);
      this.spec.drag(v);
    });
    const release = (cancelled: boolean) => {
      if (!move) return;
      move = null;
      this.held = false;
      button.classList.remove("dragging");
      const moved = this.dragging;
      this.dragging = false;
      this.show(cancelled ? [...this.spec.values] : this.at);
      if (moved) this.spec.end(this.at);
    };
    button.addEventListener("pointerup", () => release(false));
    button.addEventListener("pointercancel", () => release(true));
  }
}

/** Turns a part about the Z of `frame` (world): a Revolute mate. `sign` -1: a growing angle turns it about -Z. */
export class TurnHandle extends Handle {
  private radius: number;
  private from: number; // the direction of the part's middle about Z, in radians, at the angle it starts with
  private box: THREE.Box3;
  private z: number; // where along the axis the arc is

  constructor(viewer: Viewer, spec: HandleSpec, private frame: THREE.Matrix4, private sign: number, private range: Range) {
    super(viewer, spec);
    const { box, radius } = viewer.partIn(spec.part, frame);
    const c = box.getCenter(new THREE.Vector3());
    this.box = box;
    this.radius = radius * 1.12 || 10;
    this.from = Math.hypot(c.x, c.y) > 1e-3 * radius ? Math.atan2(c.y, c.x) : 0; // its middle on the axis: any way
    this.z = c.z;
    this.start([TWO_WAYS]);
  }

  /** The point of the arc at an angle of the mate (`k`: that much of the radius). */
  private point(value: number, k = 1) {
    const a = this.from + rad(this.sign * (value - this.spec.values[0]));
    return new THREE.Vector3(k * this.radius * Math.cos(a), k * this.radius * Math.sin(a), this.z).applyMatrix4(this.frame);
  }

  private onAxis(z: number) { return new THREE.Vector3(0, 0, z).applyMatrix4(this.frame); }

  private arc(from: number, to: number) {
    const n = Math.max(2, Math.ceil(Math.abs(to - from) / 3));
    return Array.from({ length: n + 1 }, (_, i) => this.point(from + ((to - from) * i) / n));
  }

  protected drawFixed() {
    const { min, max } = this.box, over = 0.15 * (max.z - min.z);
    this.line([this.onAxis(min.z - over), this.onAxis(max.z + over)], 2); // the axis
    const r = this.range && this.range[1] - this.range[0] < 360 ? this.range : null;
    this.line(r ? this.arc(...r) : this.arc(0, 360), r ? 2.5 : 1);
    for (const end of r ?? []) this.line([this.point(end, 0.94), this.point(end, 1.06)], 3);
  }

  protected drawMoving() {
    const [v] = this.at;
    return [...this.line([this.onAxis(this.z), this.point(v)], 1.5), ...this.area([this.onAxis(this.z), ...this.arc(v - (v % 360), v)])];
  }

  protected spot(): Spot {
    const [v] = this.at;
    return { at: this.point(v), along: this.point(v + 1).sub(this.point(v - 1)), text: `${+v.toFixed(1)}°${atEnd(v, this.range)}` };
  }

  protected press(_: number, down: PointerEvent) {
    const p = this.viewer.toScreen(this.point(this.at[0]));
    return (ev: PointerEvent) => [this.nearest(p.x + ev.clientX - down.clientX, p.y + ev.clientY - down.clientY)];
  }

  /** The angle whose point of the arc is nearest a place on the screen, searched from the angle shown: the grip
   * follows the pointer round the arc from every side, also when the arc is seen nearly edge-on. Whole degrees, or
   * where the range stops it. */
  private nearest(x: number, y: number): number {
    let best = nearestOn(this.viewer, (v) => this.point(v), this.at[0], this.range, x, y);
    if (best === this.at[0]) return best; // not a whole degree yet: a typed 22.5 stays
    best = clamp(Math.round(best), this.range);
    return this.range || Math.abs(best) <= 360 ? best : best % 360;
  }
}

/** A direction a part slides in (world, unit length, the way its value grows), by the value with the same index. */
export type Way = { dir: THREE.Vector3; range: Range; name?: string };

/**
 * Slides a part: along one way (a Slider mate), in a plane with one grip for both its ways (a Planar mate; `out` is
 * the side of the part the grip is on), or along three ways with a grip each (a part without a mate).
 */
export class SlideHandle extends Handle {
  private anchors: THREE.Vector3[]; // each grip at the values it starts with
  private size: number; // the part's, for the lengths of lines

  constructor(viewer: Viewer, spec: HandleSpec, private ways: Way[], private out?: THREE.Vector3) {
    super(viewer, spec);
    const { box } = viewer.partIn(spec.part, new THREE.Matrix4());
    const middle = box.getCenter(new THREE.Vector3());
    this.size = box.getSize(new THREE.Vector3()).length() || 10;
    const outside = (dir: THREE.Vector3, gap: number) => {
      const z = dir.clone().normalize();
      const x = new THREE.Vector3(...(Math.abs(z.x) < 0.9 ? [1, 0, 0] : [0, 1, 0]) as [number, number, number]).cross(z).normalize();
      const frame = new THREE.Matrix4().makeBasis(x, z.clone().cross(x), z).setPosition(middle);
      return middle.clone().addScaledVector(z, viewer.partIn(spec.part, frame).box.max.z + gap * this.size);
    };
    this.anchors = out ? [outside(out, 0)] : ways.map((w) => outside(w.dir, 0.12));
    this.start(out ? [FOUR_WAYS] : ways.map(() => TWO_WAYS));
  }

  /** Where a grip is at some values. */
  private point(grip: number, values: number[]) {
    const p = this.anchors[grip].clone();
    this.ways.forEach((w, i) => p.addScaledVector(w.dir, values[i] - this.spec.values[i]));
    return p;
  }

  /** The values now, with way `i` at `v`. */
  private with(i: number, v: number) { return this.at.map((x, k) => (k === i ? v : x)); }

  protected drawFixed() {
    const [x, y] = this.ways.map((w) => w.range);
    if (this.out && x && y) { // the area the grip can go over
      const corners = [[x[0], y[0]], [x[1], y[0]], [x[1], y[1]], [x[0], y[1]], [x[0], y[0]]];
      this.line(corners.map((c) => this.point(0, c)), 2.5);
    }
  }

  protected drawMoving() {
    const out: Drawn[] = [];
    const boxed = this.out && this.ways.every((w) => w.range);
    this.ways.forEach((w, i) => {
      const grip = this.out ? 0 : i;
      const here = this.point(grip, this.at);
      const r = w.range;
      if (r) {
        const ends = r.map((v) => this.point(grip, this.with(i, v)));
        out.push(...this.line(ends, boxed ? 1 : 2.5));
        const across = this.out ? this.ways[1 - i].dir : this.across(w.dir);
        if (!boxed) for (const e of ends) out.push(...this.line([-1, 1].map((k) => e.clone().addScaledVector(across, 0.04 * k * this.size)), 3));
      } else {
        const back = this.ways.length === 3 ? 0.4 : 0.8; // three ways: mostly outwards, so they don't cross in the part
        out.push(...this.line([here.clone().addScaledVector(w.dir, -back * this.size), here.clone().addScaledVector(w.dir, 0.4 * this.size)], 1));
      }
      if (!this.out && Math.abs(this.at[i]) > 1e-9) { // from 0 to here: a band along the line
        const zero = this.point(grip, this.with(i, 0)), side = this.across(w.dir).multiplyScalar(0.025 * this.size);
        out.push(...this.area([zero.clone().add(side), here.clone().add(side), here.clone().sub(side), zero.clone().sub(side)]));
      }
    });
    if (this.out) { // from 0, 0 to here
      const [x, y] = this.at;
      out.push(...this.area([[0, 0], [x, 0], [x, y], [0, y]].map((c) => this.point(0, c))));
    }
    return out;
  }

  private across(dir: THREE.Vector3) {
    return new THREE.Vector3(...(Math.abs(dir.z) < 0.9 ? [0, 0, 1] : [1, 0, 0]) as [number, number, number]).cross(dir).normalize();
  }

  protected spot(grip: number): Spot {
    const at = this.point(grip, this.at);
    const mm = (v: number) => `${+v.toFixed(2)}`;
    if (this.out) return { at, along: null, text: this.ways.map((w, i) => `${w.name} ${mm(this.at[i])}${atEnd(this.at[i], w.range).replace(" ·", "")}`).join(" · ") };
    const w = this.ways[grip], v = this.at[grip];
    return { at, along: w.dir, text: w.name && !v ? w.name : `${w.name ? `${w.name} ` : ""}${mm(v)} mm${atEnd(v, w.range)}` };
  }

  protected press(grip: number, down: PointerEvent) {
    const from = [...this.at], anchor = this.point(grip, from);
    const moves = this.out ? [0, 1] : [grip];
    const first = this.pointed(down, anchor, moves);
    const step = roundStep(this.viewer, anchor);
    return (ev: PointerEvent) => {
      const now = this.pointed(ev, anchor, moves);
      if (!first || !now) return null;
      const v = [...from];
      moves.forEach((i, k) => {
        const d = now[k] - first[k];
        if (Math.abs(d) >= step / 2) v[i] = clamp(+(Math.round((from[i] + d) / step) * step).toFixed(2), this.ways[i].range);
      });
      return v;
    };
  }

  /** How far along the ways `moves` from `anchor` the pointer is; null when the view looks straight along the way. */
  private pointed(ev: PointerEvent, anchor: THREE.Vector3, moves: number[]): number[] | null {
    const ray = this.viewer.ray(ev);
    const along = (dir: THREE.Vector3) => alongRay(ray, anchor, dir);
    const dirs = moves.map((i) => this.ways[i].dir);
    if (dirs.length === 1) { const t = along(dirs[0]); return t === null ? null : [t]; }
    const n = dirs[0].clone().cross(dirs[1]);
    let q: THREE.Vector3 | null;
    if (Math.abs(n.dot(ray.direction)) > 0.15) q = ray.intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, anchor), new THREE.Vector3());
    else { // the plane seen edge-on: only sideways
      const u = n.clone().cross(ray.direction).normalize(), t = along(u);
      q = t === null ? null : anchor.clone().addScaledVector(u, t);
    }
    return q && dirs.map((d) => q.clone().sub(anchor).dot(d));
  }
}

/** The gap between an arrow's line and its round grip, in pixels: the grip never covers the edge it starts at. */
const GAP_PX = 24;

/**
 * The arrows for a feature's sizes while its dialog is open (docs/09): a line from where the size starts to where it
 * ends, with a grip to drag past its end; an angle is an arc about its axis. `at`: where the part is shown.
 */
export class FeatureHandle extends Handle {
  constructor(viewer: Viewer, spec: Omit<HandleSpec, "part">, private sizes: FeatureGrip[], private at4: THREE.Matrix4 | null) {
    super(viewer, { ...spec, part: "" });
    this.keepInView = true;
    this.start(sizes.map((s) => ("dir" in s ? ONE_WAY : TWO_WAYS)));
  }

  private world(p: number[]) { const v = new THREE.Vector3(...p); return this.at4 ? v.applyMatrix4(this.at4) : v; }
  private way(d: number[]) { const v = new THREE.Vector3(...d); return this.at4 ? v.transformDirection(this.at4) : v; }

  /** Where size `i` ends at value `v`. */
  private end(i: number, v: number): THREE.Vector3 {
    const s = this.sizes[i];
    if ("dir" in s) return this.world(s.at).addScaledVector(this.way(s.dir), v);
    const o = this.world(s.origin);
    return this.world(s.from).sub(o).applyAxisAngle(this.way(s.axis), rad(v)).add(o);
  }

  protected drawFixed() { /* everything follows the values */ }

  protected drawMoving() {
    return this.sizes.flatMap((s, i) => {
      const v = this.at[i];
      if ("dir" in s) return Math.abs(v) > 1e-6 ? this.line([this.end(i, 0), this.end(i, v)], 3) : [];
      const n = Math.max(2, Math.ceil(Math.abs(v) / 3)), o = this.world(s.origin);
      const arc = Array.from({ length: n + 1 }, (_, k) => this.end(i, (v * k) / n));
      return [...this.line(arc, 3), ...this.area([o, ...arc])];
    });
  }

  protected spot(i: number): Spot {
    const s = this.sizes[i], v = this.at[i], at = this.end(i, v);
    if (!("dir" in s)) return { at, along: this.end(i, v + 1).sub(this.end(i, v - 1)), text: `${+v.toFixed(1)}°` };
    const along = this.way(s.dir).multiplyScalar(v < 0 ? -1 : 1);
    return { at: at.addScaledVector(along, GAP_PX * this.viewer.pixelSize(at)), along, text: `${+v.toFixed(2)} mm` };
  }

  protected press(i: number, down: PointerEvent) {
    const s = this.sizes[i], from = [...this.at];
    const put = (v: number) => from.map((x, k) => (k === i ? v : x));
    if (!("dir" in s)) {
      const p = this.viewer.toScreen(this.end(i, from[i]));
      return (ev: PointerEvent) => {
        const v = Math.round(nearestOn(this.viewer, (a) => this.end(i, a), this.at[i], [1, 360], p.x + ev.clientX - down.clientX, p.y + ev.clientY - down.clientY));
        return put(v);
      };
    }
    const anchor = this.end(i, from[i]), dir = this.way(s.dir), step = roundStep(this.viewer, anchor);
    const first = alongRay(this.viewer.ray(down), anchor, dir);
    return (ev: PointerEvent) => {
      const now = alongRay(this.viewer.ray(ev), anchor, dir);
      if (first === null || now === null) return null;
      if (Math.abs(now - first) < step / 2) return put(from[i]); // not a step yet: a typed 2.35 stays
      let v = +(Math.round((from[i] + now - first) / step) * step).toFixed(2);
      if (!s.signed) v = Math.max(v, step); // a radius or depth stays a size
      else if (!v && s.field !== "offset") v = from[i] < 0 ? -step : step; // nothing to extrude at 0
      return put(v);
    };
  }
}

/** The value whose point is nearest a place on the screen, searched from `from`: the grip follows the pointer round
 * an arc from every side, also when it is seen nearly edge-on. */
function nearestOn(viewer: Viewer, point: (v: number) => THREE.Vector3, from: number, range: Range, x: number, y: number): number {
  const off = (v: number) => { const p = viewer.toScreen(point(v)); return Math.hypot(p.x - x, p.y - y); };
  let best = from, d = off(best);
  for (const step of [10, 1]) {
    for (let n = 0; n < 60; n++) {
      const [v, e] = [best - step, best + step].map((c) => clamp(c, range)).map((c) => [c, off(c)]).sort((p, q) => p[1] - q[1])[0];
      if (e >= d - 1e-6) break;
      best = v; d = e;
    }
  }
  return best;
}

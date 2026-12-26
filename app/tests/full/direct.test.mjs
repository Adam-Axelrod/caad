// Working directly in the view (docs/09): a trackpad's gestures, turning with Z up, clicking a plane or face to sketch
// on, arrows to drag a feature's sizes, the dimension being placed, and a sketch's row menu.
import { after } from "node:test";
import { check } from "../common.mjs";
import { openApp, sleep, steps } from "../ui/env.mjs";

const app = await openApp("direct", { code: false });
after(() => app.close());
const { page } = app;
const step = steps(app);

const code = () => page.evaluate(() => window.caad.editor.text);
const gen = () => page.evaluate(() => window.caad.state.result?.gen ?? 0);
const waitBuild = (g) => page.waitForFunction((x) => (window.caad.state.result?.gen ?? 0) > x && !window.caad.state.result.preview && !window.caad.kernel.buildInflight, { timeout: 60_000 }, g);
const open = async (name, src) => {
  const g = await gen();
  await page.evaluate((p, s) => window.caad.applyCode(p, s), `caad-examples/designs/${name}.py`, src);
  await page.waitForFunction((p, x) => window.caad.state.path === p && (window.caad.state.result?.gen ?? 0) > x && window.caad.state.result.ok && !window.caad.kernel.buildInflight, { timeout: 60_000 }, `caad-examples/designs/${name}.py`, g);
};
const cam = () => page.evaluate(() => {
  const v = window.caad.viewer, off = v.camera.position.clone().sub(v.controls.target), d = off.clone().normalize();
  const right = v.camera.up.clone().cross(d).normalize();
  return { dist: off.length(), dir: d.toArray(), target: v.controls.target.toArray(), roll: Math.abs(right.z), up: v.camera.up.toArray() };
});
const still = () => page.waitForFunction(() => !window.caad.viewer.moving, { timeout: 15_000 });
const screen = (p) => page.evaluate((p) => { const v = window.caad.viewer, s = v.toScreen(new v.camera.position.constructor(...p)), r = v.canvas.getBoundingClientRect(); return [r.left + s.x, r.top + s.y]; }, p);
/** A wheel event as a browser sends it for a trackpad (wheelDelta = -3 × delta) or a mouse (whole notches of 120). */
const wheel = (x, y, o) => page.evaluate((x, y, o) => document.elementFromPoint(x, y).dispatchEvent(new WheelEvent("wheel", { clientX: x, clientY: y, bubbles: true, cancelable: true, ...o })), x, y, o);
const twoFingers = (x, y, dx, dy, ctrlKey = false) => wheel(x, y, { deltaX: dx, deltaY: dy, wheelDeltaX: -3 * dx, wheelDeltaY: -3 * dy, ctrlKey });
const drag = async (from, to, button = "left") => {
  await page.mouse.move(...from);
  await page.mouse.down({ button });
  await page.mouse.move(...to, { steps: 8 });
  await page.mouse.up({ button });
};
const near = (a, b, tol) => a.every((v, i) => Math.abs(v - b[i]) <= tol);
const fieldValue = (name) => page.$eval(`#feature-panel [data-field="${name}"] input`, (i) => i.value);
const previewed = () => page.waitForFunction(() => window.caad.state.result?.preview && !window.caad.kernel.buildInflight && document.querySelector(".handle .grip"), { timeout: 30_000 });
const volume = () => page.evaluate(() => window.caad.state.result.summary.volume);
const grip = async (i = 0) => { const b = await (await page.$$(".handle .grip"))[i].boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2]; };
const ok = async () => { const g = await gen(); await page.click("#feature-panel .primary"); await waitBuild(g); };
const BLOCK = `from build123d import *

with BuildPart() as block:
    Box(40, 20, 10, align=(Align.MIN, Align.MIN, Align.MIN))
`;

step("two fingers pan, a pinch zooms at the pointer, a mouse's wheel zooms", async () => {
  await open("nav", BLOCK);
  await still();
  const corner = [40, 0, 10], a = await screen(corner), c0 = await cam();
  await twoFingers(a[0], a[1], 30, 20);
  const b = await screen(corner), c1 = await cam();
  check(near(b, [a[0] - 30, a[1] - 20], 3) && near(c0.dir, c1.dir, 1e-6), "the part moves with the fingers, the view doesn't turn", { a, b });
  await sleep(300);
  await twoFingers(b[0], b[1], 0, -30, true);
  const c2 = await cam();
  check(c2.dist < 0.8 * c1.dist && near(await screen(corner), b, 2), "pinching out comes closer, what is under the pointer stays there", { before: c1.dist, after: c2.dist, at: await screen(corner), b });
  await sleep(300);
  await wheel(b[0], b[1], { deltaY: 100, wheelDeltaY: -120 });
  const c3 = await cam();
  check(c3.dist > c2.dist && near(await screen(corner), b, 2), "a mouse's wheel zooms", { before: c2.dist, after: c3.dist });
  await sleep(300);
  await page.mouse.move(...b);
  await page.mouse.wheel({ deltaY: 100 });
  await page.waitForFunction((d) => window.caad.viewer.camera.position.distanceTo(window.caad.viewer.controls.target) !== d, { timeout: 5000 }, c3.dist);
});

step("a right drag (two-finger click and drag) turns the view with Z up; a middle drag pans", async () => {
  await page.keyboard.press("f");
  await still();
  const p = await screen([20, 0, 5]), c0 = await cam();
  await drag(p, [p[0] + 200, p[1] - 30], "right");
  const c1 = await cam();
  check(!near(c0.dir, c1.dir, 0.1) && c1.roll < 1e-3 && c1.up[2] > 0, "turned, level", c1);
  check(!(await page.$(".menu")), "no menu after it");
  await drag(p, [p[0], p[1] - 800 + 50], "right");
  const c2 = await cam();
  check(c2.dir[2] < -0.99 && c2.roll < 1e-2 && c2.up[2] >= 0, "a long drag up stops looking straight up", c2);
  await drag(p, [p[0], p[1] + 150], "right");
  const c3 = await cam();
  await drag(p, [p[0] + 50, p[1] + 20], "middle");
  const c4 = await cam();
  check(near(c3.dir, c4.dir, 1e-6) && !near(c3.target, c4.target, 0.1), "the middle button pans", { c3, c4 });
});

step("S shows the origin's planes; a plane, its name or a flat face starts the sketch; Esc cancels", async () => {
  await open("empty", "from build123d import *\n\nwith BuildPart() as thing:\n    pass\n");
  await page.keyboard.press("s");
  await page.waitForSelector(".plane-labels button", { timeout: 5000 });
  await still();
  check((await page.$$eval(".plane-labels button", (b) => b.map((x) => x.textContent))).join() === "Top (XY),Front (XZ),Right (YZ)" && !(await page.$(".menu")), "the three planes, no menu");
  const cross = await page.evaluate(() => { // each plane keeps to its own side of the other two
    const c = window.caad.viewer.tool.planes.map((p) => p.corners.map((v) => v.toArray()));
    return [[0, 2], [1, 1], [2, 0]].some(([i, axis]) => c.some((other, j) => j !== i && other.some((v) => v[axis] <= 0) && other.some((v) => v[axis] > 0)));
  });
  check(!cross, "side by side from the origin: none cuts through another");
  await app.shot("direct-1-planes.png");
  await page.keyboard.press("Escape");
  check(!(await page.$(".plane-labels")) && await page.evaluate(() => !window.caad.viewer.tool), "Esc puts them away");
  await page.keyboard.press("s");
  await still();
  await page.mouse.move(...(await screen([36, 36, 0]))); // on the XY plane alone
  check(await page.$eval('[data-plane="Plane.XY"]', (b) => b.classList.contains("on")), "the plane under the pointer is marked");
  await page.mouse.click(...(await screen([36, 36, 0])));
  await page.waitForFunction(() => window.caad.sketcher.active, { timeout: 30_000 });
  check(await page.evaluate(() => window.caad.sketcher.plane.z.join() === "0,0,1" && !document.querySelector(".plane-labels")), "a sketch on XY, the planes gone");
  await page.click("#sketch-panel .cancel");
  await page.waitForFunction(() => !window.caad.sketcher.active, { timeout: 30_000 });

  await open("face", BLOCK);
  await page.keyboard.press("s");
  await page.waitForSelector(".plane-labels", { timeout: 5000 });
  await still();
  const top = await screen([20, 10, 10]);
  await page.mouse.move(...top);
  check(await page.evaluate(() => window.caad.viewer.hovered?.kind === "face"), "a face under the pointer comes before the planes in front of it");
  await app.shot("direct-2-face.png");
  await page.mouse.click(...top);
  await page.waitForFunction(() => window.caad.sketcher.active, { timeout: 30_000 });
  check(await page.evaluate(() => window.caad.sketcher.plane.origin[2] === 10), "a sketch on the top face");
  await page.click("#sketch-panel .cancel");
  await page.waitForFunction(() => !window.caad.sketcher.active, { timeout: 30_000 });
});

step("extrude: the arrow drags the depth, the preview follows; a typed value moves the arrow", async () => {
  await open("pull", `from build123d import *
from caad import Constrained

with BuildPart() as pull:
    with BuildSketch(Plane.XY, mode=Mode.PRIVATE) as sk1:
        with Constrained() as c:
            rect1 = c.rectangle((0, 0), (40, 20))
`);
  await page.evaluate(() => { const v = window.caad.viewer; v.viewFrom(v.from.clone().set(0, 0, 1)); }); // as after finishing the sketch
  await still();
  await page.keyboard.press("e");
  await previewed();
  await still();
  check((await cam()).dir[2] < 0.9, "seen end-on, the view turns so that the arrow can be dragged", await cam());
  check(await page.evaluate(() => { const i = document.activeElement; return i.closest("[data-field]")?.dataset.field === "amount" && i.selectionEnd === i.value.length && i.selectionStart === 0; }), "the depth is selected, ready to type", await page.evaluate(() => { const i = document.activeElement; return [i.outerHTML.slice(0, 200), i.selectionStart, i.selectionEnd]; }));
  await app.shot("direct-3-extrude.png");
  const g = await grip(), up = (await screen([20, 10, 30]))[1] - (await screen([20, 10, 10]))[1];
  await page.mouse.move(...g);
  await page.mouse.down();
  await page.mouse.move(g[0], g[1] + up / 2, { steps: 5 });
  await page.waitForFunction(() => window.caad.state.result.summary?.volume > 10_000, { timeout: 10_000 });
  check(true, "the preview grows while the button is still down");
  await page.mouse.move(g[0], g[1] + up, { steps: 5 });
  await page.mouse.up();
  const v = Number(await fieldValue("amount"));
  check(v > 27 && v < 33, "20 mm of screen further: about 30", v);
  await page.waitForFunction((v) => Math.abs(window.caad.state.result.summary?.volume - 800 * v) < 1, { timeout: 10_000 }, v);
  await page.keyboard.type("25");
  await page.waitForFunction(() => document.querySelector(".handle .label")?.textContent === "25 mm", { timeout: 10_000 });
  await app.shot("direct-4-extrude-dragged.png");
  await ok();
  check((await code()).includes("amount=25") && Math.abs((await volume()) - 20_000) < 0.1 && !(await page.$(".handle")), "OK writes amount=25; the arrow goes", await code());
});

step("shell: from the selected face, with an arrow for the wall", async () => {
  await open("shelled", BLOCK);
  await still();
  await page.click('#commands [data-command="shell"]');
  check(!(await page.$("#feature-panel:not([hidden])")), "nothing selected: it says what to select");
  await page.evaluate(async () => {
    const r = await window.caad.kernel.highlightIndices(`block.faces().sort_by(Axis.Z)[-1]`);
    window.caad.viewer.onSelect(r.faces.map((index) => ({ kind: "face", index })));
  });
  await page.waitForFunction(() => window.caad.state.selection.length === 1, { timeout: 30_000 });
  const solid = await volume();
  await page.click('#commands [data-command="shell"]');
  await previewed();
  await still();
  check((await fieldValue("thickness")) === "2" && (await volume()) < solid / 1.5 && !!(await grip()), "hollow at once, 2 mm, with an arrow", await volume());
  await app.shot("direct-6-shell.png");
  await ok();
  check(/from caad import shell\n/.test(await code()) && (await code()).includes("shell(block.faces().sort_by(Axis.Z)[-1], thickness=2)"), "written", await code());
});

step("fillet and chamfer: an arrow at the edge", async () => {
  for (const [command, field] of [["fillet", "radius"], ["chamfer", "length"]]) {
    await open(`edge_${command}`, BLOCK);
    await still();
    await page.evaluate(async () => {
      const r = await window.caad.kernel.highlightIndices(`block.edges().filter_by(Axis.Z).sort_by(Axis.X)[-1]`);
      window.caad.viewer.onSelect(r.edges.map((index) => ({ kind: "edge", index })));
    });
    await page.waitForFunction(() => window.caad.state.selection.length === 1, { timeout: 30_000 });
    await page.click(`#commands [data-command="${command}"]`);
    await previewed();
    await still();
    const before = await volume(), g = await grip(), view = await (await page.$("#view")).boundingBox();
    check(g[0] > view.x && g[0] < view.x + view.width && g[1] > view.y && g[1] < view.y + view.height, "the arrow is in the view, also at an edge near its border", { g, view });
    const spec = await page.evaluate(() => { const h = window.caad.handle; return { at: h.sizes[0].at, dir: h.sizes[0].dir }; });
    const [a, b] = [await screen(spec.at), await screen(spec.at.map((x, i) => x + 3 * spec.dir[i]))];
    await drag(g, [g[0] + b[0] - a[0], g[1] + b[1] - a[1]]);
    const v = Number(await fieldValue(field));
    check(v > 3 && v < 5, `${command}: 3 mm outwards from 1: about 4`, v);
    await page.waitForFunction((x) => window.caad.state.result.summary?.volume < x - 1, { timeout: 10_000 }, before);
    await app.shot(`direct-5-${command}.png`);
    await ok();
    check((await code()).includes(`${field}=${v}`), "written", await code());
  }
});

step("revolve: the angle is dragged round its axis", async () => {
  await open("turned", `from build123d import *
from caad import Constrained

with BuildPart() as turned:
    with BuildSketch(Plane.XZ, mode=Mode.PRIVATE) as sk1:
        with Constrained() as c:
            rect1 = c.rectangle((10, 0), (20, 10))
    revolve(sk1.sketch, revolution_arc=90)
`);
  await still();
  await page.click("#timeline .feature:nth-of-type(2)", { count: 2 });
  await previewed();
  const g = await grip(), to = await page.evaluate(() => { const h = window.caad.handle, v = window.caad.viewer, r = v.canvas.getBoundingClientRect(), s = v.toScreen(h.end(0, 60)); return [r.left + s.x, r.top + s.y]; });
  await drag(g, to);
  check(Math.abs(Number(await fieldValue("revolution_arc")) - 60) <= 2, "90 dragged to 60 degrees", await fieldValue("revolution_arc"));
  await app.shot("direct-6-revolve.png");
  await page.keyboard.press("Escape");
});

step("a sketch's row menu: Edit sketch opens it, one Show code; the dimension being placed stands out", async () => {
  await open("menu", `from build123d import *
from caad import Constrained

with BuildPart() as menu:
    with BuildSketch(Plane.XY, mode=Mode.PRIVATE) as sk1:
        with Constrained() as c:
            circle1 = c.circle((0, 0), 3)
            circle2 = c.circle((30, 20), 3)
`);
  await page.click("#timeline .feature", { button: "right" });
  await page.waitForSelector(".menu button.it", { timeout: 5000 });
  const items = await page.$$eval(".menu button.it .l", (b) => b.map((x) => x.textContent));
  check(items.join() === "Edit sketch,Roll back to here,Show code,Rename,Delete", "the menu", items);
  await page.evaluate(() => [...document.querySelectorAll(".menu button.it")].find((b) => b.querySelector(".l").textContent === "Edit sketch").click());
  await page.waitForFunction(() => window.caad.sketcher.active && window.caad.sketcher.idle, { timeout: 30_000 });
  await page.keyboard.press("d");
  const at = (p) => page.evaluate((p) => { const s = window.caad.sketcher.screen(p); return [s.x, s.y]; }, p);
  for (const p of [[0, 0], [30, 20]]) { await page.mouse.move(...(await at(p))); await page.mouse.click(...(await at(p))); }
  for (const [name, p, value] of [["shortest", [15, 12], "36.05"], ["horizontal", [15, 32], "30"], ["vertical", [42, 10], "20"]]) {
    await page.mouse.move(...(await at(p)));
    await page.waitForFunction((v) => document.querySelector(".sketch-labels .dim-input")?.value.startsWith(v), { timeout: 5000 }, value);
    const wide = await page.evaluate(() => window.caad.sketcher.dimGroup.children.filter((o) => o.material.linewidth === 2).length);
    check(wide === 1, `${name}: ${value}, in wide lines`, wide);
    await app.shot(`direct-7-dimension-${name}.png`);
  }
});

step("the timeline's bar drags back and forth: the part as it was at each point", async () => {
  await page.click("#sketch-panel .cancel");
  await page.waitForFunction(() => !window.caad.sketcher.active, { timeout: 30_000 });
  await open("steps", BLOCK + "    Cylinder(3, 30)\n    fillet(block.edges().filter_by(Axis.Z).sort_by(Axis.X)[-1], radius=4)\n");
  const src = await code(), full = await volume(), c0 = await cam();
  const middle = async (sel) => { const b = await (await page.$(sel)).boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2, b.height]; };
  const shows = (upto) => page.waitForFunction((u) => window.caad.state.upto === u && window.caad.state.result.upto === u && !window.caad.kernel.buildInflight, { timeout: 10_000 }, upto);
  const [x, y] = await middle(".rollback-bar");
  const [, second, h] = await middle('.feature[data-index="1"]'), [, first] = await middle('.feature[data-index="0"]');
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x, second + h / 2, { steps: 4 });
  await shows(1);
  const two = await volume();
  await page.mouse.move(x, second - h / 2, { steps: 4 });
  await shows(0);
  check(Math.abs((await volume()) - 8000) < 0.1 && two > 8000 && two !== full, "while dragging: two features, then the block alone", { two, full });
  await app.shot("direct-8-timeline.png");
  await page.mouse.move(x, first - h, { steps: 4 });
  await shows(-1);
  check(await page.evaluate(() => window.caad.state.result.mesh === null || !window.caad.state.result.summary?.volume), "above the first: nothing yet");
  await page.mouse.move(x, first + h / 2, { steps: 4 });
  await shows(0);
  await page.mouse.up();
  await sleep(200);
  check(await page.evaluate(() => window.caad.state.upto === 0 && document.querySelector(".rollback-bar").previousElementSibling.dataset.index === "0"), "released: it stays there");
  const [bx, by] = await middle(".rollback-bar");
  await drag([bx, by], [bx, by + 6 * h]);
  await page.waitForFunction((v) => window.caad.state.upto === null && Math.abs(window.caad.state.result.summary?.volume - v) < 0.01, { timeout: 10_000 }, full);
  check((await code()) === src && near(c0.dir, (await cam()).dir, 1e-6), "dragged to the end: the whole part, the code and the view unchanged");
});

step("a pattern: its row, its dialog, and a part another used up", async () => {
  await open("hub", `from build123d import *
from caad import circular_pattern

with BuildPart() as hub:
    Cylinder(30, 5)
    with BuildSketch(Plane.XY.offset(2.5), mode=Mode.PRIVATE) as sk1:
        with Locations((22, 0)):
            Circle(2)
    cut1 = extrude(sk1.sketch, amount=-5, mode=Mode.SUBTRACT)
    circular_pattern(cut1, Axis.Z, count=6, mode=Mode.SUBTRACT)

with BuildPart(mode=Mode.PRIVATE) as rib:
    Box(4, 80, 5)

with hub:
    add(rib.part)
`);
  const rows = await page.$$eval("#timeline li[data-index] .label", (ls) => ls.map((l) => l.textContent));
  check(rows.some((r) => r.includes("Repeat cut1 × 6 around Z")) && rows.some((r) => r.includes("Join rib")), "the rows say what they do", rows);
  const parts = () => page.evaluate(() => window.caad.viewer.partNames.join());
  check(await parts() === "hub", "the rib is part of the hub", await parts());
  const before = await volume(), g = await gen();
  await (await page.$('#timeline li[data-index="3"]')).click({ count: 2 });
  await page.waitForSelector('#feature-panel [data-field="count"] input', { timeout: 30_000 });
  check((await page.$eval("#feature-panel .head b", (b) => b.textContent)).startsWith("Circular pattern"), "its title");
  await app.shot("direct-7-pattern.png");
  await page.$eval('#feature-panel [data-field="count"] input', (i) => { i.value = "3"; i.dispatchEvent(new Event("input", { bubbles: true })); });
  await ok();
  await page.waitForFunction((x) => window.caad.state.result.gen > x && window.caad.state.result.ok && !window.caad.kernel.buildInflight, { timeout: 30_000 }, g);
  check((await code()).includes("circular_pattern(cut1, Axis.Z, count=3, mode=Mode.SUBTRACT)"), "the count is written", await code());
  check(Math.abs(await volume() - before - 3 * Math.PI * 20) < 0.5, "three holes fewer", [before, await volume()]);
});

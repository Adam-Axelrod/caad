"""One page's kernel: JSON lines on stdin and stdout, the messages of src/kernel.worker.ts. Started by server.mjs.

Large arrays travel as base64: {"$f32": ...}, {"$u32": ...}; bytes as {"$bytes": ...} (both ways). src/service.ts
turns them back."""
import array
import base64
import contextlib
import io
import json
import os
import sys
import time

wire = os.fdopen(os.dup(1), "w", encoding="utf-8")
os.dup2(2, 1)  # whatever else prints (OpenCascade too) can't get between the messages


def send(message):
    wire.write(message + "\n")
    wire.flush()


def packed(kind, values):
    code = {"$f32": "f", "$u32": "I"}[kind]
    return {kind: base64.b64encode(array.array(code, values).tobytes()).decode()}


def pack_mesh(mesh):
    if not mesh:
        return mesh
    return {**mesh, "positions": packed("$f32", mesh["positions"]), "indices": packed("$u32", mesh["indices"]),
            "edges": [{**e, "points": packed("$f32", e["points"])} for e in mesh.get("edges") or []]}


def default(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$bytes": base64.b64encode(bytes(value)).decode()}
    if isinstance(value, (set, frozenset)):
        return list(value)
    if hasattr(value, "tolist"):  # numpy
        return value.tolist()
    return str(value)


def finite(value):
    """NaN and infinity as None: JSON has neither."""
    if isinstance(value, float):
        return value if value - value == 0 else None
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    return [finite(v) for v in value] if isinstance(value, (list, tuple)) else value


def dumps(value):
    try:
        return json.dumps(value, default=default, allow_nan=False)
    except ValueError:
        return json.dumps(finite(value), default=default)


def unpack(value):
    if isinstance(value, dict):
        return base64.b64decode(value["$bytes"]) if set(value) == {"$bytes"} else {k: unpack(v) for k, v in value.items()}
    return [unpack(v) for v in value] if isinstance(value, list) else value


def result(value):
    if isinstance(value, dict):
        value = dict(value)
        if value.get("mesh"):
            value["mesh"] = pack_mesh(value["mesh"])
        if value.get("meshes"):
            value["meshes"] = [pack_mesh(m) for m in value["meshes"]]
    return value


def main():
    t0 = time.perf_counter()
    send(json.dumps({"type": "status", "text": "Starting OpenCascade…"}))
    try:
        from kernel_native import load
        kernel = load()
    except Exception as e:  # noqa: BLE001
        send(json.dumps({"type": "failed", "text": f"{type(e).__name__}: {e}"}))
        raise
    send(json.dumps({"type": "ready", "seconds": round(time.perf_counter() - t0, 1)}))
    gen = 0
    for line in sys.stdin:
        request = json.loads(line)
        printed = io.StringIO()
        try:
            with contextlib.redirect_stdout(printed):
                if request["type"] == "run":
                    out = kernel.run(request["src"], request["filename"], request.get("upto"), request.get("editing"))
                    gen += 1
                    out = result(out)
                    out["sketches"] = [{**s, "edges": [{**e, "points": packed("$f32", e["points"])} for e in s["edges"]]}
                                       for s in out.get("sketches") or []]
                else:
                    if request["fn"].startswith("_"):
                        raise ValueError(f"No kernel function {request['fn']}")
                    out = result(getattr(kernel, request["fn"])(*unpack(request["args"])))
            answer = f'"result":{dumps(out)}'
        except (Exception, SystemExit) as e:  # noqa: BLE001 - as the page's worker: the message, our own ValueErrors without the type
            text = str(e) if type(e) is ValueError else f"{type(e).__name__}: {e}"
            answer = f'"error":{json.dumps(text.strip().splitlines()[-1] if text.strip() else type(e).__name__)}'
        if printed.getvalue():
            send(json.dumps({"type": "log", "text": printed.getvalue().rstrip()}))
        send(f'{{"type":"result","id":{int(request["id"])},"gen":{gen},{answer}}}')  # server.mjs looks at this beginning


main()

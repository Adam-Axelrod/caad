"""The CAD kernel in this computer's own Python instead of Pyodide: the same caad.py and caad_kernel.py the page
runs, with PlaneGCS (WebAssembly) in a small Node process, so sketches solve to the same result as in the page.

`load()` returns the kernel module. Each process has its own project folder and temporary files."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
PUBLIC = os.path.join(os.path.dirname(HERE), "public")


class _Solver:
    """`caad_gcs`, the module the page registers: solve(json) -> json. Node starts with the first constrained sketch."""

    def __init__(self):
        self.process = None

    def solve(self, primitives):
        if self.process is None or self.process.poll() is not None:
            self.process = subprocess.Popen([os.environ.get("CAAD_NODE", "node"), "--no-warnings", os.path.join(HERE, "gcs.mjs")],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            atexit.register(self.process.kill)
        self.process.stdin.write(primitives + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("The sketch solver stopped.")
        reply = json.loads(line)
        if "error" in reply:
            raise RuntimeError(f"The sketch solver failed: {reply['error']}")
        return reply["result"]


def load():
    work = tempfile.mkdtemp(prefix="caad-kernel-")
    atexit.register(shutil.rmtree, work, ignore_errors=True)
    os.environ["CAAD_PROJECT_DIR"] = os.path.join(work, "project")
    os.makedirs(os.path.join(work, "tmp"))
    tempfile.tempdir = os.path.join(work, "tmp")
    gcs = types.ModuleType("caad_gcs")
    gcs.solve = _Solver().solve
    sys.modules["caad_gcs"] = gcs
    sys.dont_write_bytecode = True  # designs are copied into the project folder at every change
    sys.path.insert(0, PUBLIC)
    import caad_kernel
    return caad_kernel

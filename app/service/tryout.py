"""Does OpenCascade survive building this design? On some shapes a fillet, chamfer or shell crashes it, which takes the
whole process along, or never comes back. This process never builds anything itself (OpenCascade's threads don't live
through a fork): it forks for each design it is given, and says how that went.

In: a pickled (source, file name, project files, seconds) after its length; out: ok, crash or slow, a line each."""
import os
import pickle
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


class Tryout:
    """The importer's side of it. The process starts at the first question."""

    def __init__(self):
        self.process = None

    def ask(self, *job):
        if self.process is None:
            self.process = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "tryout.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        data = pickle.dumps(job)
        self.process.stdin.write(len(data).to_bytes(8, "big") + data)
        self.process.stdin.flush()
        return self.process.stdout.readline().decode().strip()

    def close(self):
        if self.process:
            self.process.stdin.close()
            self.process.wait()
            self.process.stdout.close()
            self.process = None


def main():
    from kernel_native import load
    kernel = load()
    out, jobs = os.dup(1), os.fdopen(os.dup(0), "rb")
    quiet = os.open(os.devnull, os.O_RDWR)
    for n in (0, 1, 2):
        os.dup2(quiet, n)
    while head := jobs.read(8):
        source, name, files, seconds = pickle.loads(jobs.read(int.from_bytes(head, "big")))
        child = os.fork()
        if not child:
            try:
                kernel.set_project(files)
                kernel.run(source, name, view=False)
            finally:
                os._exit(0)
        end, state = time.monotonic() + seconds, None
        while state is None:
            done, status = os.waitpid(child, os.WNOHANG)
            if done:
                state = "crash" if os.WIFSIGNALED(status) else "ok"
            elif time.monotonic() > end:
                os.kill(child, signal.SIGKILL)
                os.waitpid(child, 0)
                state = "slow"
            else:
                time.sleep(0.01)
        os.write(out, f"{state}\n".encode())


if __name__ == "__main__":
    main()

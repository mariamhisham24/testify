"""Kill whatever listens on Testify ports, then start fresh:
demo store :3001, backend :8000 (demo env), frontend :3000.

Fix vs previous version: do NOT p.wait() in the foreground.
Services are detached (CREATE_NO_WINDOW + DEVNULL stdin), this
script exits once ports answer, so callers/verify scripts do
not hang for 300s while services are actually serving.
"""
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "product_run.log"
PORTS = (3000, 3001, 8000)
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008


def listening_pids():
    out = subprocess.run(["netstat", "-ano"], capture_output=True,
                         text=True).stdout
    pids = {}
    for line in out.splitlines():
        if "LISTENING" not in line:
            continue
        m = re.search(r":(\d+)\s+\S+\s+LISTENING\s+(\d+)", line)
        if m and int(m.group(1)) in PORTS:
            pids.setdefault(int(m.group(2)), set()).add(int(m.group(1)))
    return pids


def port_open(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    log = open(LOG, "w", encoding="utf-8", buffering=1)

    def say(msg):
        log.write(msg + "\n")
        print(msg, flush=True)

    pids = listening_pids()
    say(f"Listening PIDs on {PORTS}: "
        f"{ {p: sorted(v) for p, v in pids.items()} }")
    for pid in pids:
        if pid <= 4:
            continue
        r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, text=True)
        say(f"taskkill {pid}: exit {r.returncode} "
            f"{(r.stdout or r.stderr).strip()[:200]}")
    for _ in range(15):
        if not any(port_open(p) for p in PORTS):
            break
        time.sleep(1)
    say("Ports after kill: "
        + ", ".join(f"{p}={'open' if port_open(p) else 'free'}"
                    for p in PORTS))

    env = {**os.environ, "ALLOW_LOCAL_TARGETS": "true",
           "ENVIRONMENT": "demo", "PYTHONIOENCODING": "utf-8",
           "VISION_ENABLED": "true",
           "VISION_MODEL": "qwen/qwen3.8-27b"}
    node = shutil.which("node")
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    py = ROOT / "backend" / ".venv" / "Scripts" / "python.exe"
    flags = CREATE_NO_WINDOW | DETACHED
    if node:
        subprocess.Popen(
            [node, "server.js"], cwd=ROOT / "demo-store", env=env,
            stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, creationflags=flags,
            close_fds=True)
        say("Demo store starting on :3001")
    subprocess.Popen(
        [str(py), "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", "8000"],
        cwd=ROOT / "backend", env=env, stdin=subprocess.DEVNULL,
        stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
        close_fds=True)
    say("Backend starting on :8000 (demo env)")
    if not (ROOT / "frontend" / "node_modules").exists() and npm:
        say("Installing frontend dependencies...")
        subprocess.run([npm, "install"], cwd=ROOT / "frontend",
                       env=env, stdin=subprocess.DEVNULL, stdout=log,
                       stderr=subprocess.STDOUT,
                       creationflags=CREATE_NO_WINDOW)
    if npm:
        subprocess.Popen(
            [npm, "run", "dev", "--", "-p", "3000"],
            cwd=ROOT / "frontend", env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
            close_fds=True)
        say("Frontend starting on :3000")
    for _ in range(45):
        if all(port_open(p) for p in PORTS):
            say("READY http://localhost:3000")
            break
        time.sleep(2)
    else:
        say("TIMEOUT ports: " + ", ".join(
            f"{p}={'open' if port_open(p) else 'closed'}" for p in PORTS))
    log.close()
    # No p.wait(): services are detached and keep serving.


if __name__ == "__main__":
    main()

"""Start a built executable, talk IRC to it and check that the parts that Nuitka can break still work.

Usage: python packaging/smoke_test.py path/to/ellinetircd-executable
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STARTUP_SECONDS = 90  # the first start of a onefile executable unpacks it, which can be slow


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def connect(port: int, process: subprocess.Popen[bytes]) -> socket.socket:
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit(f"The server exited early with code {process.returncode}")
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=2)
        except OSError:
            time.sleep(0.5)
    raise SystemExit("The server did not start listening in time")


def read_until(sock: socket.socket, *needles: str, seconds: float = 20) -> str:
    sock.settimeout(1)
    received = ""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if all(needle in received for needle in needles):
            return received
        try:
            chunk = sock.recv(65536)
        except TimeoutError:
            continue
        if not chunk:
            break
        received += chunk.decode(errors="replace")
    missing = [needle for needle in needles if needle not in received]
    raise SystemExit(f"Did not see {missing} in:\n{received}")


def main() -> None:
    executable = Path(sys.argv[1]).resolve()
    if not executable.is_file():
        found = sorted(path.name for path in executable.parent.glob("*")) if executable.parent.is_dir() else []
        raise SystemExit(f"{executable} does not exist. The folder contains: {found}")
    version = subprocess.run([str(executable), "--version"], capture_output=True, text=True, timeout=STARTUP_SECONDS)
    print(version.stdout.strip() or version.stderr.strip())
    if version.returncode != 0:
        raise SystemExit("--version failed")

    port = free_port()
    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, PORT=str(port), ADDR="127.0.0.1", TEST_PLUGINS="1", LOGLEVEL="INFO")
        process = subprocess.Popen(
            [str(executable)], cwd=folder, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        try:
            sock = connect(port, process)
            sock.sendall(b"NICK smoke\r\nUSER smoke 0 * :Smoke test\r\n")
            read_until(sock, " 001 smoke ", " 005 smoke ")
            print("registered")

            # NickServ: a bot, the accounts database (SQL file) and the password hashing
            sock.sendall(b"PRIVMSG NickServ :REGISTER hunter22\r\n")
            read_until(sock, "Registration successful.")
            print("NickServ and the accounts database work")

            # Python plugin, and a Lua plugin (which needs lupa and its method calls)
            sock.sendall(b"TEST hello\r\nLUATEST a b\r\n")
            read_until(sock, "Test command works!", "Lua works! You sent 2 parameter(s).")
            print("Python and Lua plugins work")

            sock.sendall(b"QUIT :done\r\n")
            sock.close()
        finally:
            process.terminate()
            try:
                output = process.communicate(timeout=20)[0].decode(errors="replace")
            except subprocess.TimeoutExpired:
                process.kill()
                output = process.communicate()[0].decode(errors="replace")
        if "Traceback" in output:
            raise SystemExit("The server logged an exception:\n" + output)
        if not (Path(folder) / "ellinetircd.toml").is_file():
            raise SystemExit("The example configuration was not written on the first start")
    print("OK")


if __name__ == "__main__":
    main()

"""Start a built executable, talk IRC to it and check that the parts that Nuitka can break still work.

Usage: python packaging/smoke_test.py path/to/ellinetircd-executable
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STARTUP_SECONDS = 120  # the first start of a onefile executable unpacks it, and virus scanners make that slow
START = time.monotonic()


def say(text: str) -> None:
    print(f"[{time.monotonic() - START:6.1f}s] {text}", flush=True)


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
    raise SystemExit(f"The server did not start listening within {STARTUP_SECONDS} seconds")


def read_until(sock: socket.socket, *needles: str, seconds: float = 30) -> str:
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


def stop(process: subprocess.Popen[bytes]) -> None:
    """
    Stop the server and everything it started. A onefile executable is a small program that starts the real one,
    and stopping only the first can leave the server running (and holding on to the log file).
    """
    if sys.platform == "win32":
        # /T: the whole tree. Windows has no gentle signal for a console program, so this is a hard stop.
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
    else:
        # Only the first program: it passes the signal on once, so the server shuts down gracefully
        # (a second signal during the shutdown means "stop now" to the server)
        process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
    if sys.platform != "win32":
        try:
            os.killpg(process.pid, signal.SIGKILL)  # whatever is left of its session
        except ProcessLookupError:
            pass


def main() -> None:
    executable = Path(sys.argv[1]).resolve()
    if not executable.is_file():
        found = sorted(path.name for path in executable.parent.glob("*")) if executable.parent.is_dir() else []
        raise SystemExit(f"{executable} does not exist. The folder contains: {found}")
    say(f"Testing {executable} ({executable.stat().st_size // 1024} KiB)")

    port = free_port()
    with tempfile.TemporaryDirectory() as folder:
        log_path = Path(folder) / "server.log"
        env = dict(os.environ, PORT=str(port), ADDR="127.0.0.1", TEST_PLUGINS="1", LOGLEVEL="INFO")
        # The output goes to a file, not a pipe: a pipe would never end while any part of the server lives
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                [str(executable)],
                cwd=folder,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=sys.platform != "win32",
            )
            say("Started, waiting for it to listen (the first start unpacks the executable)")
            try:
                sock = connect(port, process)
                say("Connected")
                sock.sendall(b"NICK smoke\r\nUSER smoke 0 * :Smoke test\r\n")
                read_until(sock, " 001 smoke ", " 005 smoke ")
                say("Registered")

                # NickServ: a bot, the accounts database (SQL file) and the password hashing
                sock.sendall(b"PRIVMSG NickServ :REGISTER hunter22\r\n")
                read_until(sock, "Registration successful.")
                say("NickServ and the accounts database work")

                # Python plugin, and a Lua plugin (which needs lupa and its method calls)
                sock.sendall(b"TEST hello\r\nLUATEST a b\r\n")
                read_until(sock, "Test command works!", "Lua works! You sent 2 parameter(s).")
                say("Python and Lua plugins work")

                sock.sendall(b"QUIT :done\r\n")
                sock.close()
            finally:
                stop(process)
        output = log_path.read_text(encoding="utf-8", errors="replace")
        print(output)

        if "Traceback" in output:
            raise SystemExit("The server logged an exception, see above")
        if "ElliNetIRCd unknown" in output:
            raise SystemExit("The version is unknown: the package metadata is missing from the executable")
        if not (Path(folder) / "ellinetircd.toml").is_file():
            raise SystemExit("The example configuration was not written on the first start")
    say("OK")


if __name__ == "__main__":
    main()

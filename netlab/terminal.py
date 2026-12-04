"""Interactive device shells: the command per runtime, run inside a pseudo-terminal."""
from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import signal
import struct
import termios

from .runtime import kubeconfig

HOST_SHELL = ["sh", "-c", "command -v bash >/dev/null 2>&1 && exec bash -l || exec sh -l"]


class TerminalError(RuntimeError):
    pass


async def _out(*cmd: str) -> tuple[int, str]:
    p = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    out, _ = await p.communicate()
    return p.returncode or 0, out.decode(errors="replace").strip()


async def c9s_container(lab: str, node: str) -> str:
    """The device's own container in its pod (c9s names it ...-primary-...)."""
    rc, out = await _out(
        "kubectl", "--kubeconfig", kubeconfig(), "-n", f"c9s-{lab}", "get", "deploy", node,
        "-o", "jsonpath={.spec.template.spec.containers[*].name}",
    )
    if rc != 0:
        raise TerminalError(f"{node}: no running pod found ({out[:200]})")
    names = out.split()
    primary = [n for n in names if "primary" in n]
    if not (primary or names):
        raise TerminalError(f"{node}: pod has no containers")
    return (primary or names)[0]


async def terminal_argv(runtime: str, lab: str, node: str, is_switch: bool) -> list[str]:
    inner = ["Cli"] if is_switch else HOST_SHELL
    if runtime == "fake":
        return ["sh", "-c", f"PS1='{node}# ' exec sh -i"]
    if runtime == "docker":
        return ["docker", "exec", "-it", f"clab-{lab}-{node}", *inner]
    if runtime == "c9s":
        container = await c9s_container(lab, node)
        return [
            "kubectl", "--kubeconfig", kubeconfig(), "-n", f"c9s-{lab}", "exec", "-it",
            f"deploy/{node}", "-c", container, "--", *inner,
        ]
    raise TerminalError(f"unknown runtime {runtime!r}")


class PtySession:
    """A child process attached to a pseudo-terminal, read and written asynchronously."""

    def __init__(self, argv: list[str], cols: int = 120, rows: int = 32):
        self.argv = argv
        self.master, slave = pty.openpty()
        self.resize(cols, rows)
        env = dict(os.environ, TERM="xterm-256color", COLUMNS=str(cols), LINES=str(rows))
        self.pid = os.fork()
        if self.pid == 0:  # child
            try:
                os.setsid()
                fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
                for fd in (0, 1, 2):
                    os.dup2(slave, fd)
                os.close(self.master)
                os.close(slave)
                os.execvpe(argv[0], argv, env)
            except Exception as e:  # pragma: no cover - only reached in the child
                os.write(2, f"cannot start {argv[0]}: {e}\r\n".encode())
            finally:
                os._exit(127)
        os.close(slave)
        os.set_blocking(self.master, False)
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.loop = asyncio.get_running_loop()
        self.loop.add_reader(self.master, self._readable)
        self.closed = False

    def _readable(self) -> None:
        try:
            data = os.read(self.master, 65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if data:
            self.queue.put_nowait(data)
        else:
            self.loop.remove_reader(self.master)
            self.queue.put_nowait(None)

    def write(self, data: bytes) -> None:
        if not self.closed:
            try:
                os.write(self.master, data)
            except OSError:
                pass

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = max(10, min(int(cols), 500)), max(4, min(int(rows), 200))
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.loop.remove_reader(self.master)
        except Exception:
            pass
        for sig in (signal.SIGHUP, signal.SIGKILL):
            try:
                os.killpg(self.pid, sig)
            except ProcessLookupError:
                break
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass
        os.close(self.master)

"""
    .. module:: loopback_console
    :platform: Darwin, Linux, Unix
    :synopsis: Loopback 'serial console' used by the TcpSerialAgent regression tests.

    Listens on 127.0.0.1 (ephemeral port) and, for each TCP connection, relays raw bytes to an
    interactive ``bash --norc --noprofile -i`` on a pty, like ser2net in raw mode in front of a
    console shell.  The shell's HOME/TMPDIR are a scratch directory and the initial PS1 is chosen
    by the test (default: the Debian root prompt text ``\\u@\\h:\\w\\$ `` followed by '#' so that the
    agent's NORMAL_PROMPT=b"#" synchronisation works for a non-root test user).
"""

import os
import select
import socket
import subprocess
import threading

# The console shell runs on a pty, which is only available on POSIX hosts.  Tests that use this
# console skip on other platforms (see LOOPBACK_CONSOLE_SUPPORTED).
LOOPBACK_CONSOLE_SUPPORTED = os.name == "posix"
if LOOPBACK_CONSOLE_SUPPORTED:
    import fcntl
    import termios


def _set_ctty():
    os.setsid()
    if hasattr(termios, "TIOCSCTTY"):
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)


class LoopbackConsole:

    def __init__(self, ps1="# ", workdir=None):
        self.ps1 = ps1
        self.workdir = workdir or os.environ.get("TMPDIR", "/tmp")
        # Everything the client typed, for assertions.
        self.received = bytearray()
        self.rewrite = {}
        self.port = None
        self._sock = None
        self._running = False
        self._procs = []

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *args):
        self.stop()
        return False

    def start(self) -> int:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self._sock.settimeout(0.2)
        self.port = self._sock.getsockname()[1]
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return self.port

    def stop(self):
        self._running = False
        for proc in self._procs:
            try:
                proc.kill()
                proc.wait()
            except Exception:
                pass
        try:
            self._sock.close()
        except Exception:
            pass

    def _accept_loop(self):
        while self._running:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        master, slave = os.openpty()
        env = {"PATH": "/usr/bin:/bin", "HOME": self.workdir, "TMPDIR": self.workdir, "TERM": "dumb",
               "LANG": "C.UTF-8", "PS1": self.ps1}
        proc = subprocess.Popen(["bash", "--norc", "--noprofile", "-i"], stdin=slave, stdout=slave, stderr=slave,
                                cwd=self.workdir, env=env, preexec_fn=_set_ctty, close_fds=True)
        self._procs.append(proc)
        os.close(slave)
        try:
            while self._running and proc.poll() is None:
                rlist, _, _ = select.select([master, conn], [], [], 0.2)
                if master in rlist:
                    try:
                        data = os.read(master, 4096)
                    except OSError:
                        break
                    if not data:
                        break
                    conn.sendall(data)
                if conn in rlist:
                    data = conn.recv(4096)
                    if not data:
                        break
                    self.received.extend(data)
                    for old, new in self.rewrite.items():
                        data = data.replace(old, new)
                    os.write(master, data)
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            proc.wait()
            os.close(master)
            conn.close()

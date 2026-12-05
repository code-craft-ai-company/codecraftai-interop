"""
    .. module:: loopback_sshd
    :platform: Darwin, Linux, Unix
    :synopsis: Loopback SSH server used by the single host SSH regression tests.

    An in-process paramiko server bound to 127.0.0.1 on an ephemeral port.  It never listens on
    another address and never contacts another host.

    * exec requests run the command locally with ``/bin/sh -c`` (commands come from the tests).
    * shell requests start ``bash --norc --noprofile -i`` on a real pty whose TERM is the one the
      client asked for (paramiko's default is vt100), so readline behaves as on a real target.
    * ``exec_mode='status_first'`` sends the exit-status channel request BEFORE the trailing part of
      stdout, which is what OpenSSH does whenever stdout is still queued behind the channel window
      when the child is reaped.  It makes the MYT-038 truncation deterministic.
"""

import os
import select
import socket
import subprocess
import threading
import time

import paramiko

# The shell side uses a pty, which is only available on POSIX hosts.  Tests that use this server
# skip on other platforms (see LOOPBACK_SSHD_SUPPORTED).
LOOPBACK_SSHD_SUPPORTED = os.name == "posix"
if LOOPBACK_SSHD_SUPPORTED:
    import fcntl
    import termios


_HOST_KEY = None
_HOST_KEY_LOCK = threading.Lock()


def _host_key() -> paramiko.RSAKey:
    global _HOST_KEY
    with _HOST_KEY_LOCK:
        if _HOST_KEY is None:
            _HOST_KEY = paramiko.RSAKey.generate(2048)
    return _HOST_KEY


def _set_ctty():
    os.setsid()
    if hasattr(termios, "TIOCSCTTY"):
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)


class _ServerIface(paramiko.ServerInterface):

    def __init__(self, owner: "LoopbackSshServer"):
        self._owner = owner
        self.term = None
        self.username = None

    def check_auth_password(self, username, password):
        if self._owner.users.get(username) == password:
            self.username = username
            self._owner.authenticated_users.append(username)
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        # Port forwarding (used for jump-host repros) is honoured for loopback destinations only.
        if destination[0] in ("127.0.0.1", "localhost"):
            self._owner._pending_forwards[chanid] = (destination[0], destination[1])
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
        self.term = term.decode() if isinstance(term, bytes) else term
        return True

    def check_channel_shell_request(self, channel):
        threading.Thread(target=self._owner._run_shell, args=(channel, self.term or "dumb"), daemon=True).start()
        return True

    def check_channel_exec_request(self, channel, command):
        command = command.decode() if isinstance(command, bytes) else command
        threading.Thread(target=self._owner._run_exec, args=(channel, command), daemon=True).start()
        return True


class LoopbackSshServer:

    def __init__(self, users=None, exec_mode="normal", workdir=None):
        """
            :param users: A dictionary of the user names and passwords that may log in.
            :param exec_mode: 'normal', or 'status_first' to send the exit status before the trailing half of stdout.
            :param workdir: The working and home directory of the commands; defaults to TMPDIR or /tmp.
        """
        self.users = users if users is not None else {"tester": "pw"}
        self.exec_mode = exec_mode
        self.workdir = workdir or os.environ.get("TMPDIR", "/tmp")
        self.authenticated_users = []
        self._sock = None
        self._running = False
        self._transports = []
        self._pending_forwards = {}
        self.forwarded = []
        self.port = None

    def __enter__(self):
        self.start()
        return self

    def known_hosts_line(self) -> str:
        """
            :returns: A known_hosts line for this server's host key on its loopback port.
        """
        key = _host_key()
        rtnval = "[127.0.0.1]:%d %s %s\n" % (self.port, key.get_name(), key.get_base64())
        return rtnval

    def __exit__(self, *args):
        self.stop()
        return False

    def start(self) -> int:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self.port = self._sock.getsockname()[1]
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return self.port

    def stop(self):
        self._running = False
        for tp in self._transports:
            try:
                tp.close()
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
            tp = paramiko.Transport(conn)
            tp.add_server_key(_host_key())
            tp.start_server(server=_ServerIface(self))
            self._transports.append(tp)
            threading.Thread(target=self._forward_acceptor, args=(tp,), daemon=True).start()

    def _forward_acceptor(self, tp):
        while self._running and tp.is_active():
            chan = tp.accept(0.2)
            if chan is None:
                continue
            dest = self._pending_forwards.pop(chan.get_id(), None)
            if dest is None:
                continue  # a session channel; it is served through the ServerInterface callbacks
            self.forwarded.append(dest)
            threading.Thread(target=self._pump_forward, args=(chan, dest), daemon=True).start()

    def _pump_forward(self, chan, dest):
        sock = socket.create_connection(dest, timeout=5)
        try:
            while True:
                rlist, _, _ = select.select([sock, chan], [], [], 0.5)
                if chan.closed:
                    break
                if sock in rlist:
                    data = sock.recv(32768)
                    if not data:
                        break
                    chan.sendall(data)
                if chan in rlist:
                    data = chan.recv(32768)
                    if not data:
                        break
                    sock.sendall(data)
        except Exception:
            pass
        finally:
            sock.close()
            chan.close()

    def _env(self, term):
        return {"PATH": "/usr/bin:/bin", "HOME": self.workdir, "TERM": term, "LANG": "C.UTF-8", "PS1": "$ "}

    def _run_exec(self, channel, command):
        proc = subprocess.Popen(["/bin/sh", "-c", command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=self.workdir, env=self._env("dumb"))

        def feed_stdin():
            try:
                while True:
                    data = channel.recv(32768)
                    if not data:
                        break
                    proc.stdin.write(data)
                    proc.stdin.flush()
            except Exception:
                pass
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        threading.Thread(target=feed_stdin, daemon=True).start()

        if self.exec_mode == "status_first":
            out, err = proc.communicate()
            head, tail = out[: len(out) // 2], out[len(out) // 2:]
            channel.sendall(head)
            channel.sendall_stderr(err)
            time.sleep(0.3)  # let the client drain 'head' so its receive queue is momentarily empty
            channel.send_exit_status(proc.returncode)
            time.sleep(0.3)  # trailing data still in flight when exit-status arrives
            try:
                channel.sendall(tail)
            except OSError:
                pass  # the client already closed the channel: it stopped reading at exit-status
        else:
            def pump(src, send):
                while True:
                    data = src.read1(32768)
                    if not data:
                        break
                    send(data)
            t_err = threading.Thread(target=pump, args=(proc.stderr, channel.sendall_stderr), daemon=True)
            t_err.start()
            pump(proc.stdout, channel.sendall)
            t_err.join()
            proc.wait()
            channel.send_exit_status(proc.returncode)
        try:
            channel.shutdown_write()
            time.sleep(0.05)
            channel.close()
        except Exception:
            pass

    def _run_shell(self, channel, term):
        master, slave = os.openpty()
        proc = subprocess.Popen(["bash", "--norc", "--noprofile", "-i"], stdin=slave, stdout=slave, stderr=slave,
                                cwd=self.workdir, env=self._env(term), preexec_fn=_set_ctty, close_fds=True)
        os.close(slave)

        def to_shell():
            try:
                while True:
                    data = channel.recv(4096)
                    if not data:
                        break
                    os.write(master, data)
            except Exception:
                pass

        threading.Thread(target=to_shell, daemon=True).start()
        try:
            while True:
                rlist, _, _ = select.select([master], [], [], 0.2)
                if proc.poll() is not None and not rlist:
                    break
                if channel.closed:
                    break
                if rlist:
                    try:
                        data = os.read(master, 4096)
                    except OSError:
                        break
                    if not data:
                        break
                    channel.sendall(data)
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            proc.wait()
            os.close(master)
            try:
                channel.send_exit_status(proc.returncode if proc.returncode >= 0 else 1)
                channel.close()
            except Exception:
                pass

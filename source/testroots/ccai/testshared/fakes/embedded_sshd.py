"""
    .. module:: embedded_sshd
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: codecraftai-protocol-ssh's embedded SSH server, run in-process on 127.0.0.1 for the interop SSH tests
               (W12 P2).

    :class:`EmbeddedSshServer` starts an :class:`SshServer` (protocol-ssh's server, opt-in) on 127.0.0.1 and an
    ephemeral port with one of two handlers:

    * ``process=True`` (POSIX): :class:`SshProcessHandler` runs real programs as the current user, ``/bin/sh -c`` for
      exec requests and ``bash --norc --noprofile -i`` on a pseudo-terminal for shell requests (through a small
      wrapper shell), in a private working directory.  Exec command ``reboot`` is never run: it drops the connection
      instead, which is what a client sees of a reboot.  ``exec_mode="status_first"`` sends the exit status
      before the second half of stdout, which is what OpenSSH does whenever stdout is still queued behind the
      channel window when the child is reaped (MYT-038).
    * ``process=False`` (every platform): a handler that answers a few commands in Python (``echo``, ``cat``,
      ``exit``, ``stderr``, ``whoami``, ``reboot``), so the backend tests also run on Windows.

    Authentication: passwords from ``users``, public keys from ``authorized_keys`` lines, keyboard-interactive (one
    non-echoing prompt answered with the password) when listed in ``allowed_auths``.  SFTP is served by
    :class:`SshConfinedSftpHandler` confined to :attr:`EmbeddedSshServer.root`.  'direct-tcpip' channels may reach
    127.0.0.1 only.  Nothing listens on anything but 127.0.0.1.

    The server records what the tests check: the authenticated users, the exec commands and the forwarded
    destinations.  Secrets are never recorded.
"""

from typing import Dict, List, Optional, Sequence

import base64
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time

from ccai.protocols.ssh.sshhostkeys import format_known_hosts_name
from ccai.protocols.ssh.sshkeys import SshEd25519Key
from ccai.protocols.ssh.server import (
    AUTH_METHOD_KEYBOARD_INTERACTIVE,
    SshAuthorizedKeys,
    SshAuthResult,
    SshConfinedSftpHandler,
    SshKeyboardInteractiveQuery,
    SshProcessHandler,
    SshServer,
    SshServerHandler,
    secrets_equal,
)

LOOPBACK = "127.0.0.1"

# The process handler needs a POSIX host (fork, a pseudo-terminal, /bin/sh).
PROCESS_HANDLER_SUPPORTED = os.name == "posix" and shutil.which("bash") is not None

# The wrapper shell of the process handler: exec requests ('-c <command>') run in /bin/sh, shell requests start
# bash without rc files on the pseudo-terminal.
SHELL_WRAPPER = "\n".join([
    "#!/bin/sh",
    "if [ \"$1\" = \"-c\" ]; then",
    "    exec /bin/sh \"$@\"",
    "fi",
    "exec bash --norc --noprofile -i",
    ""
])

# The exec command that simulates a reboot: the server drops the connection without an exit status.
REBOOT_COMMAND = b"reboot"

# The exec modes of the process handler: the program's own order, or the exit status before the second half of
# stdout (OpenSSH with stdout queued behind the channel window, MYT-038).
EXEC_MODE_NORMAL = "normal"
EXEC_MODE_STATUS_FIRST = "status_first"

_HOST_KEY = None
_HOST_KEY_LOCK = threading.Lock()


def shared_host_key() -> SshEd25519Key:
    """
        :returns: An Ed25519 host key generated once per process (key generation is the slow part of a start).
    """
    global _HOST_KEY
    with _HOST_KEY_LOCK:
        if _HOST_KEY is None:
            _HOST_KEY = SshEd25519Key()
    return _HOST_KEY


def public_key_line(key, comment: str = "ccai-test") -> str:
    """
        :param key: A codecraftai-protocol-ssh key.
        :param comment: The comment field.

        :returns: The ``<type> <base64> <comment>`` line of the key's public half (authorized_keys format).
    """
    rtnval = "{} {} {}".format(key.get_name(), base64.b64encode(bytes(key.as_bytes())).decode("ascii"), comment)
    return rtnval


class _ServerRecord:
    """
        What the handlers of one server saw, shared by every connection.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.authenticated_users: List[str] = []
        self.exec_commands: List[str] = []
        self.forwarded: List[tuple] = []
        self.auth_methods: List[str] = []
        return

    def add(self, name: str, value):
        with self.lock:
            getattr(self, name).append(value)
        return


class _EmbeddedAuthMixin:
    """
        The authentication and channel decisions shared by both handlers.
    """

    def _setup_auth(self, settings: "EmbeddedSshServer"):
        self._settings = settings
        return

    def get_allowed_auths(self, username):
        rtnval = list(self._settings.allowed_auths)
        return rtnval

    def check_auth_password(self, username, password):
        result = SshAuthResult.DENIED
        expected = self._settings.users.get(username, None)
        if expected is not None and secrets_equal(expected, password):
            result = SshAuthResult.SUCCESS
            self._settings.record.add("authenticated_users", username)
            self._settings.record.add("auth_methods", "password")
        return result

    def check_auth_publickey(self, username, key):
        result = SshAuthResult.DENIED
        if username in self._settings.key_users:
            result = self._settings.authorized_keys.check(key, self.connection.remote_ip, connection=self.connection)
            if result == SshAuthResult.SUCCESS:
                self._settings.record.add("authenticated_users", username)
                self._settings.record.add("auth_methods", "publickey")
        return result

    def start_auth_keyboard_interactive(self, username, submethods):
        result = SshAuthResult.DENIED
        if AUTH_METHOD_KEYBOARD_INTERACTIVE in self._settings.allowed_auths:
            result = SshKeyboardInteractiveQuery("", "", [("Password: ", False)])
        return result

    def check_auth_keyboard_interactive(self, username, responses):
        result = SshAuthResult.DENIED
        expected = self._settings.users.get(username, None)
        if expected is not None and len(responses) == 1 and secrets_equal(expected, responses[0]):
            result = SshAuthResult.SUCCESS
            self._settings.record.add("authenticated_users", username)
            self._settings.record.add("auth_methods", "keyboard-interactive")
        return result

    def check_channel_direct_tcpip_request(self, channel, destination, originator):
        allowed = destination[0] in (LOOPBACK, "localhost")
        if allowed:
            self._settings.record.add("forwarded", (destination[0], int(destination[1])))
        return allowed

    def check_channel_subsystem_request(self, channel, name):
        rtnval = name == "sftp"
        return rtnval

    def create_sftp_handler(self, channel):
        rtnval = SshConfinedSftpHandler(self._settings.root)
        return rtnval

    def _drop_connection(self):
        """
            Closes the client's connection from a separate (named) thread, as a reboot would.
        """
        connection = self.connection
        dropper = threading.Thread(target=connection.close, kwargs={"timeout": 5}, name="embedded-sshd-reboot",
                                   daemon=True)
        dropper.start()
        return


class EmbeddedProcessHandler(_EmbeddedAuthMixin, SshProcessHandler):
    """
        :class:`SshProcessHandler` with the embedded server's authentication; exec ``reboot`` drops the connection.
    """

    def __init__(self, settings: "EmbeddedSshServer", **options):
        SshProcessHandler.__init__(self, **options)
        self._setup_auth(settings)
        return

    def check_channel_open(self, kind, channel):
        rtnval = kind in ("session", "direct-tcpip")
        return rtnval

    def run_exec_request(self, channel, command):
        self._settings.record.add("exec_commands", command.decode("utf-8", errors="replace"))
        if command.strip() == REBOOT_COMMAND:
            self._drop_connection()
            rtnval = None
        elif self._settings.exec_mode == EXEC_MODE_STATUS_FIRST:
            rtnval = self._run_status_first(channel, command)
        else:
            rtnval = SshProcessHandler.run_exec_request(self, channel, command)
        return rtnval

    def _run_status_first(self, channel, command):
        """
            Runs the command to its end, then sends the first half of stdout, stderr, the exit status and only then
            the second half of stdout, and closes the channel itself (so nothing is sent twice when the server
            finishes the channel).  The pauses let the client drain the first half, so its queue is momentarily
            empty when the exit status arrives.
        """
        settings = self._settings
        proc = subprocess.run(["/bin/sh", "-c", command.decode("utf-8", errors="surrogateescape")],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=settings.root, env=settings.process_environment())
        head, tail = proc.stdout[: len(proc.stdout) // 2], proc.stdout[len(proc.stdout) // 2:]
        channel.stdout.write(head)
        if len(proc.stderr) > 0:
            channel.stderr.write(proc.stderr)
        time.sleep(0.3)
        channel.send_exit_status(proc.returncode)
        time.sleep(0.3)
        try:
            channel.stdout.write(tail)
            channel.shutdown_write()
        except OSError:
            # The client closed the channel at the exit status: that is the truncation the test detects.
            pass
        channel.close()
        return proc.returncode


class EmbeddedPythonHandler(_EmbeddedAuthMixin, SshServerHandler):
    """
        A handler that answers a few commands in Python, on every platform: ``echo <text>``, ``cat`` (stdin to
        stdout), ``exit <status>``, ``stderr <text>`` (status 1), ``whoami`` and ``reboot`` (drops the connection).
    """

    def __init__(self, settings: "EmbeddedSshServer"):
        SshServerHandler.__init__(self)
        self._setup_auth(settings)
        return

    def check_channel_open(self, kind, channel):
        rtnval = kind in ("session", "direct-tcpip")
        return rtnval

    def check_channel_exec_request(self, channel, command):
        return True

    def run_exec_request(self, channel, command):
        self._settings.record.add("exec_commands", command.decode("utf-8", errors="replace"))
        verb, _, argument = command.strip().partition(b" ")
        status = 0
        if verb == b"echo":
            channel.stdout.write(argument + b"\n")
        elif verb == b"cat":
            while True:
                chunk = channel.stdin.read(65536)
                if len(chunk) == 0:
                    break
                channel.stdout.write(chunk)
        elif verb == b"exit":
            status = int(argument)
        elif verb == b"stderr":
            channel.stderr.write(argument + b"\n")
            status = 1
        elif verb == b"whoami":
            channel.stdout.write(channel.username.encode("utf-8") + b"\n")
        elif verb == REBOOT_COMMAND:
            self._drop_connection()
            status = None
        else:
            channel.stderr.write(b"unknown command\n")
            status = 127
        return status


class EmbeddedSshServer:
    """
        codecraftai-protocol-ssh's :class:`SshServer` on 127.0.0.1 for one test (a context manager).

        :param users: The password of each user that may log in with a password (or keyboard-interactive).
        :param authorized_keys: The authorized_keys lines of the public keys that may log in.
        :param key_users: The users that may log in with an authorized key.
        :param allowed_auths: The authentication methods the server offers.
        :param process: True for the process handler (real programs, POSIX), False for the Python handler.
        :param host_key: The host key; a key shared by the process when ``None``.
        :param exec_mode: :data:`EXEC_MODE_NORMAL`, or :data:`EXEC_MODE_STATUS_FIRST` (process handler only).
    """

    def __init__(self, users: Optional[Dict[str, str]] = None, authorized_keys: Sequence[str] = (),
                 key_users: Sequence[str] = ("tester",), allowed_auths: Sequence[str] = ("publickey", "password"),
                 process: bool = True, host_key=None, exec_mode: str = EXEC_MODE_NORMAL):
        self.users = dict(users) if users is not None else {"tester": "pw"}
        self.key_users = tuple(key_users)
        self.allowed_auths = tuple(allowed_auths)
        self.process = process
        self.host_key = host_key if host_key is not None else shared_host_key()
        self.exec_mode = exec_mode
        self.authorized_keys = SshAuthorizedKeys()
        for line in authorized_keys:
            self.authorized_keys.add_line(line)
        self.record = _ServerRecord()
        self.workdir = None
        self.root = None
        self.port = None
        self.leftover_threads = []
        self._server = None
        return

    @property
    def authenticated_users(self) -> List[str]:
        with self.record.lock:
            rtnval = list(self.record.authenticated_users)
        return rtnval

    @property
    def auth_methods(self) -> List[str]:
        with self.record.lock:
            rtnval = list(self.record.auth_methods)
        return rtnval

    @property
    def exec_commands(self) -> List[str]:
        with self.record.lock:
            rtnval = list(self.record.exec_commands)
        return rtnval

    @property
    def forwarded(self) -> List[tuple]:
        with self.record.lock:
            rtnval = list(self.record.forwarded)
        return rtnval

    def process_environment(self) -> Dict[str, str]:
        """
            :returns: The base environment of the programs the process handler runs.
        """
        rtnval = {"PATH": os.environ.get("PATH", os.defpath), "HOME": self.root, "LANG": "C"}
        return rtnval

    def known_hosts_line(self) -> str:
        """
            :returns: The known_hosts line of the server's host key under '[127.0.0.1]:<port>'.
        """
        name = format_known_hosts_name(LOOPBACK, self.port)
        rtnval = "{} {} {}\n".format(name, self.host_key.get_name(),
                                     base64.b64encode(bytes(self.host_key.as_bytes())).decode("ascii"))
        return rtnval

    def write_known_hosts(self, directory: str) -> str:
        """
            Writes a known_hosts file with the server's host key.

            :param directory: The directory to write it in.

            :returns: The file path.
        """
        path = os.path.join(directory, "known_hosts_embedded")
        with open(path, "w", encoding="ascii") as known_hosts_file:
            known_hosts_file.write(self.known_hosts_line())
        return path

    def start(self) -> "EmbeddedSshServer":
        self.workdir = tempfile.mkdtemp(prefix="ccai-esshd-")
        if os.name != "nt":
            os.chmod(self.workdir, 0o700)
        self.root = os.path.join(self.workdir, "root")
        os.mkdir(self.root)

        if self.process:
            wrapper = os.path.join(self.workdir, "shell.sh")
            with open(wrapper, "w", encoding="ascii") as wrapper_file:
                wrapper_file.write(SHELL_WRAPPER)
            os.chmod(wrapper, stat.S_IRWXU)
            options = {
                "shell": wrapper,
                "login_shell": False,
                "cwd": self.root,
                "kill_grace": 1.0,
                "base_environment": self.process_environment()
            }

            def handler_factory():
                return EmbeddedProcessHandler(self, **options)
        else:
            def handler_factory():
                return EmbeddedPythonHandler(self)

        self._server = SshServer(handler_factory, [self.host_key], host=LOOPBACK, port=0)
        try:
            _, self.port = self._server.start()
        except BaseException:
            self.close()
            raise
        return self

    def close(self):
        """
            Stops the server, records the threads it left running and removes its directory.
        """
        server = self._server
        self._server = None
        if server is not None:
            self.leftover_threads = server.close()
        if self.workdir is not None:
            shutil.rmtree(self.workdir, ignore_errors=True)
            self.workdir = None
        return

    def __enter__(self) -> "EmbeddedSshServer":
        rtnval = self.start()
        return rtnval

    def __exit__(self, ex_type, ex_val, ex_tb) -> bool:
        self.close()
        return False

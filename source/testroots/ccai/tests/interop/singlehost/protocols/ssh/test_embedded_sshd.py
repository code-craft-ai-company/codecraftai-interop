"""
    End-to-end tests of SshAgent / SshSession against codecraftai-protocol-ssh's embedded SSH server, run in-process
    on 127.0.0.1 (W12 P2).  Every scenario runs on each SSH backend (SSH_TEST_BACKENDS: "native" only since interop
    2.0, which removed "paramiko").

    The process handler tests run real programs (POSIX); the Python handler tests run on every platform.  Each case
    checks that no thread it started is left running (the process-wide ScopeMonitor timer excepted), and HOME points
    at a private directory so neither library reads the user's ~/.ssh.
"""

import base64
import logging
import os
import shlex
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time

import ccai.testbase as testbase
from ccai.credentials.sshcredential import SshCredential
from ccai.errors.exceptions import ConfigurationError, SemanticError, SkipError, UnExpectedSessionClosureError
from ccai.interop.aspects import AspectsCmd, LoggingPattern

from ccai.interop.protocols.ssh import sshagent, sshaspects
from ccai.interop.protocols.ssh.exceptions import SshAuthenticationError, SshChannelOpenError, SshHostKeyError
from ccai.interop.protocols.ssh.sshagent import SshAgent
from ccai.interop.protocols.ssh.sshbackend import get_ssh_backend
from ccai.interop.protocols.ssh.sshconst import SshJumpParams
from ccai.interop.protocols.ssh.sshsession import SshSession

from ccai.protocols.ssh.sshkeys import SshEd25519Key

from ccai.testshared.fakes.embedded_sshd import PROCESS_HANDLER_SUPPORTED, EmbeddedSshServer
from ccai.testshared.fakes.loopback_echo import LoopbackEchoServer, echo_round_trip
from ccai.testshared.fakes.ssh_test_keys import CLIENT_KEY_TYPES, private_key_text, write_client_key
from ccai.testshared.sshbackendcases import leftover_threads, private_home, run_on_each_backend

USERNAME = "tester"
PASSWORD = "s3cr3t-embedded-pw"
STDIN_SECRET = "s3cr3t stdin;$(touch /nonexistent)'\""
KEY_PASSPHRASE = "k3y-passphrase"

E2E_ASPECTS = AspectsCmd(connection_timeout=20, connection_interval=0.2, inactivity_timeout=30,
                         inactivity_interval=0.01, completion_timeout=60, completion_interval=0.5)


def _require_process_handler():
    if not PROCESS_HANDLER_SUPPORTED:
        raise SkipError("The embedded server's process handler needs a POSIX host with bash.")
    return


def password_credential(username=USERNAME, password=PASSWORD, **kwargs):
    rtnval = SshCredential(identifier=username, categories=["ssh"], username=username, password=password, **kwargs)
    return rtnval


def new_agent(srv, home, ssh_backend, credential=None, **kwargs):
    """
        An agent that verifies the server's host key against a known_hosts file (the secure default).
    """
    options = {"port": srv.port, "known_hosts_path": srv.write_known_hosts(home), "aspects": E2E_ASPECTS,
               "backend": ssh_backend}
    options.update(kwargs)
    if credential is None:
        credential = password_credential()
    rtnval = SshAgent("127.0.0.1", credential, **options)
    return rtnval


def new_session(srv, home, ssh_backend, credential=None, **kwargs):
    options = {"port": srv.port, "known_hosts_path": srv.write_known_hosts(home), "aspects": E2E_ASPECTS,
               "backend": ssh_backend}
    options.update(kwargs)
    if credential is None:
        credential = password_credential()
    rtnval = SshSession("127.0.0.1", credential, **options)
    return rtnval


class EmbeddedCase:
    """
        Runs one scenario against a fresh embedded server on each backend, in a private HOME, and checks that the
        scenario's threads (client and server) are gone afterwards.
    """

    def __init__(self, scenario, **server_options):
        self._scenario = scenario
        self._server_options = {"users": {USERNAME: PASSWORD}}
        self._server_options.update(server_options)
        self.__name__ = scenario.__name__
        return

    def __call__(self, ssh_backend):
        before = threading.enumerate()
        with private_home({"SSH_AUTH_SOCK": None}) as home:
            with EmbeddedSshServer(**self._server_options) as srv:
                self._scenario(srv, home, ssh_backend)
        testbase.assert_equal(srv.leftover_threads, [], "the server left threads running")
        leaks = leftover_threads(before)
        testbase.assert_equal(leaks, [], "threads still running after the case: %s" % leaks)
        return


def run_embedded(scenario, **server_options):
    run_on_each_backend(EmbeddedCase(scenario, **server_options))
    return


class CaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


class CaptureRootLog:
    def __init__(self):
        self.handler = CaptureHandler()
        self._level = None
        return

    def __enter__(self):
        root_logger = logging.getLogger()
        self._level = root_logger.level
        root_logger.addHandler(self.handler)
        root_logger.setLevel(logging.DEBUG)
        return self.handler

    def __exit__(self, ex_type, ex_val, ex_tb):
        root_logger = logging.getLogger()
        root_logger.removeHandler(self.handler)
        root_logger.setLevel(self._level)
        return False


# ----------------------------------------------------------------------------------------------------------------
# run_cmd: status, stdout, stderr, stdin (process handler, POSIX)
# ----------------------------------------------------------------------------------------------------------------

def test_run_cmd_status_stdout_stderr_and_large_output():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        testbase.assert_equal(agent.run_cmd("echo hello"), (0, "hello\n", ""))
        testbase.assert_equal(agent.run_cmd("echo out; echo err >&2; exit 3", exp_status=3), (3, "out\n", "err\n"))
        status, stdout, _ = agent.run_cmd("seq 1 20000")
        expected = "".join("%d\n" % i for i in range(1, 20001))
        testbase.assert_equal((status, len(stdout)), (0, len(expected)))
        testbase.assert_equal(stdout, expected)
        status, stdout, _ = agent.run_cmd("printf 'ok\\377\\376'")
        testbase.assert_equal(stdout.encode("utf-8", "surrogateescape"), b"ok\xff\xfe")
        _, replaced, _ = agent.run_cmd("printf 'ok\\377\\376'",
                                       aspects=AspectsCmd(inactivity_timeout=30, decode_errors="replace"))
        testbase.assert_equal(replaced, "ok��")
        testbase.assert_equal(srv.authenticated_users[0], USERNAME)
        return

    run_embedded(scenario)
    return


def test_run_cmd_stdin_reaches_the_command_and_ends_with_eof():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        payload = STDIN_SECRET + "\nsecond line\n" + ("x" * 100000) + "\n"
        testbase.assert_equal(agent.run_cmd("cat", stdin=payload), (0, payload, ""))
        testbase.assert_equal(agent.run_cmd("cat; echo done", stdin=""), (0, "done\n", ""))
        # Binary data travels as base64 text and is decoded on the target (the redhat runner's binary_stdin).
        binary = bytes(range(256)) * 4
        status, stdout, _ = agent.run_cmd("base64 -d", stdin=base64.b64encode(binary).decode("ascii"))
        testbase.assert_equal((status, stdout.encode("utf-8", "surrogateescape")), (0, binary))
        return

    run_embedded(scenario)
    return


def secret_prelude(variable):
    """
        The redhat runner's SecretArg prelude (codecraftai-sysman-linux-redhat runners/ssh.py), reproduced here.
    """
    rtnval = (
        "IFS= read -r {var} && "
        "{var}=\"$(printf '%s' \"${var}\" | base64 -d && printf x)\" && "
        "{var}=\"${{{var}%x}}\""
    ).format(var=variable)
    return rtnval


def test_private_stdin_and_secret_args_stay_off_the_command_line_and_out_of_the_logs():
    """
        MYT-684/MYT-007 and the redhat SecretArg pattern: the secret is read from stdin, never part of the command the
        server runs, and never in a log line, on both backends.
    """
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        expected_b64 = base64.b64encode(STDIN_SECRET.encode("utf-8")).decode("ascii")
        compare = ('IFS= read -r pw; if [ "$pw" = "$(printf %s "$EXPECTED_B64" | base64 -d)" ]; then echo match; '
                   'else echo differ; fi')
        secret_args_command = " && ".join([
            secret_prelude("__ccai_secret_0"),
            "sh -c 'test \"$1\" = \"$2\" && echo argmatch' _ \"$__ccai_secret_0\" \"$(printf %s {} | base64 -d)\"".format(
                expected_b64)
        ])
        with CaptureRootLog() as captured:
            first = agent.run_cmd("EXPECTED_B64=%s; %s" % (expected_b64, compare), stdin=STDIN_SECRET + "\n")
            second = agent.run_cmd(secret_args_command, stdin=expected_b64 + "\n")
        testbase.assert_equal(first, (0, "match\n", ""))
        testbase.assert_equal(second, (0, "argmatch\n", ""))
        leaked_logs = [msg for msg in captured.messages if STDIN_SECRET in msg]
        testbase.assert_equal(leaked_logs, [], "log lines show the secret")
        testbase.assert_true(any("argmatch" in msg for msg in captured.messages), "the result was not logged")
        leaked_commands = [cmd for cmd in srv.exec_commands if STDIN_SECRET in cmd]
        testbase.assert_equal(leaked_commands, [], "the server saw the secret on a command line")
        testbase.assert_true("$__ccai_secret_0" in srv.exec_commands[-1])
        return

    run_embedded(scenario)
    return


SUDO_STAND_IN = "\n".join([
    "#!/bin/sh",
    "# Reads the password like 'sudo -S' (one line from stdin), then runs the rest of the command line.",
    "while [ $# -gt 0 ]; do",
    "    case \"$1\" in",
    "        -S|-n|-v) shift ;;",
    "        -p) shift; shift ;;",
    "        *) break ;;",
    "    esac",
    "done",
    "IFS= read -r given || exit 1",
    "if [ \"$given\" != \"$CCAI_SUDO_PASSWORD\" ]; then echo 'Sorry, try again.' >&2; exit 1; fi",
    "if [ $# -gt 0 ]; then exec \"$@\"; fi",
    "exit 0",
    ""
])


def test_sudo_style_password_on_stdin_with_a_stand_in():
    """
        W10 needs_run (sudo -S): the channel mechanics with a stand-in that reads the password as 'sudo -S' does.
        A right password succeeds, a wrong one returns status 1 without hanging, and a command after the password
        reads the rest of stdin.  Real sudo/PAM still needs a real host.
    """
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        bindir = os.path.join(srv.root, "bin")
        os.mkdir(bindir)
        stand_in = os.path.join(bindir, "sudo")
        with open(stand_in, "w") as stand_in_file:
            stand_in_file.write(SUDO_STAND_IN)
        os.chmod(stand_in, stat.S_IRWXU)
        prefix = "PATH={}:$PATH CCAI_SUDO_PASSWORD={} ".format(shlex.quote(bindir), shlex.quote(PASSWORD))
        agent = new_agent(srv, home, ssh_backend)
        testbase.assert_equal(agent.run_cmd(prefix + "sudo -S -p '' -v", stdin=PASSWORD + "\n"), (0, "", ""))
        start = time.monotonic()
        wrong = agent.run_cmd(prefix + "sudo -S -p '' -v", exp_status=1, stdin="wrong\n")
        testbase.assert_equal(wrong, (1, "", "Sorry, try again.\n"))
        testbase.assert_true(time.monotonic() - start < 10, "a wrong password hung")
        rest = agent.run_cmd(prefix + "sudo -S -p '' cat", stdin=PASSWORD + "\nline two\n")
        testbase.assert_equal(rest, (0, "line two\n", ""))
        return

    run_embedded(scenario)
    return


# ----------------------------------------------------------------------------------------------------------------
# Interactive sessions
# ----------------------------------------------------------------------------------------------------------------

def test_interactive_sessions_read_every_command_output():
    """
        MYT-347 / MYT-040 twins: a dumb terminal and the default vt100 pty (bash bracketed paste).
    """
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        for pty_params in ({"term": "dumb"}, None):
            session = new_session(srv, home, ssh_backend, interactive=True, pty_params=pty_params)
            with session:
                first = session.run_cmd("echo first")
                second = session.run_cmd("echo second")
                failed = session.run_cmd("false", exp_status=1)
                refused = False
                try:
                    session.run_cmd("cat", stdin=STDIN_SECRET)
                except SemanticError as xcpt:
                    # Asserting the misuse error; product code never catches SemanticError.
                    refused = STDIN_SECRET not in str(xcpt)
                after = session.run_cmd("echo still-here")
            testbase.assert_equal(first, (0, "first", ""), "pty_params=%r" % pty_params)
            testbase.assert_equal(second, (0, "second", ""))
            testbase.assert_equal(failed, (1, "", ""))
            testbase.assert_true(refused, "stdin on an interactive session was not refused")
            testbase.assert_equal(after, (0, "still-here", ""))
        return

    run_embedded(scenario)
    return


def test_session_user_and_basis_sessions():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        users = {"admin": password_credential("admin", "admin-pw")}
        session = new_session(srv, home, ssh_backend, users=users, session_user="admin")
        with session:
            testbase.assert_equal(session.run_cmd("echo as-admin"), (0, "as-admin\n", ""))
        testbase.assert_equal(srv.authenticated_users, ["admin"])

        agent = new_agent(srv, home, ssh_backend)
        with agent.open_session() as basis:
            first = basis.run_cmd("cat", stdin=STDIN_SECRET + "\n")
            with agent.open_session(basis_session=basis) as derived:
                testbase.assert_equal(derived.backend, ssh_backend)
                second = derived.run_cmd("IFS= read -r line; echo \"got ${#line}\"", stdin=STDIN_SECRET + "\n")
            third = basis.run_cmd("echo after")
        testbase.assert_equal(first, (0, STDIN_SECRET + "\n", ""))
        testbase.assert_equal(second, (0, "got %d\n" % len(STDIN_SECRET), ""))
        testbase.assert_equal(third, (0, "after\n", ""))
        return

    run_embedded(scenario, users={USERNAME: PASSWORD, "admin": "admin-pw"})
    return


# ----------------------------------------------------------------------------------------------------------------
# Files and directories
# ----------------------------------------------------------------------------------------------------------------

def test_sftp_file_push_pull_and_directory_operations():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        local_in = os.path.join(home, "in.bin")
        local_out = os.path.join(home, "out.bin")
        content = os.urandom(200000)
        with open(local_in, "wb") as in_file:
            in_file.write(content)
        os.mkdir(os.path.join(srv.root, "sub"))

        # SFTP paths are relative to the server's confined root.
        agent.file_push(local_in, "/sub/pushed.bin")
        with open(os.path.join(srv.root, "sub", "pushed.bin"), "rb") as pushed_file:
            testbase.assert_equal(pushed_file.read(), content)
        agent.file_pull("/sub/pushed.bin", local_out)
        with open(local_out, "rb") as out_file:
            testbase.assert_equal(out_file.read(), content)

        testbase.assert_equal(agent.directory_exists("/sub"), True)
        testbase.assert_equal(agent.directory_exists("/sub/pushed.bin"), False)
        testbase.assert_equal(agent.directory_exists("/missing"), False)
        testbase.assert_equal(agent.file_exists("/sub/pushed.bin"), True)
        testbase.assert_equal(agent.file_exists("/missing.bin"), False)

        listing = agent.directory("/sub")
        testbase.assert_true("pushed.bin" in str(listing), "listing: %r" % listing)
        tree = agent.directory_tree("/", depth=2)
        testbase.assert_true("sub" in str(tree) and "pushed.bin" in str(tree), "tree: %r" % tree)

        raised = None
        try:
            agent.file_pull("/missing.bin", local_out)
        except OSError as xcpt:
            raised = xcpt
        testbase.assert_true(isinstance(raised, FileNotFoundError), "pulling a missing file raised %r" % raised)
        return

    run_embedded(scenario)
    return


def test_primitive_file_operations_run_over_exec_channels():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        local_in = os.path.join(home, "in.txt")
        local_out = os.path.join(home, "out.txt")
        with open(local_in, "w") as in_file:
            in_file.write("primitive content\nline 2\n")
        remote = os.path.join(srv.root, "prim.txt")
        with agent.open_session(primitive=True) as session:
            session.file_push(local_in, remote)
            session.file_pull(remote, local_out)
            exists = session.file_exists(remote)
            dir_exists = session.directory_exists(srv.root)
            listing = session.directory(srv.root)
        with open(local_out) as out_file:
            testbase.assert_equal(out_file.read(), "primitive content\nline 2\n")
        testbase.assert_equal((exists, dir_exists), (True, True))
        testbase.assert_true("prim.txt" in str(listing), "listing: %r" % listing)
        testbase.assert_true(not any(cmd.startswith("sftp") for cmd in srv.exec_commands))
        return

    run_embedded(scenario)
    return


# ----------------------------------------------------------------------------------------------------------------
# Tunnels, jump hosts, ProxyCommand
# ----------------------------------------------------------------------------------------------------------------

def test_tunnel_forwards_to_a_loopback_service():
    def scenario(srv, home, ssh_backend):
        with LoopbackEchoServer() as echo:
            agent = new_agent(srv, home, ssh_backend)
            with agent.open_tunnel(local_port=0, remote_host="127.0.0.1", remote_port=echo.port) as tunnel:
                payload = os.urandom(70000)
                testbase.assert_equal(echo_round_trip(tunnel.local_port, payload), payload)
                testbase.assert_equal(echo_round_trip(tunnel.local_port, b"second"), b"second")
                names = [thread.name for thread in threading.enumerate()]
                testbase.assert_true("ccai-ssh-tunnel-forward" in names, "threads: %r" % names)
            testbase.assert_equal(srv.forwarded[0], ("127.0.0.1", echo.port))
        return

    run_embedded(scenario, process=PROCESS_HANDLER_SUPPORTED)
    return


def test_jump_host_tunnels_the_connection():
    def scenario(srv, home, ssh_backend):
        jump = SshJumpParams(host="127.0.0.1", credential=password_credential(), port=srv.port)
        agent = new_agent(srv, home, ssh_backend, jump=jump)
        testbase.assert_equal(agent.run_cmd("echo via-jump"), (0, "via-jump\n", ""))
        testbase.assert_equal(srv.forwarded, [("127.0.0.1", srv.port)])
        testbase.assert_equal(srv.authenticated_users, [USERNAME, USERNAME])
        return

    run_embedded(scenario, process=False)
    return


RELAY_SCRIPT = "\n".join([
    "import socket, sys, threading",
    "sock = socket.create_connection((sys.argv[1], int(sys.argv[2])))",
    "def upstream():",
    "    while True:",
    "        data = sys.stdin.buffer.read1(65536)",
    "        if not data:",
    "            break",
    "        sock.sendall(data)",
    "    sock.shutdown(socket.SHUT_WR)",
    "threading.Thread(target=upstream, name='relay-upstream', daemon=True).start()",
    "while True:",
    "    data = sock.recv(65536)",
    "    if not data:",
    "        break",
    "    sys.stdout.buffer.write(data)",
    "    sys.stdout.buffer.flush()",
    ""
])


def test_proxy_command_carries_the_connection():
    if os.name != "posix":
        raise SkipError("The ProxyCommand relay test needs a POSIX host (it waits on pipes with select()).")

    def scenario(srv, home, ssh_backend):
        script = os.path.join(home, "relay.py")
        with open(script, "w") as script_file:
            script_file.write(RELAY_SCRIPT)
        command = " ".join(shlex.quote(part.replace("\\", "/"))
                           for part in [sys.executable, "-I", script, "127.0.0.1", str(srv.port)])
        agent = new_agent(srv, home, ssh_backend, jump=command)
        testbase.assert_equal(agent.run_cmd("echo via-proxy"), (0, "via-proxy\n", ""))
        return

    run_embedded(scenario, process=False)
    return


def test_a_refused_channel_is_a_channel_error():
    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        client = agent._create_client()
        try:
            raised = None
            try:
                get_ssh_backend(ssh_backend).open_direct_tcpip(client, ("192.0.2.1", 9), ("127.0.0.1", 0),
                                                               aspects=E2E_ASPECTS)
            except Exception as xcpt:
                raised = xcpt
        finally:
            client.close()
        testbase.assert_true(isinstance(raised, SshChannelOpenError), "a refused channel raised %r" % raised)
        testbase.assert_true(isinstance(raised, ConnectionError) and raised.code is not None)
        return

    run_embedded(scenario, process=False)
    return


# ----------------------------------------------------------------------------------------------------------------
# Host keys
# ----------------------------------------------------------------------------------------------------------------

def host_key_rejection(ssh_backend):
    rtnval = SshHostKeyError
    return rtnval


def test_host_keys_are_verified_by_default():
    def scenario(srv, home, ssh_backend):
        empty = os.path.join(home, "empty_known_hosts")
        with open(empty, "w") as empty_file:
            empty_file.write("")
        unknown = SshAgent("127.0.0.1", password_credential(), port=srv.port, known_hosts_path=empty,
                           aspects=E2E_ASPECTS, backend=ssh_backend)
        rejected = False
        try:
            unknown.run_cmd("echo should-not-run")
        except host_key_rejection(ssh_backend):
            rejected = True
        testbase.assert_true(rejected, "an unknown host key was accepted by default")

        changed = os.path.join(home, "changed_known_hosts")
        other_key = SshEd25519Key()
        name = "[127.0.0.1]:{}".format(srv.port)
        with open(changed, "w") as changed_file:
            changed_file.write("{} {} {}\n".format(name, other_key.get_name(),
                                                   base64.b64encode(bytes(other_key.as_bytes())).decode("ascii")))
        changed_agent = SshAgent("127.0.0.1", password_credential(), port=srv.port, known_hosts_path=changed,
                                 aspects=E2E_ASPECTS, backend=ssh_backend)
        rejected = False
        try:
            changed_agent.run_cmd("echo should-not-run")
        except host_key_rejection(ssh_backend):
            rejected = True
        testbase.assert_true(rejected, "a changed host key was accepted")
        testbase.assert_equal(srv.authenticated_users, [], "credentials were sent to an untrusted host")
        testbase.assert_equal(srv.exec_commands, [])

        known = new_agent(srv, home, ssh_backend)
        testbase.assert_equal(known.run_cmd("echo known"), (0, "known\n", ""))
        opted_out = SshAgent("127.0.0.1", password_credential(), port=srv.port, verify_host_keys=False,
                             aspects=E2E_ASPECTS, backend=ssh_backend)
        testbase.assert_equal(opted_out.run_cmd("echo opted-out"), (0, "opted-out\n", ""))
        return

    run_embedded(scenario, process=False)
    return


# ----------------------------------------------------------------------------------------------------------------
# Authentication
# ----------------------------------------------------------------------------------------------------------------

def test_key_authentication_with_keyfile_keyraw_and_passphrase():
    def scenario(srv, home, ssh_backend):
        keydir = os.path.join(home, "keys")
        os.mkdir(keydir)
        for label in CLIENT_KEY_TYPES:
            path, _ = write_client_key(keydir, label)
            agent = new_agent(srv, home, ssh_backend, credential=SshCredential(
                identifier=label, categories=["ssh"], username=USERNAME, keyfile=path))
            testbase.assert_equal(agent.run_cmd("echo " + label), (0, label + "\n", ""), "keyfile " + label)

        enc_path, _ = write_client_key(keydir, "ed25519", passphrase=KEY_PASSPHRASE)
        agent = new_agent(srv, home, ssh_backend, credential=SshCredential(
            identifier="enc", categories=["ssh"], username=USERNAME, keyfile=enc_path, keypasswd=KEY_PASSPHRASE))
        testbase.assert_equal(agent.run_cmd("echo encrypted"), (0, "encrypted\n", ""))

        agent = new_agent(srv, home, ssh_backend, credential=SshCredential(
            identifier="raw", categories=["ssh"], username=USERNAME, keyraw=private_key_text("ecdsa")))
        testbase.assert_equal(agent.run_cmd("echo raw"), (0, "raw\n", ""))
        testbase.assert_equal(set(srv.auth_methods), {"publickey"})
        return

    authorized = [write_line for write_line in (_public_line(label) for label in CLIENT_KEY_TYPES)]
    run_embedded(scenario, process=False, authorized_keys=authorized, allowed_auths=("publickey",))
    return


def _public_line(label):
    from ccai.testshared.fakes.ssh_test_keys import public_key_line
    rtnval = public_key_line(label)
    return rtnval


def auth_rejection(ssh_backend):
    rtnval = SshAuthenticationError
    return rtnval


def test_password_and_keyboard_interactive_authentication():
    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        testbase.assert_equal(agent.run_cmd("whoami"), (0, USERNAME + "\n", ""))

        wrong = new_agent(srv, home, ssh_backend, credential=password_credential(password="wrong-password"))
        raised = None
        try:
            wrong.run_cmd("whoami")
        except Exception as xcpt:
            raised = xcpt
        testbase.assert_true(isinstance(raised, auth_rejection(ssh_backend)), "a wrong password raised %r" % raised)
        testbase.assert_true("wrong-password" not in str(raised) and PASSWORD not in str(raised))
        return

    run_embedded(scenario, process=False, allowed_auths=("password",))

    def kbd_scenario(srv, home, ssh_backend):
        # A server that only offers keyboard-interactive: the password answers its single prompt (protocol-ssh's
        # password_fallback).
        agent = new_agent(srv, home, ssh_backend)
        testbase.assert_equal(agent.run_cmd("echo kbd"), (0, "kbd\n", ""))
        testbase.assert_equal(srv.auth_methods, ["keyboard-interactive"])
        return

    # A password -> keyboard-interactive fallback may send a second SSH_MSG_SERVICE_REQUEST ("ssh-userauth"), which
    # OpenSSH accepts; protocol-ssh's embedded server accepts it since 1.10.1 (found by this test, D67).
    run_on_each_backend(EmbeddedCase(kbd_scenario, process=False, allowed_auths=("keyboard-interactive",)))
    return


def test_ssh_agent_authentication_only_when_allowed():
    if os.name != "posix" or shutil.which("ssh-agent") is None or shutil.which("ssh-add") is None:
        raise SkipError("ssh-agent and ssh-add are needed for the agent authentication test.")
    from ccai.testshared.fakes.openssh_sshd import OpenSshUnavailable, SshAgentProcess

    keydir = tempfile.mkdtemp(prefix="ccai-agentkey-")
    try:
        key_path, key_line = write_client_key(keydir, "ed25519")
        agent_process = SshAgentProcess(None, key_path)
        try:
            agent_process.start()
        except OpenSshUnavailable as xcpt:
            raise SkipError(str(xcpt)) from None
        try:
            def scenario(srv, home, ssh_backend):
                os.environ["SSH_AUTH_SOCK"] = agent_process.socket_path
                try:
                    agent = new_agent(srv, home, ssh_backend, credential=SshCredential(
                        identifier="agent", categories=["ssh"], username=USERNAME, allow_agent=True))
                    testbase.assert_equal(agent.run_cmd("echo agent"), (0, "agent\n", ""))
                    # Without allow_agent and with a password the server refuses, the agent is not offered.
                    denied = new_agent(srv, home, ssh_backend, credential=password_credential(password="not-it"))
                    raised = None
                    try:
                        denied.run_cmd("echo should-not-run")
                    except Exception as xcpt:
                        raised = xcpt
                    testbase.assert_true(isinstance(raised, SshAuthenticationError), repr(raised))
                finally:
                    os.environ.pop("SSH_AUTH_SOCK", None)
                return

            run_embedded(scenario, process=False, authorized_keys=[key_line], allowed_auths=("publickey", "password"))
        finally:
            agent_process.stop()
    finally:
        shutil.rmtree(keydir, ignore_errors=True)
    return


def test_a_credential_without_any_method_is_a_configuration_error():
    def scenario(srv, home, ssh_backend):
        raised = False
        try:
            new_agent(srv, home, ssh_backend, credential=SshCredential(identifier="none", categories=["ssh"],
                                                                         username=USERNAME))
        except ConfigurationError:
            raised = True
        testbase.assert_true(raised)
        return

    run_embedded(scenario, process=False)
    return


# ----------------------------------------------------------------------------------------------------------------
# Timeouts, retries, reboot
# ----------------------------------------------------------------------------------------------------------------

def test_inactivity_timeout_comes_from_the_aspects():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        agent = new_agent(srv, home, ssh_backend)
        start = time.monotonic()
        raised = None
        try:
            agent.run_cmd("sleep 20", aspects=AspectsCmd(inactivity_timeout=1, inactivity_interval=0.05,
                                                         logging_pattern=LoggingPattern.FAILURE_ONLY))
        except TimeoutError as xcpt:
            raised = xcpt
        elapsed = time.monotonic() - start
        testbase.assert_true(raised is not None, "no TimeoutError")
        testbase.assert_true(elapsed < 10, "the 1 s inactivity timeout took %.1f s" % elapsed)
        testbase.assert_equal(agent.run_cmd("echo next"), (0, "next\n", ""))
        return

    run_embedded(scenario)
    return


def closed_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
        rtnval = probe.getsockname()[1]
    finally:
        probe.close()
    return rtnval


def test_connection_retries_come_from_the_aspects():
    def case(ssh_backend):
        port = closed_port()
        with private_home() as home:
            # Windows answers a connect to a closed loopback port only after ~2 s (it retries the SYN after the RST),
            # Linux and macOS at once.  The native backend bounds each TCP connect by connection_timeout, so the
            # window must be longer than that delay for the attempts to end in ConnectionRefusedError (retried)
            # rather than in a TimeoutError (not retried, as with paramiko).
            retrying = AspectsCmd(connection_timeout=5, connection_interval=0.1,
                                  allowed_connection_exceptions=sshaspects.UNDER_CONSTRUCTION_SSH_ALLOWED_EXCEPTIONS)
            agent = SshAgent("127.0.0.1", password_credential(), port=port, verify_host_keys=False, aspects=retrying,
                             backend=ssh_backend)
            start = time.monotonic()
            raised = None
            try:
                agent.run_cmd("echo nothing", aspects=retrying)
            except ConnectionError as xcpt:
                raised = xcpt
            elapsed = time.monotonic() - start
            testbase.assert_true(raised is not None, "no ConnectionError after the retries")
            testbase.assert_true(4.9 <= elapsed < 30, "the retries took %.1f s" % elapsed)
            testbase.assert_true(type(raised.__cause__) in sshaspects.UNDER_CONSTRUCTION_SSH_ALLOWED_EXCEPTIONS,
                                 repr(raised.__cause__))

            once = SshAgent("127.0.0.1", password_credential(), port=port, verify_host_keys=False,
                            aspects=E2E_ASPECTS, backend=ssh_backend)
            raised = None
            try:
                once.run_cmd("echo nothing")
            except OSError as xcpt:
                raised = xcpt
            testbase.assert_true(raised is not None, "a refused connection did not raise an OSError")
            del home
        return

    run_on_each_backend(case)
    return


class FastClock:
    """
        Stands in for the 'time' module of sshagent during reboot(): no real sleeping.
    """

    def __init__(self):
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def time(self):
        return time.time()


def test_reboot_drops_the_session_and_the_agent_waits_for_the_host():
    """
        The server drops the connection on 'reboot' (it never reboots anything).  A session reports the closure;
        an agent reconnects and verifies the host is back.
    """
    def scenario(srv, home, ssh_backend):
        session = new_session(srv, home, ssh_backend)
        raised = False
        with session:
            try:
                session.reboot()
            except UnExpectedSessionClosureError:
                raised = True
        testbase.assert_true(raised, "the session did not report the closure")

        agent = new_agent(srv, home, ssh_backend)
        saved = sshagent.time
        clock = FastClock()
        sshagent.time = clock
        try:
            agent.reboot(aspects=AspectsCmd(completion_timeout=30, inactivity_timeout=10))
        finally:
            sshagent.time = saved
        testbase.assert_equal(clock.sleeps[0], 30)
        testbase.assert_true(srv.exec_commands.count("reboot") == 2, srv.exec_commands)
        return

    run_embedded(scenario, process=False)
    return


# ----------------------------------------------------------------------
# Streaming output: run_cmd(on_output=, on_error=) (interop 2.1.0)
# ----------------------------------------------------------------------
def _python_command(program):
    rtnval = "{} -c {}".format(shlex.quote(sys.executable), shlex.quote(program))
    return rtnval


def test_run_cmd_streams_output_while_the_command_runs():
    """
        The first chunk reaches on_output while the command is still running: the command only finishes once the
        callback has created the marker file it waits for.
    """
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        marker = os.path.join(home, "streamed-marker")
        program = (
            "import os, sys, time\n"
            "print('first', flush=True)\n"
            "end = time.monotonic() + 20\n"
            "while not os.path.exists({marker!r}) and time.monotonic() < end:\n"
            "    time.sleep(0.02)\n"
            "print('second' if os.path.exists({marker!r}) else 'not-streamed', flush=True)\n"
        ).format(marker=marker)
        chunks = []

        def on_output(text):
            chunks.append(text)
            if not os.path.exists(marker):
                with open(marker, "w") as marker_file:
                    marker_file.write("x")
            return

        agent = new_agent(srv, home, ssh_backend)
        status, stdout, stderr = agent.run_cmd(_python_command(program), on_output=on_output)
        testbase.assert_equal((status, stdout, stderr), (0, "first\nsecond\n", ""))
        testbase.assert_equal("".join(chunks), stdout)
        testbase.assert_true(chunks[0].startswith("first"), repr(chunks))
        return

    run_embedded(scenario)
    return


def test_streamed_chunks_keep_characters_whole_and_separate_the_streams():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        program = ("import sys\n"
                   "sys.stdout.write('\\u00e9\\u20ac' * 3000)\n"
                   "sys.stdout.flush()\n"
                   "sys.stderr.write('err-\\u00fc' * 500)\n")
        out_chunks, err_chunks = [], []
        agent = new_agent(srv, home, ssh_backend)
        status, stdout, stderr = agent.run_cmd(_python_command(program), on_output=out_chunks.append,
                                               on_error=err_chunks.append)
        testbase.assert_equal(status, 0, stderr)
        testbase.assert_equal(stdout, "é€" * 3000)
        testbase.assert_equal(stderr, "err-ü" * 500)
        testbase.assert_equal("".join(out_chunks), stdout)
        testbase.assert_equal("".join(err_chunks), stderr)
        testbase.assert_true(len(out_chunks) > 1, "the output was not delivered in chunks")
        for chunk in out_chunks + err_chunks:
            testbase.assert_false(any(0xD800 <= ord(ch) <= 0xDFFF for ch in chunk), "a character was split")
        return

    run_embedded(scenario)
    return


def test_streamed_chunks_use_the_decode_error_handler_of_the_aspects():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        command = _python_command("import sys; sys.stdout.buffer.write(b'a\\xffb'); sys.stdout.flush()")
        agent = new_agent(srv, home, ssh_backend)
        lossless = []
        testbase.assert_equal(agent.run_cmd(command, on_output=lossless.append)[1], "a\udcffb")
        testbase.assert_equal("".join(lossless), "a\udcffb")
        replaced = []
        replace_aspects = AspectsCmd(connection_timeout=20, inactivity_timeout=30, completion_timeout=60,
                                     decode_errors="replace")
        testbase.assert_equal(agent.run_cmd(command, aspects=replace_aspects, on_output=replaced.append)[1],
                              "a�b")
        testbase.assert_equal("".join(replaced), "a�b")
        return

    run_embedded(scenario)
    return


def test_a_failing_output_callback_stops_the_command_and_propagates():
    _require_process_handler()

    class CallbackStop(Exception):
        pass

    def scenario(srv, home, ssh_backend):
        def on_output(text):
            raise CallbackStop(text)

        agent = new_agent(srv, home, ssh_backend)
        with testbase.raises(CallbackStop):
            agent.run_cmd("echo hello; sleep 30", on_output=on_output)
        testbase.assert_equal(agent.run_cmd("echo after"), (0, "after\n", ""))
        return

    run_embedded(scenario)
    return


def test_output_callbacks_must_be_callable():
    agent = SshAgent("127.0.0.1", password_credential())
    for kwargs in ({"on_output": "not callable"}, {"on_error": 42}):
        raised = None
        try:
            agent.run_cmd("true", **kwargs)
        except SemanticError as xcpt:
            # Asserting the misuse error; product code never catches SemanticError.
            raised = xcpt
        testbase.assert_true(raised is not None, "a non-callable %r was accepted" % kwargs)
    return


def test_sessions_stream_and_interactive_sessions_deliver_once():
    _require_process_handler()

    def scenario(srv, home, ssh_backend):
        chunks = []
        with new_session(srv, home, ssh_backend) as session:
            result = session.run_cmd("echo one; echo two 1>&2", on_output=chunks.append, on_error=chunks.append)
        testbase.assert_equal(result, (0, "one\n", "two\n"))
        testbase.assert_equal(sorted(chunks), ["one\n", "two\n"])

        delivered = []
        with new_session(srv, home, ssh_backend, interactive=True, pty_params={"term": "dumb"}) as session:
            result = session.run_cmd("echo interactive", on_output=delivered.append)
        testbase.assert_equal(result, (0, "interactive", ""))
        testbase.assert_equal(delivered, ["interactive"])
        return

    run_embedded(scenario)
    return

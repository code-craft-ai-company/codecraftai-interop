import ccai.testbase as testbase
from ccai.credentials.sshcredential import SshCredential
from ccai.interop.protocols.ssh.sshsession import SshSession
from ccai.interop.protocols.ssh.sshconst import INTERACTIVE_PROMPT
from ccai.interop.aspects import AspectsCmd
from ccai.interop.protocols.ssh.sshbase import SshBase
from ccai.interop.protocols.ssh import sshsession
from ccai.testbase.mocking import create_class_patch, create_module_patch
from ccai.errors.exceptions import SemanticError, SkipError
import socket

from ccai.interop.protocols.ssh.backends import paramikobackend
from ccai.interop.protocols.ssh.backends.nativesshchannel import NativeSshChannel
from ccai.testshared.fakes.fake_native_channel import FakeNativeChannel
from ccai.testshared.fakes.loopback_sshd import LOOPBACK_SSHD_SUPPORTED, LoopbackSshServer
from ccai.testshared.fakes.fake_ssh_exec import FakeExecChannel, make_fake_exec_client
from ccai.testshared.sshbackendcases import SSH_TEST_BACKENDS, run_on_each_backend
from ccai.interop.protocols.ssh.sshagent import SshAgent

# Every test of this module that builds an SshSession runs on both backends (W12 P2).  The loopback tests drive
# each client backend against the paramiko loopback server; test_embedded_sshd.py runs the same scenarios against
# protocol-ssh's server.  _contains_interactive_prompt is a pure text check with no backend.


class DummyClient:
    def __init__(self, transport=None):
        self.transport = transport
        self.closed = False

    def get_transport(self):
        return self.transport

    def close(self):
        self.closed = True
        return


class DummyTransport:
    def __init__(self, channel):
        self.channel = channel
        self.open_calls = []

    def is_active(self):
        return True

    def open_session(self, timeout=None):
        self.open_calls.append(timeout)
        return self.channel


class DummyBuffer:
    def __init__(self):
        self.calls = 0

    def read(self, _size, _timeout):
        self.calls += 1
        raise paramikobackend.paramiko.buffered_pipe.PipeTimeout()


class DummyChannel:
    def __init__(self):
        self.in_buffer = DummyBuffer()
        self.in_stderr_buffer = DummyBuffer()
        self.calls = []

    def get_pty(self, **kwargs):
        self.calls.append(("get_pty", kwargs))

    def invoke_shell(self):
        self.calls.append(("invoke_shell",))

    def sendall(self, data):
        self.calls.append(("sendall", data))


def make_dummy_channel(ssh_backend):
    """
        The interactive channel of the dummy transport: DummyChannel (paramiko-shaped, every read times out at
        once), or a non-blocking FakeNativeChannel in the native backend's NativeSshChannel.
    """
    if ssh_backend == "paramiko":
        rtnval = DummyChannel()
    else:
        rtnval = NativeSshChannel(FakeNativeChannel(blocking=False))
    return rtnval


def recorded_calls(channel):
    if isinstance(channel, NativeSshChannel):
        rtnval = channel.native.calls
    else:
        rtnval = channel.calls
    return rtnval


def make_session(interactive=False, basis=None, backend=None):
    cred = SshCredential(identifier="id", categories=["ssh"], username="u", password="p")
    with create_module_patch(socket, "gethostbyname") as gh:
        gh.configure(return_value="127.0.0.1")
        sess = SshSession("host", cred, interactive=interactive, basis_session=basis, backend=backend)
    return sess


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_enter_non_interactive_sets_runner(ssh_backend) -> None:
    session = make_session(backend=ssh_backend)
    dummy = DummyClient()
    calls = []
    session._create_client = lambda: (calls.append(1) or dummy)

    result = session.__enter__()

    testbase.assert_equal(calls, [1])
    testbase.assert_equal(result, session)
    testbase.assert_equal(session._ssh_client, dummy)
    testbase.assert_equal(session._ssh_runner, dummy)
    return


# The pty request the native channel passes on for get_pty() without arguments (protocol-ssh's defaults, the same
# values as paramiko's).
NATIVE_DEFAULT_PTY = {"term": "vt100", "width": 80, "height": 24, "width_pixels": 0, "height_pixels": 0}


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_enter_interactive_uses_channel(ssh_backend) -> None:
    chan = make_dummy_channel(ssh_backend)
    trans = DummyTransport(chan)
    client = DummyClient(trans)
    session = make_session(interactive=True, backend=ssh_backend)
    session._create_client = lambda: client

    session.__enter__()

    testbase.assert_equal(session._ssh_runner, chan)
    testbase.assert_equal(trans.open_calls, [session._aspects.inactivity_timeout])
    expected = [
        ("get_pty", {} if ssh_backend == "paramiko" else NATIVE_DEFAULT_PTY),
        ("invoke_shell",),
        ("sendall", f"export PS1={INTERACTIVE_PROMPT}\n"),
    ]
    testbase.assert_equal(recorded_calls(chan), expected)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_close_closes_owned_client(ssh_backend) -> None:
    session = make_session(backend=ssh_backend)
    client = DummyClient()
    session._ssh_client = client

    session.close()

    testbase.assert_equal(client.closed, True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_close_shared_does_not_close(ssh_backend) -> None:
    basis = make_session(backend=ssh_backend)
    client = DummyClient()
    basis._ssh_client = client
    session = make_session(basis=basis, backend=ssh_backend)
    session._ssh_client = client

    session.close()

    testbase.assert_equal(client.closed, False)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_exit_calls_close_and_returns_false(ssh_backend) -> None:
    session = make_session(backend=ssh_backend)
    calls = []
    session.close = lambda: calls.append(1)

    handled = session.__exit__(None, None, None)

    testbase.assert_equal(calls, [1])
    testbase.assert_equal(handled, False)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_run_cmd_delegates_to__run_cmd(ssh_backend) -> None:
    session = make_session(backend=ssh_backend)
    session._ssh_runner = object()
    called = []

    def run(runner, command, exp_status=0, user=None, pty_params=None, aspects=None):
        if aspects is None:
            aspects = session._aspects
        called.append((runner, command, exp_status, user, pty_params, isinstance(aspects, AspectsCmd)))
        return 0, "out", "err"

    session._run_cmd = run
    status, stdout, stderr = session.run_cmd("cmd", user="u")

    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout, "out")
    testbase.assert_equal(stderr, "err")
    runner, command, exp_status, user, pty_params, aspects_is_cmd = called[0]
    testbase.assert_equal(runner, session._ssh_runner)
    testbase.assert_equal(command, "cmd")
    testbase.assert_equal(exp_status, 0)
    testbase.assert_equal(user, "u")
    testbase.assert_equal(pty_params, None)
    testbase.assert_equal(aspects_is_cmd, True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_directory_methods_delegate_to_base(ssh_backend) -> None:
    session = make_session(backend=ssh_backend)
    session._ssh_client = object()
    calls = []
    session._directory = lambda c, p: calls.append(("dir", c, p)) or {}
    session._directory_exists = lambda c, p: calls.append(("exists", c, p)) or True
    session._directory_tree = lambda c, p, depth=1: calls.append(("tree", c, p, depth)) or {}
    session._file_exists = lambda c, p: calls.append(("fexists", c, p)) or False
    session._file_pull = lambda c, rp, lp: calls.append(("pull", c, rp, lp))
    session._file_push = lambda c, lp, rp: calls.append(("push", c, lp, rp))
    session._get_home_directory = lambda aspects=None: "home"

    session.directory("/tmp")
    session.directory_exists("/tmp")
    session.directory_tree("/tmp", depth=2)
    session.file_exists("/tmp/f")
    session.file_pull("/tmp/f", "/l")
    session.file_push("/l", "/tmp/f")
    home = session.get_home_directory()

    testbase.assert_equal(home, "home")
    expected_calls = [
        ("dir", session._ssh_client, "/tmp"),
        ("exists", session._ssh_client, "/tmp"),
        ("tree", session._ssh_client, "/tmp", 2),
        ("fexists", session._ssh_client, "/tmp/f"),
        ("pull", session._ssh_client, "/tmp/f", "/l"),
        ("push", session._ssh_client, "/l", "/tmp/f"),
    ]
    testbase.assert_equal(calls, expected_calls)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_open_session_with_basis_session(ssh_backend) -> None:
    base = make_session(backend=ssh_backend)
    aspects = AspectsCmd(connection_timeout=1)
    with create_module_patch(socket, "gethostbyname") as gh:
        gh.configure(return_value="127.0.0.1")
        session = base.open_session(pty_params={"x": 1}, interactive=True, basis_session=base, aspects=aspects)

    testbase.assert_equal(session._host, base._host)
    testbase.assert_equal(session._basis_session, base)
    testbase.assert_equal(session._pty_params, {"x": 1})
    testbase.assert_equal(session._interactive, True)
    testbase.assert_equal(session._aspects.connection_timeout, 1)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_create_client_uses_basis(ssh_backend) -> None:
    basis = make_session(backend=ssh_backend)
    dummy = DummyClient(DummyTransport(make_dummy_channel(ssh_backend)))
    basis._ssh_client = dummy
    session = make_session(basis=basis, backend=ssh_backend)

    client = session._create_client()

    testbase.assert_equal(client, dummy)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_create_client_calls_base(ssh_backend) -> None:
    session = make_session(backend=ssh_backend)
    dummy = DummyClient()
    called = []

    def base_create(*_args, **kwargs):
        session_user = kwargs.get("session_user")
        called.append(session_user)
        return dummy

    with create_class_patch(SshBase, "_create_client") as cp:
        cp.configure(side_effect=base_create)
        client = session._create_client()

    testbase.assert_equal(client, dummy)
    testbase.assert_equal(called, [None])
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_uses_interactive_helpers(ssh_backend) -> None:
    session = make_session(interactive=True, backend=ssh_backend)
    chan = object()
    with create_module_patch(sshsession, "ssh_execute_command_in_channel") as ceic:
        with create_module_patch(sshsession, "ssh_execute_command") as ce:
            ceic.configure(return_value=(0, "out", ""))
            ce.configure(return_value=(1, "", ""))
            status, stdout, _ = session._ssh_execute_command(chan, "cmd")
    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout, "out")
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_non_interactive(ssh_backend) -> None:
    session = make_session(interactive=False, backend=ssh_backend)
    client = object()
    with create_module_patch(sshsession, "ssh_execute_command_in_channel") as ceic:
        with create_module_patch(sshsession, "ssh_execute_command") as ce:
            ce.configure(return_value=(1, "out", ""))
            ceic.configure(return_value=(0, "", ""))
            status, stdout, _ = session._ssh_execute_command(client, "cmd")
    testbase.assert_equal(status, 1)
    testbase.assert_equal(stdout, "out")
    return


# ----------------------------------------------------------------------------------------------
# Loopback tests: an in-process paramiko server on 127.0.0.1 (see ccai.testshared.fakes.loopback_sshd).
# ----------------------------------------------------------------------------------------------
LOOPBACK_ASPECTS = AspectsCmd(inactivity_timeout=30, completion_timeout=60)


def _loopback_cred(username="tester", password="pw"):
    rtnval = SshCredential(identifier=username, categories=["ssh"], username=username, password=password)
    return rtnval


def _require_loopback_sshd():
    if not LOOPBACK_SSHD_SUPPORTED:
        raise SkipError("The loopback SSH server needs a POSIX host (pty).")
    return


def test_session_user_credential_is_used_to_authenticate() -> None:
    """
        MYT-346: a session created with session_user authenticates with that user's credential.
    """
    _require_loopback_sshd()

    def case(ssh_backend):
        users = {"tester": "pw", "admin": "apw"}
        with LoopbackSshServer(users=users) as srv:
            session = SshSession("127.0.0.1", _loopback_cred(), users={"admin": _loopback_cred("admin", "apw")}, port=srv.port,
                                 session_user="admin", verify_host_keys=False, aspects=LOOPBACK_ASPECTS, backend=ssh_backend)
            with session:
                session.run_cmd("true", aspects=LOOPBACK_ASPECTS)
            authenticated = list(srv.authenticated_users)
        testbase.assert_equal(authenticated, ["admin"])
        return

    run_on_each_backend(case)
    return


def test_first_interactive_command_returns_its_own_output() -> None:
    """
        MYT-347: the interactive initialisation waits for the new prompt, not the tty echo of 'export PS1=',
        so every command reads its own output.
    """
    _require_loopback_sshd()

    def case(ssh_backend):
        with LoopbackSshServer() as srv:
            session = SshSession("127.0.0.1", _loopback_cred(), port=srv.port, interactive=True, pty_params={"term": "dumb"},
                                 verify_host_keys=False, aspects=LOOPBACK_ASPECTS, backend=ssh_backend)
            with session:
                first = session.run_cmd("echo first", aspects=LOOPBACK_ASPECTS)
                second = session.run_cmd("echo second", aspects=LOOPBACK_ASPECTS)
                failed = session.run_cmd("false", exp_status=1, aspects=LOOPBACK_ASPECTS)
        testbase.assert_equal(first, (0, "first", ""))
        testbase.assert_equal(second, (0, "second", ""))
        testbase.assert_equal(failed, (1, "", ""))
        return

    run_on_each_backend(case)
    return


def test_interactive_session_on_default_vt100_pty() -> None:
    """
        MYT-040: on paramiko's default vt100 pty (bracketed paste mode in bash >= 5.1) status and output
        are read correctly.
    """
    _require_loopback_sshd()

    def case(ssh_backend):
        with LoopbackSshServer() as srv:
            session = SshSession("127.0.0.1", _loopback_cred(), port=srv.port, interactive=True,
                                 verify_host_keys=False, aspects=LOOPBACK_ASPECTS, backend=ssh_backend)
            with session:
                result = session.run_cmd("true", aspects=LOOPBACK_ASPECTS)
                echoed = session.run_cmd("echo hello", aspects=LOOPBACK_ASPECTS)
        testbase.assert_equal(result, (0, "", ""))
        testbase.assert_equal(echoed, (0, "hello", ""))
        return

    run_on_each_backend(case)
    return


def test_contains_interactive_prompt_ignores_the_ps1_echo() -> None:
    """
        MYT-347: the echo of 'export PS1=<prompt>' does not count as the prompt.
    """
    echo_only = b"$ export PS1=" + INTERACTIVE_PROMPT.encode() + b"\r\n"
    testbase.assert_equal(SshSession._contains_interactive_prompt(echo_only), False)
    testbase.assert_equal(SshSession._contains_interactive_prompt(echo_only + INTERACTIVE_PROMPT.encode()), True)
    testbase.assert_equal(SshSession._contains_interactive_prompt(INTERACTIVE_PROMPT.encode()), True)
    return



# ----------------------------------------------------------------------------------------------
# W10 (MYT-684, MYT-007): SshSession.run_cmd(stdin=...)
# ----------------------------------------------------------------------------------------------
STDIN_SECRET = "s3cr3t-session-pw"


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_run_cmd_passes_stdin_to__run_cmd(ssh_backend) -> None:
    session = make_session(backend=ssh_backend)
    session._ssh_runner = object()
    called = []

    def run(runner, command, exp_status=0, user=None, pty_params=None, aspects=None, *, stdin=None):
        called.append((runner, command, stdin))
        return 0, "", ""

    session._run_cmd = run
    session.run_cmd("sudo -S -v", stdin=STDIN_SECRET + "\n")
    testbase.assert_equal(called, [(session._ssh_runner, "sudo -S -v", STDIN_SECRET + "\n")])
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_non_interactive_session_writes_stdin_to_an_exec_channel(ssh_backend) -> None:
    session = make_session(interactive=False, backend=ssh_backend)
    channel = FakeExecChannel()
    session._ssh_runner = make_fake_exec_client(ssh_backend, channel)
    status, stdout, _ = session.run_cmd("cat", stdin=STDIN_SECRET + "\n",
                                        aspects=AspectsCmd(inactivity_timeout=5, inactivity_interval=0.01))
    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout, STDIN_SECRET + "\n")
    testbase.assert_equal(bytes(channel.sent), (STDIN_SECRET + "\n").encode("utf-8"))
    testbase.assert_equal(channel.write_shut, True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_interactive_session_refuses_stdin(ssh_backend) -> None:
    session = make_session(interactive=True, backend=ssh_backend)
    chan = make_dummy_channel(ssh_backend)
    session._ssh_runner = chan
    raised = None
    with create_module_patch(sshsession, "ssh_execute_command_in_channel") as ceic:
        ceic.configure(return_value=(0, "", ""))
        try:
            session.run_cmd("sudo -S -v", stdin=STDIN_SECRET)
        except SemanticError as xcpt:
            raised = xcpt
        testbase.assert_equal(ceic.call_count, 0)
    testbase.assert_true(raised is not None, "stdin on an interactive session was not refused")
    testbase.assert_true("interactive" in str(raised), "unclear error: %s" % raised)
    testbase.assert_true(STDIN_SECRET not in str(raised), "the error shows the stdin")
    testbase.assert_equal(recorded_calls(chan), [])
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_interactive_session_execute_never_drops_stdin(ssh_backend) -> None:
    session = make_session(interactive=True, backend=ssh_backend)
    raised = False
    with create_module_patch(sshsession, "ssh_execute_command_in_channel") as ceic:
        ceic.configure(return_value=(0, "", ""))
        try:
            session._ssh_execute_command(object(), "sudo -S -v", stdin=STDIN_SECRET)
        except SemanticError:
            raised = True
        testbase.assert_equal(ceic.call_count, 0)
    testbase.assert_equal(raised, True)
    return


def test_loopback_session_and_basis_session_run_cmd_with_stdin() -> None:
    """
        The consumer pattern: agent.open_session(basis_session=...) used as a context manager, then
        run_cmd(..., stdin=...) on its exec channels.
    """
    _require_loopback_sshd()

    def case(ssh_backend):
        with LoopbackSshServer() as srv:
            agent = SshAgent("127.0.0.1", _loopback_cred(), port=srv.port, verify_host_keys=False, aspects=LOOPBACK_ASPECTS, backend=ssh_backend)
            with agent.open_session() as session:
                first = session.run_cmd("cat", stdin=STDIN_SECRET + "\n", aspects=LOOPBACK_ASPECTS)
                with agent.open_session(basis_session=session) as derived:
                    second = derived.run_cmd("IFS= read -r line; echo \"got ${#line}\"", stdin=STDIN_SECRET + "\n", aspects=LOOPBACK_ASPECTS)
                third = session.run_cmd("echo after", aspects=LOOPBACK_ASPECTS)
        testbase.assert_equal(first, (0, STDIN_SECRET + "\n", ""))
        testbase.assert_equal(second, (0, "got %d\n" % len(STDIN_SECRET), ""))
        testbase.assert_equal(third, (0, "after\n", ""))
        return

    run_on_each_backend(case)
    return


def test_loopback_interactive_session_refuses_stdin_and_stays_usable() -> None:
    _require_loopback_sshd()

    def case(ssh_backend):
        with LoopbackSshServer() as srv:
            session = SshSession("127.0.0.1", _loopback_cred(), port=srv.port, interactive=True, pty_params={"term": "dumb"},
                                 verify_host_keys=False, aspects=LOOPBACK_ASPECTS, backend=ssh_backend)
            with session:
                raised = False
                try:
                    session.run_cmd("cat", stdin=STDIN_SECRET, aspects=LOOPBACK_ASPECTS)
                except SemanticError:
                    raised = True
                after = session.run_cmd("echo still-here", aspects=LOOPBACK_ASPECTS)
        testbase.assert_equal(raised, True)
        testbase.assert_equal(after, (0, "still-here", ""))
        return

    run_on_each_backend(case)
    return

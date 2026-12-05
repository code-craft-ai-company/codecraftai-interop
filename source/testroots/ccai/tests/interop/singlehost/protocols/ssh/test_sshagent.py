import inspect
import os
import tempfile

import paramiko

import ccai.testbase as testbase
from ccai.credentials.sshcredential import SshCredential
from ccai.errors.exceptions import ConfigurationError, SkipError
from ccai.interop.aspects import AspectsCmd
from ccai.testbase.mocking import create_module_patch

from ccai.interop.protocols.ssh import sshagent
from ccai.interop.protocols.ssh.sshbase import SshBase
from ccai.interop.protocols.ssh.sshconst import SshJumpParams
from ccai.interop.protocols.ssh.sshsession import SshSession

from ccai.testshared.fakes.loopback_sshd import LOOPBACK_SSHD_SUPPORTED, LoopbackSshServer


class DummyCred:
    username = "u"
    password = "p"


class DummyClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True
        return


class DummyAgent(sshagent.SshAgent):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = []
        self.created = []

    def _create_client(self, session_user=None):
        self.calls.append(("create_client", session_user))
        cl = DummyClient()
        self.created.append(cl)
        return cl

    def _run_cmd(self, ssh_client, command, exp_status=0, user=None, pty_params=None, aspects=None):
        self.calls.append(("run_cmd", command, exp_status, user, pty_params, aspects))
        return 0, "stdout", "stderr"

    def _directory_exists(self, ssh_client, remotedir):
        self.calls.append(("dir_exists", remotedir))
        return True

    def _get_home_directory(self, aspects=None):
        self.calls.append(("get_home_directory", aspects))
        return "/home/u"

def test_open_session_passes_aspects():
    cred = DummyCred()
    agent = DummyAgent("127.0.0.1", cred)
    aspects = AspectsCmd(connection_timeout=5)

    class DummySession:
        def __init__(self, *args, **kwargs):
            DummySession.kwargs = kwargs

    with create_module_patch(sshagent, "SshSession") as mock_session:
        mock_session.configure(side_effect=lambda *a, **k: DummySession(*a, **k))
        sess = agent.open_session(aspects=aspects)
        testbase.assert_equal(isinstance(sess, DummySession), True)
        testbase.assert_equal(DummySession.kwargs["aspects"], aspects)
    return

def test_run_cmd_creates_and_closes_client():
    cred = DummyCred()
    agent = DummyAgent("127.0.0.1", cred)
    status, out, err = agent.run_cmd("cmd")

    testbase.assert_equal(agent.calls[0][0], "create_client")
    testbase.assert_equal(agent.calls[1][0], "run_cmd")
    testbase.assert_equal(status, 0)
    testbase.assert_equal(out, "stdout")
    testbase.assert_equal(err, "stderr")
    testbase.assert_equal(agent.created[0].closed, True)
    return

def test_run_cmd_uses_provided_client():
    cred = DummyCred()
    agent = DummyAgent("127.0.0.1", cred)
    client = DummyClient()
    status, out, err = agent.run_cmd("cmd", ssh_client=client)

    testbase.assert_equal(agent.calls[0][0], "run_cmd")
    testbase.assert_equal(client.closed, False)
    testbase.assert_equal(status, 0)
    testbase.assert_equal(out, "stdout")
    testbase.assert_equal(err, "stderr")
    return

def test_directory_exists_calls_underlying_and_closes():
    cred = DummyCred()
    agent = DummyAgent("127.0.0.1", cred)
    exists = agent.directory_exists("/tmp")

    testbase.assert_equal(agent.calls[0][0], "create_client")
    testbase.assert_equal(agent.calls[1], ("dir_exists", "/tmp"))
    testbase.assert_equal(exists, True)
    testbase.assert_equal(agent.created[0].closed, True)
    return

def test_get_home_directory_forwards_aspects():
    cred = DummyCred()
    agent = DummyAgent("127.0.0.1", cred)
    aspects = AspectsCmd()
    home = agent.get_home_directory(aspects=aspects)

    testbase.assert_equal(agent.calls, [("get_home_directory", aspects)])
    testbase.assert_equal(home, "/home/u")
    return


# ----------------------------------------------------------------------------------------------
# Loopback tests: an in-process paramiko server on 127.0.0.1 (see ccai.testshared.fakes.loopback_sshd).
# The server has a random host key, so the agents opt out of host key verification unless the test
# is about verification.
# ----------------------------------------------------------------------------------------------
LOOPBACK_ASPECTS = AspectsCmd(inactivity_timeout=30, completion_timeout=60)


def _loopback_cred(username="tester", password="pw"):
    rtnval = SshCredential(identifier=username, categories=["ssh"], username=username, password=password)
    return rtnval


def _require_loopback_sshd():
    if not LOOPBACK_SSHD_SUPPORTED:
        raise SkipError("The loopback SSH server needs a POSIX host (pty).")
    return


def test_output_after_exit_status_is_not_dropped():
    """
        MYT-038: output that arrives after the exit status (OpenSSH, stdout queued behind the window) is kept.
    """
    _require_loopback_sshd()
    expected = "".join("%d\n" % i for i in range(1, 20001))
    with LoopbackSshServer(exec_mode="status_first") as srv:
        agent = sshagent.SshAgent("127.0.0.1", _loopback_cred(), port=srv.port, verify_host_keys=False,
                                  aspects=LOOPBACK_ASPECTS)
        status, stdout, _ = agent.run_cmd("seq 1 20000", aspects=LOOPBACK_ASPECTS)
    testbase.assert_equal(status, 0)
    testbase.assert_equal(len(stdout), len(expected), "stdout truncated: got %d of %d bytes" % (len(stdout), len(expected)))
    return


def test_verify_host_keys_is_exposed_on_the_public_constructors():
    """
        MYT-215: host key verification can be controlled through every public constructor.
    """
    missing = []
    for name, func in (("SshAgent.__init__", sshagent.SshAgent.__init__), ("SshSession.__init__", SshSession.__init__),
                       ("SshBase.__init__", SshBase.__init__), ("SshBase.connect", SshBase.connect)):
        params = inspect.signature(func).parameters
        for pname in ("verify_host_keys", "known_hosts_path"):
            if pname not in params:
                missing.append("%s(%s)" % (name, pname))
            elif pname == "verify_host_keys" and params[pname].default is not True:
                missing.append("%s(%s default %r)" % (name, pname, params[pname].default))
    testbase.assert_equal(missing, [], "host key verification not exposed / not on by default: %s" % missing)
    return


def test_agent_rejects_an_unknown_host_key_by_default():
    """
        MYT-215 (D2): an unknown host key is rejected unless the caller opts out.
    """
    _require_loopback_sshd()
    with tempfile.TemporaryDirectory() as tdir:
        empty_known_hosts = os.path.join(tdir, "known_hosts")
        with open(empty_known_hosts, "w") as khfile:
            khfile.write("")
        with LoopbackSshServer() as srv:
            agent = sshagent.SshAgent("127.0.0.1", _loopback_cred(), port=srv.port, known_hosts_path=empty_known_hosts,
                                      aspects=LOOPBACK_ASPECTS)
            accepted = True
            try:
                agent.run_cmd("true", aspects=LOOPBACK_ASPECTS)
            except paramiko.SSHException:
                accepted = False
            authenticated = list(srv.authenticated_users)
    testbase.assert_true(not accepted, "an unknown loopback host key was accepted by default")
    testbase.assert_equal(authenticated, [], "credentials were sent to a host with an unknown key")
    return


def test_agent_accepts_a_host_key_from_known_hosts_path():
    """
        MYT-215: a host key listed in known_hosts_path is accepted with verification on.
    """
    _require_loopback_sshd()
    with tempfile.TemporaryDirectory() as tdir:
        known_hosts = os.path.join(tdir, "known_hosts")
        with LoopbackSshServer() as srv:
            with open(known_hosts, "w") as khfile:
                khfile.write(srv.known_hosts_line())
            agent = sshagent.SshAgent("127.0.0.1", _loopback_cred(), port=srv.port, known_hosts_path=known_hosts,
                                      aspects=LOOPBACK_ASPECTS)
            result = agent.run_cmd("echo known", aspects=LOOPBACK_ASPECTS)
    testbase.assert_equal(result, (0, "known\n", ""))
    return


def test_missing_known_hosts_path_is_a_configuration_error():
    """
        MYT-215: a known_hosts_path that does not exist is rejected when the agent is created.
    """
    raised = False
    try:
        sshagent.SshAgent("127.0.0.1", _loopback_cred(), known_hosts_path="/nonexistent/ccai/known_hosts")
    except ConfigurationError:
        raised = True
    testbase.assert_true(raised, "a missing known_hosts_path was accepted")
    return


def test_jump_params_object_is_usable():
    """
        MYT-342: an SshJumpParams jump host tunnels the connection through a direct-tcpip channel.
    """
    _require_loopback_sshd()
    with LoopbackSshServer() as srv:
        jump = SshJumpParams(host="127.0.0.1", credential=_loopback_cred(), port=srv.port)
        agent = sshagent.SshAgent("127.0.0.1", _loopback_cred(), port=srv.port, jump=jump, verify_host_keys=False,
                                  aspects=LOOPBACK_ASPECTS)
        result = agent.run_cmd("echo via-jump", aspects=LOOPBACK_ASPECTS)
        forwarded = list(srv.forwarded)
    testbase.assert_equal(result, (0, "via-jump\n", ""))
    testbase.assert_equal(forwarded, [("127.0.0.1", srv.port)])
    return


def test_non_utf8_command_output_does_not_raise():
    """
        MYT-345: output that is not valid UTF-8 is decoded with 'surrogateescape' by default and
        with the handler selected by aspects.decode_errors.
    """
    _require_loopback_sshd()
    with LoopbackSshServer() as srv:
        agent = sshagent.SshAgent("127.0.0.1", _loopback_cred(), port=srv.port, verify_host_keys=False,
                                  aspects=LOOPBACK_ASPECTS)
        status, stdout, _ = agent.run_cmd("printf 'ok\\377\\376'", aspects=LOOPBACK_ASPECTS)
        replace_aspects = AspectsCmd(inactivity_timeout=30, completion_timeout=60, decode_errors="replace")
        _, replaced, _ = agent.run_cmd("printf 'ok\\377\\376'", aspects=replace_aspects)
    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout.encode("utf-8", "surrogateescape"), b"ok\xff\xfe")
    testbase.assert_equal(replaced, "ok��")
    return

"""
    End-to-end tests of SshAgent against a local, unprivileged OpenSSH sshd on 127.0.0.1 (W12 P2), on both SSH
    backends.  A smaller set than the embedded server tests: what a real OpenSSH server could answer differently.

    sshd authenticates only the current OS user, with public keys (see testshared/fakes/openssh_sshd.py).  The tests
    are skipped, with the reason, when sshd or ssh-keygen is missing, on Windows, or when sshd does not start.
"""

import os
import threading

import ccai.testbase as testbase
from ccai.credentials.sshcredential import SshCredential
from ccai.errors.exceptions import SkipError
from ccai.interop.aspects import AspectsCmd

from ccai.interop.protocols.ssh.backends import paramikobackend
from ccai.interop.protocols.ssh.exceptions import SshAuthenticationError, SshHostKeyError
from ccai.interop.protocols.ssh.sshagent import SshAgent
from ccai.interop.protocols.ssh.sshconst import SshJumpParams

from ccai.testshared.fakes.loopback_echo import LoopbackEchoServer, echo_round_trip
from ccai.testshared.fakes.openssh_sshd import OpenSshServer, OpenSshUnavailable, SshAgentProcess
from ccai.testshared.fakes.ssh_test_keys import write_client_key
from ccai.testshared.sshbackendcases import leftover_threads, private_home, run_on_each_backend

STDIN_SECRET = "s3cr3t-openssh-stdin;$(false)'\""

E2E_ASPECTS = AspectsCmd(connection_timeout=20, connection_interval=0.2, inactivity_timeout=30,
                         inactivity_interval=0.01, completion_timeout=60, completion_interval=0.5)


def key_credential(sshd, label="ed25519", **kwargs):
    rtnval = SshCredential(identifier="openssh-" + label, categories=["ssh"], username=sshd.username,
                           keyfile=sshd.client_key_path(label), **kwargs)
    return rtnval


def new_agent(sshd, home, ssh_backend, credential=None, **kwargs):
    options = {"port": sshd.port, "known_hosts_path": sshd.write_known_hosts(home), "aspects": E2E_ASPECTS,
               "backend": ssh_backend}
    options.update(kwargs)
    if credential is None:
        credential = key_credential(sshd)
    rtnval = SshAgent("127.0.0.1", credential, **options)
    return rtnval


def run_against_openssh(scenario):
    """
        Starts one sshd for the test (skipping when there is none), runs the scenario on each backend in a private
        HOME without an ssh-agent, and checks that no thread and no sshd child is left behind.
    """
    sshd = OpenSshServer()
    try:
        sshd.start()
    except OpenSshUnavailable as xcpt:
        raise SkipError(str(xcpt)) from None

    try:
        def case(ssh_backend):
            before = threading.enumerate()
            with private_home({"SSH_AUTH_SOCK": None}) as home:
                scenario(sshd, home, ssh_backend)
            leaks = leftover_threads(before)
            testbase.assert_equal(leaks, [], "threads still running after the case: %s" % leaks)
            return

        case.__name__ = scenario.__name__
        run_on_each_backend(case)
    finally:
        sshd.stop()
    testbase.assert_equal(sshd.leftover_pids, [], "sshd children were still running when it stopped")
    return


def test_openssh_key_authentication_commands_and_stdin():
    def scenario(sshd, home, ssh_backend):
        for label in ("ed25519", "ecdsa", "rsa"):
            agent = new_agent(sshd, home, ssh_backend, credential=key_credential(sshd, label))
            testbase.assert_equal(agent.run_cmd("echo " + label), (0, label + "\n", ""), label)
        agent = new_agent(sshd, home, ssh_backend)
        testbase.assert_equal(agent.run_cmd("echo out; echo err >&2; exit 4", exp_status=4), (4, "out\n", "err\n"))
        payload = STDIN_SECRET + "\n" + ("y" * 70000) + "\n"
        testbase.assert_equal(agent.run_cmd("cat", stdin=payload), (0, payload, ""))
        testbase.assert_equal(agent.run_cmd("cat; echo end", stdin=""), (0, "end\n", ""))
        with agent.open_session(interactive=True, pty_params={"term": "dumb"}) as session:
            testbase.assert_equal(session.run_cmd("echo interactive"), (0, "interactive", ""))
        return

    run_against_openssh(scenario)
    return


def test_openssh_sftp_files_and_directories():
    def scenario(sshd, home, ssh_backend):
        agent = new_agent(sshd, home, ssh_backend)
        remote_dir = sshd.path("files", ssh_backend)
        os.mkdir(remote_dir)
        local_in = os.path.join(home, "in.bin")
        local_out = os.path.join(home, "out.bin")
        content = os.urandom(150000)
        with open(local_in, "wb") as in_file:
            in_file.write(content)
        remote_file = remote_dir + "/pushed.bin"
        agent.file_push(local_in, remote_file)
        agent.file_pull(remote_file, local_out)
        with open(local_out, "rb") as out_file:
            testbase.assert_equal(out_file.read(), content)
        testbase.assert_equal(agent.directory_exists(remote_dir), True)
        testbase.assert_equal(agent.file_exists(remote_file), True)
        testbase.assert_equal(agent.file_exists(remote_dir + "/missing"), False)
        testbase.assert_true("pushed.bin" in str(agent.directory(remote_dir)))
        return

    run_against_openssh(scenario)
    return


def test_openssh_tunnel_and_jump_host():
    def scenario(sshd, home, ssh_backend):
        with LoopbackEchoServer() as echo:
            agent = new_agent(sshd, home, ssh_backend)
            with agent.open_tunnel(local_port=0, remote_host="127.0.0.1", remote_port=echo.port) as tunnel:
                payload = os.urandom(50000)
                testbase.assert_equal(echo_round_trip(tunnel.local_port, payload), payload)
        jump = SshJumpParams(host="127.0.0.1", credential=key_credential(sshd, "ecdsa"), port=sshd.port)
        jumped = new_agent(sshd, home, ssh_backend, jump=jump)
        testbase.assert_equal(jumped.run_cmd("echo via-jump"), (0, "via-jump\n", ""))
        return

    run_against_openssh(scenario)
    return


def test_openssh_host_keys_are_verified():
    def scenario(sshd, home, ssh_backend):
        empty = os.path.join(home, "empty_known_hosts")
        with open(empty, "w") as empty_file:
            empty_file.write("")
        rejected = False
        try:
            SshAgent("127.0.0.1", key_credential(sshd), port=sshd.port, known_hosts_path=empty, aspects=E2E_ASPECTS,
                     backend=ssh_backend).run_cmd("echo should-not-run")
        except paramikobackend.paramiko.SSHException if ssh_backend == "paramiko" else SshHostKeyError:
            rejected = True
        testbase.assert_true(rejected, "an unknown host key was accepted by default")

        # Only the RSA host key is recorded while sshd also has Ed25519 and ECDSA keys.  Native asks for the recorded
        # key type first (as OpenSSH's ssh does) and connects; paramiko negotiates Ed25519 and rejects the key as
        # not matching (BadHostKeyException), as it did before W12 P2.  Both are safe: no unverified key is used.
        only_rsa = sshd.write_known_hosts(home, labels=("rsa",), filename="rsa_known_hosts")
        agent = SshAgent("127.0.0.1", key_credential(sshd), port=sshd.port, known_hosts_path=only_rsa,
                         aspects=E2E_ASPECTS, backend=ssh_backend)
        if ssh_backend == "native":
            testbase.assert_equal(agent.run_cmd("echo rsa-host-key"), (0, "rsa-host-key\n", ""))
        else:
            rejected = False
            try:
                agent.run_cmd("echo should-not-run")
            except paramikobackend.paramiko.BadHostKeyException:
                rejected = True
            testbase.assert_true(rejected, "paramiko accepted a host key that is not the recorded one")
        return

    run_against_openssh(scenario)
    return


def test_openssh_agent_authentication():
    sshd_probe = OpenSshServer()
    try:
        sshd_probe.start()
    except OpenSshUnavailable as xcpt:
        raise SkipError(str(xcpt)) from None
    sshd_probe.stop()

    def scenario(sshd, home, ssh_backend):
        agent_process = SshAgentProcess(sshd.sshd_path, sshd.client_key_path("rsa"))
        try:
            agent_process.start()
        except OpenSshUnavailable as xcpt:
            # Inside a backend case a SkipError would count as a failure; the probe above already found the tools.
            raise AssertionError("ssh-agent could not be started: %s" % xcpt) from None
        os.environ["SSH_AUTH_SOCK"] = agent_process.socket_path
        try:
            credential = SshCredential(identifier="openssh-agent", categories=["ssh"], username=sshd.username,
                                       allow_agent=True)
            agent = new_agent(sshd, home, ssh_backend, credential=credential)
            testbase.assert_equal(agent.run_cmd("echo agent"), (0, "agent\n", ""))
            if ssh_backend == "native":
                # Native offers the agent only with allow_agent=True (D65): a key credential for a key sshd does not
                # know fails even though the agent holds an authorized key.
                stranger, _ = write_client_key(home, "ed25519")
                denied = new_agent(sshd, home, ssh_backend, credential=SshCredential(
                    identifier="stranger", categories=["ssh"], username=sshd.username, keyfile=stranger))
                raised = None
                try:
                    denied.run_cmd("echo should-not-run")
                except SshAuthenticationError as xcpt:
                    raised = xcpt
                testbase.assert_true(raised is not None, "the agent was offered without allow_agent")
        finally:
            os.environ.pop("SSH_AUTH_SOCK", None)
            agent_process.stop()
        return

    run_against_openssh(scenario)
    return

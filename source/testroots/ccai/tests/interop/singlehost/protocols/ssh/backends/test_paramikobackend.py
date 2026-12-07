"""
    Unit tests of the paramiko SSH backend (W12 P2): it makes the paramiko calls interop made before the backend
    switch, with the same arguments, and hands out paramiko's own objects.
"""

import ccai.testbase as testbase
from ccai.interop.aspects import AspectsCmd

from ccai.interop.protocols.ssh import sshbase
from ccai.interop.protocols.ssh.backends import paramikobackend
from ccai.interop.protocols.ssh.backends.paramikobackend import ParamikoSshBackend, SshJumpedClient
from ccai.interop.protocols.ssh.exceptions import SshTimeout


class RecordingClient:
    def __init__(self):
        self.calls = []

    def connect(self, hostname, **kwargs):
        self.calls.append(("connect", hostname, kwargs))

    def load_system_host_keys(self, filename=None):
        self.calls.append(("load_system_host_keys", filename))

    def load_host_keys(self, filename):
        self.calls.append(("load_host_keys", filename))

    def set_missing_host_key_policy(self, policy):
        self.calls.append(("policy", type(policy).__name__))

    def close(self):
        self.calls.append(("close",))


def test_connect_passes_exactly_the_arguments_interop_always_passed():
    backend = ParamikoSshBackend()
    fake = RecordingClient()
    backend.connect(fake, "10.0.0.1", port=22, username="u", password="pw", pkey=None, allow_agent=None,
                    look_for_keys=False, aspects=AspectsCmd(connection_timeout=3))
    testbase.assert_equal(fake.calls, [("connect", "10.0.0.1", {"port": 22, "username": "u", "password": "pw",
                                                                 "pkey": None, "allow_agent": None,
                                                                 "look_for_keys": False})])
    fake = RecordingClient()
    sock = object()
    backend.connect(fake, "10.0.0.1", port=22, username="u", password=None, pkey="key", allow_agent=True,
                    look_for_keys=True, sock=sock)
    testbase.assert_true(fake.calls[0][2]["sock"] is sock)
    testbase.assert_true("timeout" not in fake.calls[0][2], "paramiko's own timeouts apply, as before")
    return


def test_host_key_policy_is_unchanged():
    backend = ParamikoSshBackend()
    fake = RecordingClient()
    backend.apply_host_key_policy(fake, True, "/x/known_hosts")
    testbase.assert_equal(fake.calls, [("load_system_host_keys", None), ("load_host_keys", "/x/known_hosts"),
                                       ("policy", "RejectPolicy")])
    fake = RecordingClient()
    backend.apply_host_key_policy(fake, False, None)
    testbase.assert_equal(fake.calls, [("policy", "AutoAddPolicy")])
    return


def test_the_backend_hands_out_paramikos_own_objects():
    backend = ParamikoSshBackend()
    client = backend.create_client()
    testbase.assert_true(type(client) is paramikobackend.paramiko.SSHClient, type(client).__name__)
    jumped = backend.create_jumped_client(client)
    testbase.assert_true(isinstance(jumped, paramikobackend.paramiko.SSHClient))
    testbase.assert_true(jumped.jump_client is client)
    # sshbase.SshJumpedClient is still the public name of the class.
    testbase.assert_true(sshbase.SshJumpedClient is SshJumpedClient)
    return


def test_closing_a_jumped_client_closes_the_jump_client():
    jump = RecordingClient()
    jumped = SshJumpedClient(jump)
    jumped.close()
    testbase.assert_equal(jump.calls, [("close",)])
    return


class TimeoutPipe:
    def read(self, size, timeout):
        raise paramikobackend.paramiko.buffered_pipe.PipeTimeout()


class DataPipe:
    def read(self, size, timeout):
        return b"x" * size


class PipeChannel:
    def __init__(self, pipe):
        self.in_buffer = pipe
        self.in_stderr_buffer = pipe


def test_pipe_timeouts_become_ssh_timeouts():
    backend = ParamikoSshBackend()
    raised = False
    try:
        backend.read_channel(PipeChannel(TimeoutPipe()), 10, 0.1)
    except SshTimeout as xcpt:
        raised = isinstance(xcpt.__cause__, paramikobackend.paramiko.buffered_pipe.PipeTimeout)
    testbase.assert_true(raised, "PipeTimeout did not become a chained SshTimeout")
    testbase.assert_equal(backend.read_channel_stderr_nowait(PipeChannel(TimeoutPipe()), 10), b"")
    testbase.assert_equal(backend.read_channel(PipeChannel(DataPipe()), 3, 0.1), b"xxx")
    return

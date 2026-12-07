"""
    Unit tests of the native SSH backend (W12 P2): error translation, reading a channel with a timeout, the connect
    arguments, and the wrapper types.
"""

import time

import ccai.testbase as testbase
from ccai.errors.exceptions import ConfigurationError, ProtocolError, SemanticError
from ccai.interop.aspects import AspectsCmd

from ccai.protocols.ssh.sshauth import SshAuthError
from ccai.protocols.ssh.sshconnection import SshChannelOpenError as NativeChannelOpenError
from ccai.protocols.ssh.sshhostkeys import SshHostKeyError as NativeHostKeyError
from ccai.protocols.ssh.sshsftp import SshSFTPFileNotFoundError
from ccai.protocols.ssh.sshtransport import SshHostKeySignatureError, SshNegotiationError, SshUntrustedHostKeyError

from ccai.interop.protocols.ssh.backends.nativebackend import NativeSshBackend
from ccai.interop.protocols.ssh.backends.nativeerrors import NativeErrorTranslation, translate_native_error
from ccai.interop.protocols.ssh.backends.nativesshchannel import NativeSshChannel
from ccai.interop.protocols.ssh.backends.nativesshclient import NativeSshClient, NativeSshJumpedClient
from ccai.interop.protocols.ssh.backends.nativesshsftpclient import NativeSshSftpClient
from ccai.interop.protocols.ssh.exceptions import (
    SshAuthenticationError,
    SshChannelOpenError,
    SshError,
    SshHostKeyError,
    SshTimeout
)

from ccai.testshared.fakes.fake_native_channel import FakeNativeChannel


def test_protocol_ssh_errors_become_interop_errors():
    auth = translate_native_error(SshAuthError("denied", allowed_types=["publickey"]))
    testbase.assert_true(isinstance(auth, SshAuthenticationError))
    testbase.assert_equal(auth.allowed_types, ["publickey"])

    for host_key_error in (NativeHostKeyError("unknown"), SshUntrustedHostKeyError("untrusted"),
                           SshHostKeySignatureError("bad signature")):
        testbase.assert_true(isinstance(translate_native_error(host_key_error), SshHostKeyError), repr(host_key_error))

    channel = translate_native_error(NativeChannelOpenError("refused", 1, "administratively prohibited"))
    testbase.assert_true(isinstance(channel, SshChannelOpenError) and isinstance(channel, ConnectionError))
    testbase.assert_equal((channel.code, channel.text), (1, "administratively prohibited"))

    generic = translate_native_error(SshNegotiationError("no common cipher"))
    testbase.assert_true(type(generic) is SshError, repr(generic))
    testbase.assert_true(isinstance(SshTimeout("t"), TimeoutError))
    return


def test_os_errors_and_configuration_errors_are_not_translated():
    for untouched in (ConnectionRefusedError("refused"), TimeoutError("slow"), EOFError(),
                      SshSFTPFileNotFoundError("missing"), SemanticError("misuse"), ConfigurationError("config"),
                      SshError("already ours")):
        testbase.assert_true(translate_native_error(untouched) is None, repr(untouched))

    for error in (SemanticError("misuse"), ConfigurationError("config"), ConnectionResetError("reset")):
        raised = None
        try:
            with NativeErrorTranslation():
                raise error
        except BaseException as xcpt:
            raised = xcpt
        testbase.assert_true(raised is error, "{!r} was replaced by {!r}".format(error, raised))

    raised = None
    try:
        with NativeErrorTranslation():
            raise SshAuthError("denied")
    except SshAuthenticationError as xcpt:
        raised = xcpt
    testbase.assert_true(raised is not None and isinstance(raised.__cause__, SshAuthError), "not chained")
    testbase.assert_true(isinstance(raised, SshError) and not isinstance(raised, ProtocolError))
    return


def test_read_channel_tells_a_timeout_from_the_end_of_the_output():
    backend = NativeSshBackend()

    fake = FakeNativeChannel()
    channel = NativeSshChannel(fake)
    fake.feed(b"hello")
    testbase.assert_equal(backend.read_channel(channel, 3, 1.0), b"hel")
    testbase.assert_equal(backend.read_channel(channel, 10, 1.0), b"lo")

    start = time.monotonic()
    raised = False
    try:
        backend.read_channel(channel, 10, 0.2)
    except SshTimeout:
        raised = True
    elapsed = time.monotonic() - start
    testbase.assert_true(raised, "an empty read before the end of the output did not raise SshTimeout")
    testbase.assert_true(0.15 <= elapsed < 2.0, "the 0.2 s wait took %.2f s" % elapsed)

    fake.feed(b"tail")
    fake.feed_eof()
    testbase.assert_equal(backend.read_channel(channel, 10, 1.0), b"tail")
    testbase.assert_equal(backend.read_channel(channel, 10, 1.0), b"")
    return


class LateDataChannel(FakeNativeChannel):
    """
        Data and EOF arrive just after the wait expired: the first recv returns b"", and EOF is already set.
    """

    def __init__(self):
        super().__init__(blocking=False)
        self._first = True
        return

    def recv(self, size=1024, timeout=None):
        if self._first:
            self._first = False
            self.feed(b"late")
            self.feed_eof()
            return b""
        return super().recv(size, timeout)


def test_read_channel_keeps_data_that_arrived_with_the_eof():
    backend = NativeSshBackend()
    channel = NativeSshChannel(LateDataChannel())
    testbase.assert_equal(backend.read_channel(channel, 10, 0.1), b"late")
    testbase.assert_equal(backend.read_channel(channel, 10, 0.1), b"")
    return


def test_read_channel_stderr_nowait_never_waits():
    backend = NativeSshBackend()
    fake = FakeNativeChannel()
    channel = NativeSshChannel(fake)
    start = time.monotonic()
    testbase.assert_equal(backend.read_channel_stderr_nowait(channel, 10), b"")
    testbase.assert_true(time.monotonic() - start < 0.5)
    fake.feed_stderr(b"err")
    testbase.assert_equal(backend.read_channel_stderr_nowait(channel, 10), b"err")
    return


class RecordingClient:
    """
        Records connect() and the host key setup, as protocol-ssh's SshClient would receive them.
    """

    def __init__(self):
        self.calls = []
        self.transport = None

    def connect(self, hostname, **kwargs):
        self.calls.append(("connect", hostname, kwargs))

    def load_system_host_keys(self, filename=None):
        self.calls.append(("load_system_host_keys", filename))

    def load_host_keys(self, filename):
        self.calls.append(("load_host_keys", filename))

    def set_missing_host_key_policy(self, policy):
        self.calls.append(("policy", type(policy).__name__))

    def get_transport(self):
        return self.transport

    def close(self):
        self.calls.append(("close",))


def test_connect_offers_the_agent_only_when_allowed_and_bounds_the_connection_by_the_aspects():
    backend = NativeSshBackend()
    aspects = AspectsCmd(connection_timeout=7)
    for allow_agent, expected in ((True, True), (False, False), (None, False)):
        fake = RecordingClient()
        backend.connect(NativeSshClient(fake), "10.0.0.1", port=2222, username="u", password=None, pkey=None,
                        allow_agent=allow_agent, look_for_keys=False, aspects=aspects)
        _, hostname, kwargs = fake.calls[0]
        testbase.assert_equal(hostname, "10.0.0.1")
        testbase.assert_equal(kwargs["allow_agent"], expected, "allow_agent=%r" % allow_agent)
        testbase.assert_equal(kwargs["timeout"], 7)
        testbase.assert_equal(kwargs["look_for_keys"], False)
        testbase.assert_equal(kwargs["port"], 2222)
        testbase.assert_true("host_key_aliases" not in kwargs, "host keys are looked up as paramiko does")
    return


def test_connect_unwraps_a_jump_channel_given_as_sock():
    fake = RecordingClient()
    inner = FakeNativeChannel()
    NativeSshClient(fake).connect("10.0.0.1", port=22, username="u", sock=NativeSshChannel(inner))
    testbase.assert_true(fake.calls[0][2]["sock"] is inner, "the wrapper was passed as the socket")
    return


def test_host_key_policy_is_reject_with_known_hosts_or_explicit_auto_add():
    backend = NativeSshBackend()
    fake = RecordingClient()
    backend.apply_host_key_policy(NativeSshClient(fake), True, "/x/known_hosts")
    testbase.assert_equal(fake.calls, [("load_system_host_keys", None), ("load_host_keys", "/x/known_hosts"),
                                       ("policy", "RejectPolicy")])
    fake = RecordingClient()
    backend.apply_host_key_policy(NativeSshClient(fake), False, None)
    testbase.assert_equal(fake.calls, [("policy", "AutoAddPolicy")])
    return


def test_wrappers_belong_to_the_native_backend_and_expose_the_protocol_ssh_object():
    client = NativeSshClient()
    testbase.assert_equal(client.backend_name, "native")
    testbase.assert_true(client.get_transport() is None, "a client that never connected has a transport")
    jumped = NativeSshJumpedClient(client)
    testbase.assert_true(jumped.jump_client is client)
    testbase.assert_true(jumped.native.jump_client is client.native)
    channel = NativeSshChannel(FakeNativeChannel())
    testbase.assert_true(isinstance(channel.native, FakeNativeChannel))
    testbase.assert_true("NativeSshChannel" in repr(channel))
    return


class FakeSftp:
    def close(self):
        return


class SftpClient(RecordingClient):
    def open_sftp(self):
        return FakeSftp()


def test_open_sftp_returns_the_interop_wrapper():
    sftp = NativeSshBackend().open_sftp(NativeSshClient(SftpClient()))
    testbase.assert_true(isinstance(sftp, NativeSshSftpClient), type(sftp).__name__)
    testbase.assert_true(isinstance(sftp.native, FakeSftp))
    return

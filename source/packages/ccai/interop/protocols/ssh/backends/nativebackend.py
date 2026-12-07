"""
    .. module:: nativebackend
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The ``native`` SSH backend of interop: codecraftai-protocol-ssh (W12 P2).

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>

    The clients, transports, channels and SFTP sessions of this backend are interop's own wrapper types
    (:class:`NativeSshClient`, :class:`NativeSshTransport`, :class:`NativeSshChannel`, :class:`NativeSshSftpClient`),
    which offer the paramiko-shaped methods of :mod:`ccai.interop.protocols.ssh.interfaces` and raise interop's own
    errors (:class:`SshAuthenticationError`, :class:`SshHostKeyError`, :class:`SshChannelOpenError`,
    :class:`SshError`, :class:`SshTimeout`).

    Differences from the ``paramiko`` backend of interop 1.x (removed in 2.0), all on the secure side or bounded by
    the aspects (D2, D31, D65):

    * the ssh-agent is only used when the credential's ``allow_agent`` is ``True`` (paramiko's default would also
      use it for ``None``);
    * the TCP connection and the jump host channel are bounded by ``aspects.connection_timeout``;
    * private keys are RSA, Ed25519 or ECDSA (DSA is refused; paramiko 4 has no DSA either).
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Any, Optional, Tuple

import os

from ccai.errors.exceptions import ConfigurationError

from ccai.protocols.ssh import sshkeys
from ccai.protocols.ssh.sshclient import AutoAddPolicy, RejectPolicy
from ccai.protocols.ssh.sshproxy import SshProxyCommand

from ccai.interop.protocols.ssh.backends.nativesshchannel import NativeSshChannel
from ccai.interop.protocols.ssh.backends.nativesshclient import NativeSshClient, NativeSshJumpedClient
from ccai.interop.protocols.ssh.backends.nativesshsftpclient import NativeSshSftpClient
from ccai.interop.protocols.ssh.exceptions import SshAuthenticationError, SshTimeout
from ccai.interop.protocols.ssh.interfaces.isshchannel import ISshChannel
from ccai.interop.protocols.ssh.interfaces.isshclient import ISshClient
from ccai.interop.protocols.ssh.interfaces.isshsftpclient import ISshSftpClient
from ccai.interop.protocols.ssh.sshbackend import SSH_BACKEND_NATIVE, SshBackend, SshBackendObject

# The private key types codecraftai-protocol-ssh loads, in the order its loader recognizes them.
NATIVE_KEY_TYPES = [
    ("RSA", sshkeys.SshRSAKey),
    ("ECDSA", sshkeys.SshECDSAKey),
    ("Ed25519", sshkeys.SshEd25519Key)
]


class NativeSshBackend(SshBackend):
    """
        The ``native`` backend: interop's SSH operations on codecraftai-protocol-ssh.
    """

    def __init__(self):
        super().__init__(SSH_BACKEND_NATIVE, "codecraftai-protocol-ssh")
        return

    @property
    def error_types(self) -> Tuple[type, ...]:
        """
            ``()``: every protocol error of this backend is raised as one of interop's own :class:`SshError`
            classes, and connection failures are built-in :class:`OSError` subclasses.
        """
        rtnval = ()
        return rtnval

    @property
    def retryable_connection_errors(self) -> Tuple[type, ...]:
        """
            :class:`ConnectionRefusedError` (paramiko: ``NoValidConnectionsError``) and
            :class:`SshAuthenticationError` (paramiko: ``AuthenticationException`` / ``BadAuthenticationType``).
        """
        rtnval = (ConnectionRefusedError, SshAuthenticationError)
        return rtnval

    def apply_host_key_policy(self, ssh_client: ISshClient, verify_host_keys: bool, known_hosts_path: Optional[str]):
        """
            Loads the user's known_hosts file (and ``known_hosts_path``) and rejects unknown host keys, or accepts
            unknown host keys when they are not verified.  A key that differs from a recorded one is rejected either
            way.
        """
        if verify_host_keys:
            ssh_client.load_system_host_keys()
            if known_hosts_path is not None:
                ssh_client.load_host_keys(known_hosts_path)
            ssh_client.set_missing_host_key_policy(RejectPolicy())
        else:
            # Explicit opt-out: auto-accept unknown host keys (convenient for ephemeral
            # lab devices; does NOT protect against MITM).
            ssh_client.set_missing_host_key_policy(AutoAddPolicy())
        return

    def connect(self, ssh_client: ISshClient, hostname: str, *, port: int, username: str, password: Optional[str],
                pkey: Any, allow_agent: Optional[bool], look_for_keys: bool, sock: Any = None,
                aspects: Any = None):
        """
            Connects with :meth:`NativeSshClient.connect`.  The ssh-agent is only offered when ``allow_agent`` is
            ``True`` (D65), and establishing the TCP connection is bounded by ``aspects.connection_timeout``.
        """
        connect_timeout = None
        if aspects is not None:
            connect_timeout = aspects.connection_timeout

        ssh_client.connect(hostname, port=port, username=username, password=password, pkey=pkey, sock=sock,
                           allow_agent=(allow_agent is True), look_for_keys=look_for_keys, timeout=connect_timeout)
        return

    def create_client(self) -> ISshClient:
        """
            :returns: A new :class:`NativeSshClient`.
        """
        rtnval = NativeSshClient()
        return rtnval

    def create_jumped_client(self, jump_client: ISshClient) -> ISshClient:
        """
            :returns: A new :class:`NativeSshJumpedClient` that owns ``jump_client``.
        """
        rtnval = NativeSshJumpedClient(jump_client)
        return rtnval

    def create_proxy_command(self, command: str) -> Any:
        """
            :returns: A codecraftai-protocol-ssh :class:`SshProxyCommand` for ``command``.
        """
        rtnval = SshProxyCommand(command)
        return rtnval

    def get_supported_key_types(self) -> list:
        """
            :returns: RSA, ECDSA and Ed25519.
        """
        rtnval = list(NATIVE_KEY_TYPES)
        return rtnval

    def load_private_key(self, keyraw: str, keypasswd: Optional[str]) -> Any:
        """
            Loads a key with :func:`sshkeys.load_private_key`.  The error never shows the key text or passphrase.
        """
        try:
            pkey = sshkeys.load_private_key(keyraw, password=keypasswd)
        except (ValueError, TypeError) as load_err:
            attempted_formats = ", ".join(name for name, _ in NATIVE_KEY_TYPES)
            errmsg = "ERROR: Unable to load private key from raw content. Tried {} formats ({}).".format(
                attempted_formats, type(load_err).__name__)
            raise ConfigurationError(errmsg) from None
        return pkey

    def load_private_key_file(self, keyfile: str, keypasswd: Optional[str]) -> Any:
        """
            Loads a key with :func:`sshkeys.load_private_key_file`.
        """
        try:
            pkey = sshkeys.load_private_key_file(keyfile, password=keypasswd)
        except (OSError, ValueError, TypeError) as load_err:
            attempted_formats = ", ".join(name for name, _ in NATIVE_KEY_TYPES)
            err_msg_lines = [
                "ERROR: Unable to load private keyfile={}. Tried {} formats.".format(keyfile, attempted_formats),
                "REASON: {}".format(type(load_err).__name__)
            ]
            if isinstance(load_err, OSError):
                err_msg_lines.append("DETAIL: {}".format(load_err.strerror))
            errmsg = os.linesep.join(err_msg_lines)
            raise ConfigurationError(errmsg) from None
        return pkey

    def open_direct_tcpip(self, ssh_client: ISshClient, destination: Tuple[str, int], source: Tuple[str, int],
                          aspects: Any = None) -> ISshChannel:
        """
            Opens the channel, waiting at most ``aspects.connection_timeout`` for the server to confirm it.
        """
        channel_timeout = None
        if aspects is not None:
            channel_timeout = aspects.connection_timeout

        rtnval = ssh_client.get_transport().open_channel("direct-tcpip", destination, source, timeout=channel_timeout)
        return rtnval

    def open_sftp(self, ssh_client: ISshClient) -> ISshSftpClient:
        """
            :returns: A :class:`NativeSshSftpClient` on a new channel of ``ssh_client``.
        """
        rtnval = ssh_client.open_sftp()
        if not isinstance(rtnval, NativeSshSftpClient):
            rtnval = NativeSshSftpClient(rtnval)
        return rtnval

    def owns(self, ssh_object: Any) -> bool:
        """
            The interop-owned objects this backend made.
        """
        rtnval = isinstance(ssh_object, SshBackendObject) and ssh_object.backend_name == SSH_BACKEND_NATIVE
        return rtnval

    def read_channel(self, channel: ISshChannel, size: int, timeout: float) -> bytes:
        """
            Reads with ``recv(size, timeout=...)`` of codecraftai-protocol-ssh, which returns ``b""`` both when the
            timeout expires and at the end of the stream; the two are told apart by ``eof_received`` / ``closed``.
        """
        native_channel = channel
        if isinstance(channel, NativeSshChannel):
            native_channel = channel.native

        wait = timeout
        while True:
            rtnval = native_channel.recv(size, timeout=wait)
            if len(rtnval) > 0:
                break

            output_ended = native_channel.eof_received is True or native_channel.closed is True
            if not output_ended:
                raise SshTimeout("Nothing arrived on the SSH channel within {} seconds.".format(timeout))

            if not native_channel.recv_ready():
                # The end of the stream, and everything was read.
                break

            # Data, or the end-of-stream marker, arrived together with the EOF after the wait expired: take it.
            wait = 0.0

        return rtnval

    def read_channel_stderr_nowait(self, channel: ISshChannel, size: int) -> bytes:
        """
            Takes what is buffered on the channel's stderr without waiting.
        """
        native_channel = channel
        if isinstance(channel, NativeSshChannel):
            native_channel = channel.native

        rtnval = b""
        if native_channel.recv_stderr_ready():
            rtnval = native_channel.recv_stderr(size, timeout=0.0)
        return rtnval


__all__ = [
    "NativeSshBackend",
    "NativeSshChannel",
    "NativeSshClient",
    "NativeSshJumpedClient",
    "NativeSshSftpClient"
]

"""
    .. module:: nativesshclient
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`NativeSshClient` and :class:`NativeSshJumpedClient` of the
               ``native`` SSH backend.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Any, Optional, Tuple

from ccai.protocols.ssh.sshclient import SshClient, SshJumpedClient

from ccai.interop.protocols.ssh.backends.nativeerrors import NativeErrorTranslation
from ccai.interop.protocols.ssh.backends.nativesshchannel import NativeSshChannel
from ccai.interop.protocols.ssh.backends.nativesshsftpclient import NativeSshSftpClient
from ccai.interop.protocols.ssh.backends.nativesshtransport import NativeSshTransport
from ccai.interop.protocols.ssh.interfaces.isshclient import ISshClient
from ccai.interop.protocols.ssh.sshbackend import SSH_BACKEND_NATIVE, SshBackendObject


class NativeSshClient(SshBackendObject, ISshClient):
    """
        An SSH client of the ``native`` backend: a codecraftai-protocol-ssh :class:`SshClient` behind the
        paramiko-shaped methods of :class:`ISshClient` (and the ``paramiko.SSHClient`` methods interop uses to set it
        up).  Its transport, channels and SFTP sessions are interop's native wrapper types, and its protocol errors
        are interop's own errors (:class:`SshAuthenticationError`, :class:`SshHostKeyError`, ...).

        :param client: The codecraftai-protocol-ssh client; a new :class:`SshClient` when ``None``.
    """

    def __init__(self, client: Optional[SshClient] = None):
        SshBackendObject.__init__(self, SSH_BACKEND_NATIVE)
        if client is None:
            client = SshClient()
        self._client = client
        self._transport_wrapper = None
        return

    @property
    def native(self) -> SshClient:
        """
            The codecraftai-protocol-ssh client underneath.
        """
        return self._client

    def close(self):
        """
            Closes the connection.
        """
        self._client.close()
        return

    def connect(self, hostname: str, port: int = 22, username: Optional[str] = None, password: Optional[str] = None,
                pkey: Any = None, sock: Any = None, **kwargs):
        """
            Connects and authenticates, as :meth:`SshClient.connect` (the other keyword arguments are passed on).  A
            :class:`NativeSshChannel` given as ``sock`` (a jump host channel) is unwrapped.

            :raises SshHostKeyError: When the server's host key is not trusted.
            :raises SshAuthenticationError: When no offered credential is accepted.
            :raises ConnectionError / TimeoutError: When the server cannot be reached.
        """
        if isinstance(sock, NativeSshChannel):
            sock = sock.native

        with NativeErrorTranslation():
            self._client.connect(hostname, port=port, username=username, password=password, pkey=pkey, sock=sock,
                                 **kwargs)
        return

    def exec_command(self, command: str, bufsize: int = -1, timeout: Optional[float] = None, get_pty: bool = False,
                     environment: Optional[dict] = None) -> Tuple:
        """
            Runs a command on a new channel, as ``paramiko.SSHClient.exec_command``.

            :returns: ``(stdin, stdout, stderr)`` of codecraftai-protocol-ssh (stdout is its channel).
        """
        with NativeErrorTranslation():
            rtnval = self._client.exec_command(command, bufsize=bufsize, timeout=timeout, get_pty=get_pty,
                                               environment=environment)
        return rtnval

    def get_transport(self) -> Optional[NativeSshTransport]:
        """
            :returns: The transport of the connection, ``None`` before it connected.
        """
        transport = self._client.get_transport()

        rtnval = None
        if transport is not None:
            if self._transport_wrapper is None or self._transport_wrapper.native is not transport:
                self._transport_wrapper = NativeSshTransport(transport)
            rtnval = self._transport_wrapper

        return rtnval

    def invoke_shell(self, term: str = "vt100", width: int = 80, height: int = 24, width_pixels: int = 0,
                     height_pixels: int = 0, environment: Optional[dict] = None) -> NativeSshChannel:
        """
            Starts a shell on a pseudo-terminal, as ``paramiko.SSHClient.invoke_shell``.
        """
        with NativeErrorTranslation():
            channel = self._client.invoke_shell(term=term, width=width, height=height, width_pixels=width_pixels,
                                                height_pixels=height_pixels, environment=environment)
        rtnval = NativeSshChannel(channel)
        return rtnval

    def load_host_keys(self, filename: str):
        """
            Loads trusted host keys from a known_hosts file.
        """
        self._client.load_host_keys(filename)
        return

    def load_system_host_keys(self, filename: Optional[str] = None):
        """
            Loads the user's ``~/.ssh/known_hosts`` (when it exists), or the given file.
        """
        self._client.load_system_host_keys(filename)
        return

    def open_sftp(self) -> NativeSshSftpClient:
        """
            :returns: A new SFTP session.
        """
        with NativeErrorTranslation():
            sftp = self._client.open_sftp()
        rtnval = NativeSshSftpClient(sftp)
        return rtnval

    def set_missing_host_key_policy(self, policy: Any):
        """
            Sets what happens to an unknown host key: a codecraftai-protocol-ssh ``RejectPolicy`` or
            ``AutoAddPolicy``.
        """
        self._client.set_missing_host_key_policy(policy)
        return

    def __repr__(self) -> str:
        transport = self._client.get_transport()
        active = transport is not None and transport.is_active()
        rtnval = "<{} active={}>".format(type(self).__name__, active)
        return rtnval


class NativeSshJumpedClient(NativeSshClient):
    """
        A :class:`NativeSshClient` whose connection runs over a 'direct-tcpip' channel of a second client connected
        to a jump host.  Closing it also closes the jump host client (as interop 1.x's paramiko
        ``SshJumpedClient`` did).

        :param jump_client: The connected client of the jump host.
    """

    def __init__(self, jump_client: NativeSshClient):
        super().__init__(SshJumpedClient(jump_client.native))
        self._jump_client = jump_client
        return

    @property
    def jump_client(self) -> NativeSshClient:
        """
            The client connected to the jump host.
        """
        return self._jump_client

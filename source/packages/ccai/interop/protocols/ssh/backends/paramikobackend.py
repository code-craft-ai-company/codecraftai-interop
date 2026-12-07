"""
    .. module:: paramikobackend
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The ``paramiko`` SSH backend of interop (the default, W12 P2).

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>

    This is the only module of interop that imports paramiko.  It hands out paramiko's own objects
    (``paramiko.SSHClient``, ``Transport``, ``Channel``, ``SFTPClient``), so callers that use interop's paramiko-typed
    API (``ssh_client=``) see exactly what they saw before the backend switch, and makes the paramiko calls interop
    always made, with the same arguments.

    W12 P4 removes paramiko: delete this module and its entry in
    :data:`ccai.interop.protocols.ssh.sshbackend.SSH_BACKEND_MODULES`.
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Any, Optional, Tuple

from io import StringIO

import paramiko

from paramiko.ssh_exception import (
    AuthenticationException,
    BadAuthenticationType,
    NoValidConnectionsError
)

from ccai.errors.exceptions import ConfigurationError

from ccai.interop.protocols.ssh.exceptions import SshTimeout
from ccai.interop.protocols.ssh.interfaces.isshchannel import ISshChannel
from ccai.interop.protocols.ssh.interfaces.isshclient import ISshClient
from ccai.interop.protocols.ssh.interfaces.isshsftpclient import ISshSftpClient
from ccai.interop.protocols.ssh.sshbackend import SSH_BACKEND_PARAMIKO, SshBackend, SshBackendObject


class SshJumpedClient(paramiko.SSHClient):
    """
        A :class:`paramiko.SSHClient` whose connection is tunneled through a 'direct-tcpip' channel of
        a second client connected to a jump host.  Closing it also closes the jump host client.

        (Defined in :mod:`ccai.interop.protocols.ssh.sshbase` before W12 P2; ``sshbase.SshJumpedClient`` is still
        this class.)
    """

    def __init__(self, jump_client: paramiko.SSHClient):
        """
            :param jump_client: The client connected to the jump host that carries this connection.
        """
        super().__init__()
        self._jump_client = jump_client
        return

    @property
    def jump_client(self) -> paramiko.SSHClient:
        """
            The client connected to the jump host.
        """
        return self._jump_client

    def close(self):
        """
            Closes the connection to the target host and then the connection to the jump host.
        """
        try:
            super().close()
        finally:
            self._jump_client.close()
        return


class ParamikoSshBackend(SshBackend):
    """
        The ``paramiko`` backend: interop's SSH operations on paramiko, made exactly as interop made them before the
        backend switch.
    """

    def __init__(self):
        super().__init__(SSH_BACKEND_PARAMIKO, "paramiko")
        return

    @property
    def error_types(self) -> Tuple[type, ...]:
        """
            ``(paramiko.SSHException,)``: paramiko's errors reach the caller unchanged.
        """
        rtnval = (paramiko.SSHException,)
        return rtnval

    @property
    def retryable_connection_errors(self) -> Tuple[type, ...]:
        """
            paramiko's ``NoValidConnectionsError``, ``BadAuthenticationType`` and ``AuthenticationException`` (the
            classes ``UNDER_CONSTRUCTION_SSH_ASPECTS`` always listed).
        """
        rtnval = (NoValidConnectionsError, BadAuthenticationType, AuthenticationException)
        return rtnval

    def apply_host_key_policy(self, ssh_client: ISshClient, verify_host_keys: bool, known_hosts_path: Optional[str]):
        """
            Loads the system known_hosts file (and ``known_hosts_path``) and sets :class:`paramiko.RejectPolicy`, or
            sets :class:`paramiko.AutoAddPolicy` when host keys are not verified.
        """
        if verify_host_keys:
            # Verify against the known_hosts files and reject unknown keys.
            ssh_client.load_system_host_keys()
            if known_hosts_path is not None:
                ssh_client.load_host_keys(known_hosts_path)
            ssh_client.set_missing_host_key_policy(paramiko.RejectPolicy())
        else:
            # Explicit opt-out: auto-accept unknown host keys (convenient for ephemeral
            # lab devices; does NOT protect against MITM).
            ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        return

    def connect(self, ssh_client: ISshClient, hostname: str, *, port: int, username: str, password: Optional[str],
                pkey: Any, allow_agent: Optional[bool], look_for_keys: bool, sock: Any = None,
                aspects: Any = None):
        """
            Calls :meth:`paramiko.SSHClient.connect` with the arguments interop always passed (``sock`` only when
            one is given).  The aspects are not used: paramiko's own timeouts apply, as before.
        """
        connect_kwargs = {
            "port": port,
            "username": username,
            "password": password,
            "pkey": pkey,
            "allow_agent": allow_agent,
            "look_for_keys": look_for_keys
        }
        if sock is not None:
            connect_kwargs["sock"] = sock

        ssh_client.connect(hostname, **connect_kwargs)
        return

    def create_client(self) -> ISshClient:
        """
            :returns: A new :class:`paramiko.SSHClient`.
        """
        rtnval = paramiko.SSHClient()
        return rtnval

    def create_jumped_client(self, jump_client: ISshClient) -> ISshClient:
        """
            :returns: A new :class:`SshJumpedClient` that owns ``jump_client``.
        """
        rtnval = SshJumpedClient(jump_client)
        return rtnval

    def create_proxy_command(self, command: str) -> Any:
        """
            :returns: A :class:`paramiko.ProxyCommand` for ``command``.
        """
        rtnval = paramiko.ProxyCommand(command)
        return rtnval

    def get_supported_key_types(self) -> list:
        """
            :returns: The paramiko key classes that exist, in the order they are tried: RSA, ECDSA, Ed25519 and DSS
                      (paramiko 4 has no DSS).
        """
        preferred_key_types = [
            ("RSA", getattr(paramiko, "RSAKey", None)),
            ("ECDSA", getattr(paramiko, "ECDSAKey", None)),
            ("Ed25519", getattr(paramiko, "Ed25519Key", None)),
            ("DSS", getattr(paramiko, "DSSKey", None))
        ]

        key_types = []
        for key_name, key_type in preferred_key_types:
            if key_type is not None:
                key_types.append((key_name, key_type))

        return key_types

    def load_private_key(self, keyraw: str, keypasswd: Optional[str]) -> Any:
        """
            Tries each paramiko key class on the text, in the order of :meth:`get_supported_key_types`.
        """
        keybuffer = StringIO(keyraw)

        # Try different key types in order of common usage
        key_types = self.get_supported_key_types()
        if not key_types:
            raise ConfigurationError("ERROR: No supported private key formats are available from Paramiko.")

        for _, key_type in key_types:
            try:
                keybuffer.seek(0)  # Reset buffer position for each attempt
                pkey = key_type.from_private_key(keybuffer, password=keypasswd)
                return pkey
            except Exception:
                continue

        attempted_formats = ", ".join(name for name, _ in key_types)
        errmsg = f"ERROR: Unable to load private key from raw content. Tried {attempted_formats} formats."
        raise ConfigurationError(errmsg)

    def load_private_key_file(self, keyfile: str, keypasswd: Optional[str]) -> Any:
        """
            Tries each paramiko key class on the file, in the order of :meth:`get_supported_key_types`.
        """
        # Try different key types in order of common usage
        key_types = self.get_supported_key_types()
        if not key_types:
            raise ConfigurationError("ERROR: No supported private key formats are available from Paramiko.")

        for _, key_type in key_types:
            try:
                pkey = key_type.from_private_key_file(keyfile, password=keypasswd)
                return pkey
            except Exception:
                continue

        attempted_formats = ", ".join(name for name, _ in key_types)
        errmsg = f"ERROR: Unable to load private keyfile={keyfile}. Tried {attempted_formats} formats."
        raise ConfigurationError(errmsg)

    def open_direct_tcpip(self, ssh_client: ISshClient, destination: Tuple[str, int], source: Tuple[str, int],
                          aspects: Any = None) -> ISshChannel:
        """
            Opens the channel with :meth:`paramiko.Transport.open_channel`, as interop always did (paramiko's
            default channel timeout applies).
        """
        rtnval = ssh_client.get_transport().open_channel("direct-tcpip", destination, source)
        return rtnval

    def open_sftp(self, ssh_client: ISshClient) -> ISshSftpClient:
        """
            :returns: ``paramiko.SFTPClient.from_transport(ssh_client.get_transport())``.
        """
        transport = ssh_client.get_transport()
        rtnval = paramiko.SFTPClient.from_transport(transport)
        return rtnval

    def owns(self, ssh_object: Any) -> bool:
        """
            Everything that is not an interop-owned object of another backend: paramiko's objects and objects
            shaped like them.
        """
        rtnval = not isinstance(ssh_object, SshBackendObject)
        return rtnval

    def read_channel(self, channel: ISshChannel, size: int, timeout: float) -> bytes:
        """
            Reads ``channel.in_buffer`` (paramiko's ``BufferedPipe``); its ``PipeTimeout`` becomes :class:`SshTimeout`.
        """
        try:
            rtnval = channel.in_buffer.read(size, timeout)
        except paramiko.buffered_pipe.PipeTimeout as pipe_timeout:
            raise SshTimeout("Nothing arrived on the SSH channel within {} seconds.".format(timeout)) from pipe_timeout
        return rtnval

    def read_channel_stderr_nowait(self, channel: ISshChannel, size: int) -> bytes:
        """
            Reads ``channel.in_stderr_buffer`` without waiting.
        """
        try:
            rtnval = channel.in_stderr_buffer.read(size, 0.0)
        except paramiko.buffered_pipe.PipeTimeout:
            # Nothing buffered right now.
            rtnval = b""
        return rtnval

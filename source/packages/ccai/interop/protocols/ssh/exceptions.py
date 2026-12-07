"""
    .. module:: exceptions
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module containing SSH-specific exception types.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional, Sequence


class SSHAddressPlaneUnavailableError(Exception):
    """
        Raised when no requested address plane resolves to a non-empty
        address on the supplied :class:`IDeviceAddressSet`.

        This exception is the single failure shape of
        :func:`resolve_dial_target` and the ``device``-based variant of
        :meth:`SshBase.connect`. The message carries enough context (the
        device name and the full attempted plane sequence) to triage a
        connect failure without re-running with extra logging.
    """
    pass


class SshError(Exception):
    """
        The base of the SSH errors that interop owns (W12 P2).  It takes the place of ``paramiko.SSHException`` in
        interop's own ``except`` clauses, so interop does not depend on the classes of an SSH library.

        The ``native`` backend (codecraftai-protocol-ssh) raises these classes for protocol, authentication, host key
        and channel failures.  The ``paramiko`` backend lets paramiko's own exceptions through unchanged, as before
        (see :attr:`SshBackend.error_types` for the classes each backend raises).
    """
    pass


class SshAuthenticationError(SshError):
    """
        The server did not accept any of the credentials that were offered (paramiko: ``AuthenticationException`` /
        ``BadAuthenticationType``).

        :param message: The description of the failure; it never holds a password, passphrase or key.
        :param allowed_types: The authentication methods the server said it allows, when it said so.
    """

    def __init__(self, message: str, allowed_types: Optional[Sequence[str]] = None):
        super().__init__(message)
        self.allowed_types = []
        if allowed_types is not None:
            self.allowed_types = list(allowed_types)
        return


class SshHostKeyError(SshError):
    """
        The server's host key is not trusted: it is unknown and unknown keys are rejected, it differs from the key
        recorded for the host, it is revoked, or its signature does not verify (paramiko: ``BadHostKeyException`` and
        the ``SSHException`` of ``RejectPolicy``).
    """
    pass


class SshChannelOpenError(SshError, ConnectionError):
    """
        The server refused to open a channel (paramiko: ``ChannelException``).  It is also a :class:`ConnectionError`.

        :param message: The description of the failure.
        :param code: The SSH_OPEN_* reason code of SSH_MSG_CHANNEL_OPEN_FAILURE, when known.
        :param text: The server's description of the refusal, when known.
    """

    def __init__(self, message: str, code: Optional[int] = None, text: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.text = text
        return


class SshTimeout(SshError, TimeoutError):
    """
        Nothing arrived from the SSH server within the time allowed (paramiko: ``buffered_pipe.PipeTimeout`` and the
        ``socket.timeout`` of a channel).  It is also a :class:`TimeoutError`.
    """
    pass


__all__ = [
    "SSHAddressPlaneUnavailableError",
    "SshAuthenticationError",
    "SshChannelOpenError",
    "SshError",
    "SshHostKeyError",
    "SshTimeout"
]

"""
    .. module:: nativeerrors
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Turns the errors of codecraftai-protocol-ssh into interop's own SSH errors (``native`` backend).

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional

from ccai.errors.exceptions import ProtocolError

from ccai.protocols.ssh.sshauth import SshAuthError
from ccai.protocols.ssh.sshconnection import SshChannelOpenError as NativeChannelOpenError
from ccai.protocols.ssh.sshhostkeys import SshHostKeyError as NativeHostKeyError
from ccai.protocols.ssh.sshtransport import SshHostKeySignatureError, SshUntrustedHostKeyError

from ccai.interop.protocols.ssh.exceptions import (
    SshAuthenticationError,
    SshChannelOpenError,
    SshError,
    SshHostKeyError
)


def translate_native_error(error: BaseException) -> Optional[BaseException]:
    """
        The interop error that stands for an error of codecraftai-protocol-ssh.

        * ``SshAuthError`` -> :class:`SshAuthenticationError` (with ``allowed_types``)
        * ``SshHostKeyError``, ``SshUntrustedHostKeyError``, ``SshHostKeySignatureError`` -> :class:`SshHostKeyError`
        * ``SshChannelOpenError`` -> :class:`SshChannelOpenError` (also a ``ConnectionError``, with ``code``/``text``)
        * any other ``ProtocolError`` (negotiation, MAC, malformed packets) -> :class:`SshError`

        Everything else is not translated: ``OSError`` (refused or reset connections, SFTP errors, which are
        ``FileNotFoundError`` / ``PermissionError``), ``TimeoutError``, ``EOFError`` and, above all,
        ``SemanticError`` / ``ConfigurationError``, which always reach the caller as they are.

        :param error: The error raised by codecraftai-protocol-ssh.

        :returns: The error to raise in its place, or ``None`` to let it through unchanged.
    """
    translated = None

    if not isinstance(error, Exception):
        # SemanticError, ConfigurationError, KeyboardInterrupt, ...: never translated.
        translated = None
    elif isinstance(error, SshError):
        translated = None
    elif isinstance(error, SshAuthError):
        translated = SshAuthenticationError(str(error), allowed_types=error.allowed_types)
    elif isinstance(error, (NativeHostKeyError, SshUntrustedHostKeyError, SshHostKeySignatureError)):
        translated = SshHostKeyError(str(error))
    elif isinstance(error, NativeChannelOpenError):
        translated = SshChannelOpenError(str(error), code=error.code, text=error.text)
    elif isinstance(error, ProtocolError):
        translated = SshError(str(error))

    return translated


class NativeErrorTranslation:
    """
        A context manager that raises the interop error of :func:`translate_native_error` in place of an error of
        codecraftai-protocol-ssh, chained to it (``raise ... from``) so the original stays visible.  Errors that
        are not translated, ``SemanticError`` and ``ConfigurationError`` included, pass through untouched.
    """

    def __enter__(self) -> "NativeErrorTranslation":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        if exc_value is not None:
            translated = translate_native_error(exc_value)
            if translated is not None:
                raise translated from exc_value
        return False

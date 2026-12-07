
"""
    .. module:: sshaspects
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: sshaspects module.
    
    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from ccai.interop.aspects import (
    AspectsCmd,
    DEFAULT_CMD_ASPECTS
)

from ccai.interop.protocols.ssh.sshbackend import available_ssh_backends

DEFAULT_SSH_ASPECTS = DEFAULT_CMD_ASPECTS


def _collect_retryable_connection_errors() -> list:
    """
        The exception classes that mean "the SSH server is not up (or not accepting this login) yet" on every
        installed backend: paramiko's ``NoValidConnectionsError``, ``BadAuthenticationType`` and
        ``AuthenticationException`` (in that order, as before W12 P2), then the ``native`` backend's
        ``ConnectionRefusedError`` and :class:`SshAuthenticationError`.  The connection retry loop compares exact
        classes, so each backend contributes the classes it raises.

        :returns: The list of exception classes.
    """
    collected = []
    for backend in available_ssh_backends():
        for error_type in backend.retryable_connection_errors:
            if error_type not in collected:
                collected.append(error_type)
    return collected


UNDER_CONSTRUCTION_SSH_ALLOWED_EXCEPTIONS = _collect_retryable_connection_errors()
UNDER_CONSTRUCTION_SSH_CONNECTION_TIMEOUT = 60
UNDER_CONSTRUCTION_SSH_CONNECTION_INTERVAL = 5

UNDER_CONSTRUCTION_SSH_ASPECTS = AspectsCmd(
    connection_timeout=UNDER_CONSTRUCTION_SSH_CONNECTION_TIMEOUT,
    connection_interval=UNDER_CONSTRUCTION_SSH_CONNECTION_INTERVAL,
    allowed_connection_exceptions=UNDER_CONSTRUCTION_SSH_ALLOWED_EXCEPTIONS
)

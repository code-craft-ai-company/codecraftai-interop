"""
    .. module:: __init__
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: __init__ module.
    
    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from ccai.interop.protocols.ssh.exceptions import (
    SshAuthenticationError,
    SshChannelOpenError,
    SshError,
    SshHostKeyError,
    SshTimeout
)
from ccai.interop.protocols.ssh.sshagent import SshAgent
from ccai.interop.protocols.ssh.sshbackend import (
    SSH_BACKEND_NATIVE,
    SSH_BACKEND_PARAMIKO,
    SSH_BACKENDS
)
from ccai.interop.protocols.ssh.sshsession import SshSession
from ccai.interop.protocols.ssh.sshtunnel import SshTunnel

__all__ = [
    "SSH_BACKEND_NATIVE",
    "SSH_BACKEND_PARAMIKO",
    "SSH_BACKENDS",
    "SshAgent",
    "SshAuthenticationError",
    "SshChannelOpenError",
    "SshError",
    "SshHostKeyError",
    "SshSession",
    "SshTimeout",
    "SshTunnel"
]


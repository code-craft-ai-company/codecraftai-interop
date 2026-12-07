"""
    .. module:: isshclient
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`ISshClient` protocol.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional, Protocol

from ccai.interop.protocols.ssh.interfaces.isshsftpclient import ISshSftpClient
from ccai.interop.protocols.ssh.interfaces.isshtransport import ISshTransport


class ISshClient(Protocol):
    """
        A connected SSH client with the methods of ``paramiko.SSHClient`` that interop and its callers use (the
        ``ssh_client=`` parameters of :class:`SshAgent`).  :class:`NativeSshClient` (the ``native`` backend) matches
        it; paramiko's ``SSHClient`` is not accepted since interop 2.0.  Clients are created and connected by
        :meth:`SshBackend.create_client` and :meth:`SshBackend.connect`.
    """

    def close(self):
        """
            Closes the connection.
        """
        ...

    def get_transport(self) -> Optional[ISshTransport]:
        """
            :returns: The transport of the connection, ``None`` before it connected.
        """
        ...

    def open_sftp(self) -> ISshSftpClient:
        """
            :returns: A new SFTP session.
        """
        ...

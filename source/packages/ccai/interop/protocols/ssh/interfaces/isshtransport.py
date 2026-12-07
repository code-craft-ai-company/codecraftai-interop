"""
    .. module:: isshtransport
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`ISshTransport` protocol.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Any, Optional, Protocol, Tuple

from ccai.interop.protocols.ssh.interfaces.isshchannel import ISshChannel


class ISshTransport(Protocol):
    """
        The transport of a connected SSH client with the methods of ``paramiko.Transport`` that interop uses.
        ``paramiko.Transport`` and the ``native`` backend's :class:`NativeSshTransport` both match it.
    """

    sock: Any

    def close(self):
        """
            Closes the connection.
        """
        ...

    def getpeername(self) -> Tuple:
        """
            :returns: The address of the server.
        """
        ...

    def is_active(self) -> bool:
        """
            :returns: ``True`` while the connection is up.
        """
        ...

    def open_channel(self, kind: str, dest_addr: Optional[Tuple] = None, src_addr: Optional[Tuple] = None,
                     window_size: Optional[int] = None, max_packet_size: Optional[int] = None,
                     timeout: Optional[float] = None) -> ISshChannel:
        """
            :returns: A new channel of the given kind ('session', 'direct-tcpip').
        """
        ...

    def open_session(self, window_size: Optional[int] = None, max_packet_size: Optional[int] = None,
                     timeout: Optional[float] = None) -> ISshChannel:
        """
            :returns: A new session channel.
        """
        ...

    def set_keepalive(self, interval: int):
        """
            Sends a keepalive request after ``interval`` idle seconds.
        """
        ...

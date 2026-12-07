"""
    .. module:: nativesshtransport
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`NativeSshTransport` of the ``native`` SSH backend.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Any, Optional, Tuple

from ccai.protocols.ssh.sshtransport import SshTransport

from ccai.interop.protocols.ssh.backends.nativeerrors import NativeErrorTranslation
from ccai.interop.protocols.ssh.backends.nativesshchannel import NativeSshChannel
from ccai.interop.protocols.ssh.interfaces.isshtransport import ISshTransport
from ccai.interop.protocols.ssh.sshbackend import SSH_BACKEND_NATIVE, SshBackendObject


class NativeSshTransport(SshBackendObject, ISshTransport):
    """
        The transport of a connected client of the ``native`` backend: a codecraftai-protocol-ssh
        :class:`SshTransport` behind the paramiko-shaped methods of :class:`ISshTransport`.  The channels it opens are
        :class:`NativeSshChannel` objects.

        :param transport: The codecraftai-protocol-ssh transport.
    """

    def __init__(self, transport: SshTransport):
        SshBackendObject.__init__(self, SSH_BACKEND_NATIVE)
        self._transport = transport
        return

    @property
    def native(self) -> SshTransport:
        """
            The codecraftai-protocol-ssh transport underneath.
        """
        return self._transport

    @property
    def sock(self) -> Any:
        """
            The socket (or socket-like jump channel / ProxyCommand) the connection runs over.
        """
        return self._transport.sock

    def close(self):
        """
            Closes the connection.
        """
        self._transport.close()
        return

    def getpeername(self) -> Tuple:
        """
            :returns: The address of the server.
        """
        rtnval = self._transport.getpeername()
        return rtnval

    def is_active(self) -> bool:
        """
            :returns: ``True`` while the connection is up.
        """
        rtnval = self._transport.is_active()
        return rtnval

    def open_channel(self, kind: str, dest_addr: Optional[Tuple] = None, src_addr: Optional[Tuple] = None,
                     window_size: Optional[int] = None, max_packet_size: Optional[int] = None,
                     timeout: Optional[float] = None) -> NativeSshChannel:
        """
            Opens a channel ('session', 'direct-tcpip').

            :raises SshChannelOpenError: When the server refuses the channel.
        """
        with NativeErrorTranslation():
            channel = self._transport.open_channel(kind, dest_addr, src_addr, window_size=window_size,
                                                   max_packet_size=max_packet_size, timeout=timeout)
        rtnval = NativeSshChannel(channel)
        return rtnval

    def open_session(self, window_size: Optional[int] = None, max_packet_size: Optional[int] = None,
                     timeout: Optional[float] = None) -> NativeSshChannel:
        """
            Opens a session channel.

            :raises SshChannelOpenError: When the server refuses the channel.
        """
        with NativeErrorTranslation():
            channel = self._transport.open_session(window_size=window_size, max_packet_size=max_packet_size,
                                                   timeout=timeout)
        rtnval = NativeSshChannel(channel)
        return rtnval

    def set_keepalive(self, interval: int):
        """
            Sends a keepalive request after ``interval`` idle seconds (0 turns it off).
        """
        self._transport.set_keepalive(interval)
        return

    def __repr__(self) -> str:
        rtnval = "<NativeSshTransport active={}>".format(self._transport.is_active())
        return rtnval

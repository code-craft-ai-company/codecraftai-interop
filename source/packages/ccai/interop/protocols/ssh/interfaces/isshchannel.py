"""
    .. module:: isshchannel
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`ISshChannel` protocol.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional, Protocol, Union


class ISshChannel(Protocol):
    """
        An SSH channel (a session, an exec command, a shell or a 'direct-tcpip' connection) with the methods of
        ``paramiko.Channel`` that interop uses.  ``paramiko.Channel`` and the ``native`` backend's
        :class:`NativeSshChannel` both match it.

        Reading with a timeout differs between the libraries, so interop reads through
        :meth:`SshBackend.read_channel` instead of a method of the channel.
    """

    closed: bool
    eof_received: bool

    def close(self):
        """
            Closes the channel.
        """
        ...

    def exec_command(self, command: Union[str, bytes]):
        """
            Runs a command on the channel.
        """
        ...

    def exit_status_ready(self) -> bool:
        """
            :returns: ``True`` once the exit status has arrived or the channel is closed.
        """
        ...

    def fileno(self) -> int:
        """
            :returns: A descriptor that ``select`` reports readable while data or the end of the stream is waiting.
        """
        ...

    def get_id(self) -> int:
        """
            :returns: The channel number.
        """
        ...

    def get_pty(self, term: str = "vt100", width: int = 80, height: int = 24, width_pixels: int = 0,
                height_pixels: int = 0):
        """
            Asks the server for a pseudo-terminal.
        """
        ...

    def invoke_shell(self):
        """
            Starts the user's shell on the channel.
        """
        ...

    def recv(self, nbytes: int) -> bytes:
        """
            :returns: Up to ``nbytes`` of output, or ``b""`` at the end of the stream.
        """
        ...

    def recv_exit_status(self) -> int:
        """
            :returns: The exit status of the command, waiting for it.
        """
        ...

    def recv_ready(self) -> bool:
        """
            :returns: ``True`` when :meth:`recv` would not block.
        """
        ...

    def recv_stderr(self, nbytes: int) -> bytes:
        """
            :returns: Up to ``nbytes`` of error output, or ``b""`` at the end of the stream.
        """
        ...

    def recv_stderr_ready(self) -> bool:
        """
            :returns: ``True`` when :meth:`recv_stderr` would not block.
        """
        ...

    def send(self, data: Union[str, bytes]) -> int:
        """
            :returns: The number of bytes sent.
        """
        ...

    def send_ready(self) -> bool:
        """
            :returns: ``True`` when :meth:`send` would not block.
        """
        ...

    def sendall(self, data: Union[str, bytes]):
        """
            Sends all of ``data``.
        """
        ...

    def settimeout(self, timeout: Optional[float]):
        """
            Sets the timeout of blocking reads and writes.
        """
        ...

    def shutdown_write(self):
        """
            Sends end-of-file: no more data follows.
        """
        ...

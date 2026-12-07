"""
    .. module:: nativesshchannel
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`NativeSshChannel` of the ``native`` SSH backend.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional, Union

from ccai.protocols.ssh.sshconnection import SshChannel

from ccai.interop.protocols.ssh.backends.nativeerrors import NativeErrorTranslation
from ccai.interop.protocols.ssh.interfaces.isshchannel import ISshChannel
from ccai.interop.protocols.ssh.sshbackend import SSH_BACKEND_NATIVE, SshBackendObject


class NativeSshChannel(SshBackendObject, ISshChannel):
    """
        An SSH channel of the ``native`` backend: a codecraftai-protocol-ssh :class:`SshChannel` behind the
        paramiko-shaped methods of :class:`ISshChannel`.  Protocol errors of channel requests are raised as interop's
        own errors (:mod:`ccai.interop.protocols.ssh.backends.nativeerrors`).

        Unlike ``paramiko.Channel`` it has no ``in_buffer`` pipe; read with :meth:`SshBackend.read_channel`.

        :param channel: The codecraftai-protocol-ssh channel.
    """

    def __init__(self, channel: SshChannel):
        SshBackendObject.__init__(self, SSH_BACKEND_NATIVE)
        self._channel = channel
        return

    @property
    def closed(self) -> bool:
        """
            ``True`` once the channel is closed.
        """
        return self._channel.closed

    @property
    def eof_received(self) -> bool:
        """
            ``True`` once the server sent EOF: no more output follows what is buffered.
        """
        return self._channel.eof_received

    @property
    def native(self) -> SshChannel:
        """
            The codecraftai-protocol-ssh channel underneath.
        """
        return self._channel

    def close(self):
        """
            Closes the channel.
        """
        self._channel.close()
        return

    def exec_command(self, command: Union[str, bytes]):
        """
            Runs a command on the channel.
        """
        with NativeErrorTranslation():
            self._channel.exec_command(command)
        return

    def exit_status_ready(self) -> bool:
        """
            :returns: ``True`` once the exit status arrived or the channel is closed.
        """
        rtnval = self._channel.exit_status_ready()
        return rtnval

    def fileno(self) -> int:
        """
            :returns: A descriptor ``select`` reports readable while output or the end of the stream is waiting.
        """
        rtnval = self._channel.fileno()
        return rtnval

    def get_id(self) -> int:
        """
            :returns: The local channel number.
        """
        rtnval = self._channel.get_id()
        return rtnval

    def get_pty(self, term: str = "vt100", width: int = 80, height: int = 24, width_pixels: int = 0,
                height_pixels: int = 0):
        """
            Asks the server for a pseudo-terminal.
        """
        with NativeErrorTranslation():
            self._channel.get_pty(term=term, width=width, height=height, width_pixels=width_pixels,
                                  height_pixels=height_pixels)
        return

    def gettimeout(self) -> Optional[float]:
        """
            :returns: The timeout set with :meth:`settimeout`.
        """
        rtnval = self._channel.gettimeout()
        return rtnval

    def invoke_shell(self):
        """
            Starts the user's shell on the channel.
        """
        with NativeErrorTranslation():
            self._channel.invoke_shell()
        return

    def recv(self, nbytes: int) -> bytes:
        """
            Waits for output (bounded by :meth:`settimeout`, ``socket.timeout`` when it expires).

            :returns: Up to ``nbytes`` of output, or ``b""`` at the end of the stream.
        """
        rtnval = self._channel.recv(nbytes)
        return rtnval

    def recv_exit_status(self) -> int:
        """
            :returns: The exit status, waiting for it; -1 when the channel closed without one.
        """
        rtnval = self._channel.recv_exit_status()
        return rtnval

    def recv_ready(self) -> bool:
        """
            :returns: ``True`` when :meth:`recv` returns without waiting (output, or the end of the stream).
        """
        rtnval = self._channel.recv_ready()
        return rtnval

    def recv_stderr(self, nbytes: int) -> bytes:
        """
            :returns: Up to ``nbytes`` of error output, or ``b""`` at the end of the stream.
        """
        rtnval = self._channel.recv_stderr(nbytes)
        return rtnval

    def recv_stderr_ready(self) -> bool:
        """
            :returns: ``True`` when :meth:`recv_stderr` returns without waiting.
        """
        rtnval = self._channel.recv_stderr_ready()
        return rtnval

    def resize_pty(self, width: int = 80, height: int = 24, width_pixels: int = 0, height_pixels: int = 0):
        """
            Tells the server the terminal has a new size.
        """
        with NativeErrorTranslation():
            self._channel.resize_pty(width=width, height=height, pixel_width=width_pixels,
                                     pixel_height=height_pixels)
        return

    def send(self, data: Union[str, bytes]) -> int:
        """
            Sends data, waiting while the server's window is full (bounded by :meth:`settimeout`).

            :returns: The number of bytes sent: all of them.
        """
        rtnval = self._channel.send(data)
        return rtnval

    def send_ready(self) -> bool:
        """
            :returns: ``True`` when :meth:`send` would not wait for the server's window.
        """
        rtnval = self._channel.send_ready()
        return rtnval

    def sendall(self, data: Union[str, bytes]):
        """
            Sends all of ``data``.
        """
        self._channel.sendall(data)
        return

    def settimeout(self, timeout: Optional[float]):
        """
            Sets the timeout of blocking reads and writes (``socket.timeout`` when it expires).
        """
        self._channel.settimeout(timeout)
        return

    def shutdown_write(self):
        """
            Sends EOF: no more input follows.
        """
        self._channel.shutdown_write()
        return

    def __repr__(self) -> str:
        rtnval = "<NativeSshChannel id={} closed={} eof_received={}>".format(
            self._channel.get_id(), self._channel.closed, self._channel.eof_received)
        return rtnval

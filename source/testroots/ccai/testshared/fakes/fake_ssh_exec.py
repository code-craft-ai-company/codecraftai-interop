"""
    .. module:: fake_ssh_exec
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: A fake paramiko-shaped exec channel that records what would go on the wire.

    :class:`FakeExecClient` stands in for a connected :class:`paramiko.SSHClient`; its transport opens a
    :class:`FakeExecChannel` that records the command, every chunk sent to the command's standard input and the
    order of the send / shutdown_write events.  Like ``cat``, the channel echoes its standard input to stdout once
    the write side is shut down.  No socket is opened.

    :func:`make_fake_exec_client` gives the client of either SSH backend: the paramiko-shaped fake itself, or the
    fake behind the ``native`` backend's :class:`NativeSshClient` wrapper (whose transport and channels wrap the
    fake's), so the same test runs through each backend's code path.
"""

from typing import List, Optional


class FakeSocket:

    def getpeername(self):
        return ("127.0.0.1", 22)


class FakeExecChannel:

    def __init__(self, *, closed_before_input: bool = False, hang: bool = False, max_send: int = 3):
        """
            :param closed_before_input: The remote end has already finished and closed the channel when the
                                        command starts, so nothing may be sent.
            :param hang: The command never finishes (used to provoke the inactivity timeout).
            :param max_send: The most bytes one ``send`` call accepts, to exercise partial sends.
        """
        self.command = None
        self.pty = None
        self.events: List[tuple] = []
        self.sent = bytearray()
        self.write_shut = False
        self.close_called = False
        self._hang = hang
        self._max_send = max_send
        self._out = bytearray()
        self._finished = closed_before_input
        self.closed = closed_before_input
        self.eof_received = closed_before_input
        return

    def get_pty(self, **kwargs):
        self.pty = kwargs
        self.events.append(("get_pty",))
        return

    def exec_command(self, command):
        self.command = command
        self.events.append(("exec_command",))
        return

    def exit_status_ready(self) -> bool:
        return self._finished

    def recv_ready(self) -> bool:
        return len(self._out) > 0

    def recv_stderr_ready(self) -> bool:
        return False

    def recv(self, nbytes: int) -> bytes:
        data = bytes(self._out[:nbytes])
        del self._out[:nbytes]
        return data

    def recv_stderr(self, nbytes: int) -> bytes:
        return b""

    def send_ready(self) -> bool:
        return True

    def send(self, data: bytes) -> int:
        if self.closed:
            raise OSError("Socket is closed")
        accepted = bytes(data[:self._max_send])
        self.sent.extend(accepted)
        self.events.append(("send", len(accepted)))
        return len(accepted)

    def shutdown_write(self):
        self.write_shut = True
        self.events.append(("shutdown_write",))
        if not self._hang:
            self._out.extend(self.sent)
            self._finished = True
            self.eof_received = True
        return

    def recv_exit_status(self) -> int:
        return 0

    def close(self):
        self.close_called = True
        return


class FakeExecTransport:

    def __init__(self, channel: FakeExecChannel):
        self._channel = channel
        self.sock = FakeSocket()
        return

    def open_session(self, window_size: Optional[int] = None, max_packet_size: Optional[int] = None,
                     timeout: Optional[float] = None) -> FakeExecChannel:
        return self._channel


class FakeExecClient:

    def __init__(self, channel: Optional[FakeExecChannel] = None):
        self.channel = channel if channel is not None else FakeExecChannel()
        self._transport = FakeExecTransport(self.channel)
        self.closed = False
        return

    def get_transport(self) -> FakeExecTransport:
        return self._transport

    def close(self):
        self.closed = True
        return


def make_fake_exec_client(backend: str, channel: Optional[FakeExecChannel] = None):
    """
        :param backend: "paramiko" or "native".
        :param channel: The channel the client's transport opens; a new :class:`FakeExecChannel` when ``None``.

        :returns: A :class:`FakeExecClient` ("paramiko"), or one wrapped in :class:`NativeSshClient` ("native").
    """
    client = FakeExecClient(channel)
    rtnval = client
    if backend == "native":
        from ccai.interop.protocols.ssh.backends.nativesshclient import NativeSshClient
        rtnval = NativeSshClient(client)
    return rtnval

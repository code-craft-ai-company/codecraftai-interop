"""
    .. module:: fake_native_channel
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: A stand-in for a codecraftai-protocol-ssh ``SshChannel``, for the ``native`` backend unit tests.

    :class:`FakeNativeChannel` has the receive API of protocol-ssh's channel that interop's native backend uses:
    ``recv(size, timeout)`` / ``recv_stderr(size, timeout)`` return ``b""`` both when the wait expires and at the end
    of the stream (told apart by ``eof_received`` / ``closed``), ``recv_ready()`` / ``recv_stderr_ready()``, plus the
    request methods, which are recorded in :attr:`calls`.  Tests wrap it in :class:`NativeSshChannel`.  Output is
    fed with :meth:`feed` (or by a script that starts when the first command is sent).
"""

from typing import List, Optional, Sequence, Tuple

import threading
import time


class FakeNativeChannel:
    """
        :param blocking: ``False`` makes ``recv`` return at once when nothing is buffered (instead of waiting for the
                         timeout), for tests that only need the "nothing arrived" answer.
        :param script: ``(delay_seconds, bytes)`` output chunks fed by a named thread once :meth:`sendall` is first
                       called (the command was sent).
    """

    def __init__(self, blocking: bool = True, script: Optional[Sequence[Tuple[float, bytes]]] = None):
        self.calls: List[tuple] = []
        self.sent: List[object] = []
        self.eof_received = False
        self.closed = False
        self._blocking = blocking
        self._script = list(script) if script is not None else []
        self._stdout = bytearray()
        self._stderr = bytearray()
        self._condition = threading.Condition()
        self._feeder = None
        return

    # Feeding ---------------------------------------------------------------------------------------------------

    def feed(self, data: bytes):
        with self._condition:
            self._stdout.extend(data)
            self._condition.notify_all()
        return

    def feed_stderr(self, data: bytes):
        with self._condition:
            self._stderr.extend(data)
            self._condition.notify_all()
        return

    def feed_eof(self):
        with self._condition:
            self.eof_received = True
            self._condition.notify_all()
        return

    def _run_script(self, script: Sequence[Tuple[float, bytes]]):
        for delay, chunk in script:
            time.sleep(delay)
            self.feed(chunk)
        return

    # The protocol-ssh SshChannel API ---------------------------------------------------------------------------

    def _read(self, buffer: bytearray, size: int, timeout: Optional[float]) -> bytes:
        with self._condition:
            if self._blocking:
                self._condition.wait_for(lambda: len(buffer) > 0 or self.eof_received or self.closed, timeout)
            data = bytes(buffer[:size])
            del buffer[:size]
        return data

    def recv(self, size: int = 1024, timeout: Optional[float] = None) -> bytes:
        rtnval = self._read(self._stdout, size, timeout)
        return rtnval

    def recv_stderr(self, size: int = 1024, timeout: Optional[float] = None) -> bytes:
        rtnval = self._read(self._stderr, size, timeout)
        return rtnval

    def recv_ready(self) -> bool:
        with self._condition:
            rtnval = len(self._stdout) > 0
        return rtnval

    def recv_stderr_ready(self) -> bool:
        with self._condition:
            rtnval = len(self._stderr) > 0
        return rtnval

    def sendall(self, data):
        self.calls.append(("sendall", data))
        self.sent.append(data)
        if len(self._script) > 0 and self._feeder is None:
            script = self._script
            self._script = []
            self._feeder = threading.Thread(target=self._run_script, args=(script,),
                                            name="fake-native-channel-feeder", daemon=True)
            self._feeder.start()
        return

    def get_pty(self, **kwargs):
        self.calls.append(("get_pty", kwargs))
        return

    def invoke_shell(self, **kwargs):
        self.calls.append(("invoke_shell",))
        return

    def exec_command(self, command, **kwargs):
        self.calls.append(("exec_command", command))
        return

    def get_id(self) -> int:
        return 0

    def close(self):
        with self._condition:
            self.closed = True
            self._condition.notify_all()
        return

    def join_feeder(self, timeout: float = 10.0):
        """
            Waits for the script thread to end (tests call it so no thread outlives them).
        """
        if self._feeder is not None:
            self._feeder.join(timeout)
        return


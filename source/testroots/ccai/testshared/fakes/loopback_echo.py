"""
    .. module:: loopback_echo
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: A TCP echo service on 127.0.0.1, the far end of the SSH port forwarding tests.

    Copied (trimmed) from codecraftai-protocol-ssh's OpenSSH test bed; every thread is named.
"""

import socket
import threading

LOOPBACK = "127.0.0.1"


class LoopbackEchoServer:
    """
        Echoes every connection on 127.0.0.1 and an ephemeral port until :meth:`close` (a context manager).
    """

    def __init__(self):
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind((LOOPBACK, 0))
        self.listener.listen(8)
        self.listener.settimeout(0.2)
        self.port = self.listener.getsockname()[1]
        self.running = True
        self.connections = []
        self.workers = []
        self.accept_thread = threading.Thread(target=self._accept_loop, name="loopback-echo-accept", daemon=True)
        self.accept_thread.start()
        return

    def _accept_loop(self):
        while self.running:
            try:
                connection, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            connection.settimeout(None)
            self.connections.append(connection)
            worker = threading.Thread(target=self._echo, args=(connection,), name="loopback-echo-worker", daemon=True)
            self.workers.append(worker)
            worker.start()
        return

    @staticmethod
    def _echo(connection: socket.socket):
        try:
            while True:
                data = connection.recv(65536)
                if len(data) == 0:
                    break
                connection.sendall(data)
        except OSError:
            # The test closed the connection, or the echo server is stopping (WinError 10053/10054 on Windows).
            pass
        finally:
            connection.close()
        return

    def close(self):
        self.running = False
        try:
            self.listener.close()
        except OSError:
            pass
        for connection in list(self.connections):
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                connection.close()
            except OSError:
                pass
        self.accept_thread.join(timeout=5)
        for worker in self.workers:
            worker.join(timeout=5)
        return

    def __enter__(self) -> "LoopbackEchoServer":
        return self

    def __exit__(self, ex_type, ex_val, ex_tb) -> bool:
        self.close()
        return False


def echo_round_trip(port: int, payload: bytes, timeout: float = 20.0) -> bytes:
    """
        Connects to 127.0.0.1:port, sends ``payload``, half-closes and reads until the far end closes.

        :returns: Everything that came back.
    """
    received = bytearray()
    with socket.create_connection((LOOPBACK, port), timeout=timeout) as connection:
        connection.sendall(payload)
        while len(received) < len(payload):
            chunk = connection.recv(65536)
            if len(chunk) == 0:
                break
            received.extend(chunk)
    return bytes(received)

"""
    Test module for SshTunnel functionality.
"""

import time
import urllib.parse

import ccai.testbase as testbase
from ccai.testbase.mocking import create_module_patch

from ccai.interop.protocols.ssh import sshtunnel
from ccai.interop.protocols.ssh.backends.nativesshclient import NativeSshClient
from ccai.testshared.sshbackendcases import SSH_TEST_BACKENDS

# The tunnel tests run with the client of each backend (W12 P2): the dummy client itself (paramiko-shaped), or
# the dummy behind the native backend's NativeSshClient, whose transport and channels wrap the dummy's.
# test_connection_string_round_trips_special_characters only formats a string, with no client.


def make_client(ssh_backend, client):
    rtnval = client
    if ssh_backend == "native":
        rtnval = NativeSshClient(client)
    return rtnval


class DummyTransport:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class DummyThread:
    def __init__(self, alive: bool = False):
        self.started = False
        self._alive = alive

    def start(self):
        self.started = True
        return None

    def is_alive(self):
        return self._alive

    def join(self, timeout=None):
        self._alive = False
        return None


class DummySocket:
    def __init__(self, port=0):
        self._port = port if port != 0 else 5432
        self.closed = False
        self.bound_address = None
        self.listening = False

    def setsockopt(self, level, optname, value):
        pass

    def bind(self, address):
        self.bound_address = address

    def getsockname(self):
        return ('127.0.0.1', self._port)

    def listen(self, backlog):
        self.listening = True

    def close(self):
        self.closed = True

    def accept(self):
        # Mock accept that raises an exception to exit the loop
        raise OSError("Mock socket closed")


class DummySSHClient:
    def __init__(self):
        self.closed = False
        self.transport = DummyTransport()

    def get_transport(self):
        return self.transport

    def close(self):
        self.closed = True


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_tunnel_direct_creation_fails(ssh_backend):
    """
        Test that direct SshTunnel creation raises RuntimeError.
    """
    ssh_client = make_client(ssh_backend, DummySSHClient())
    
    try:
        sshtunnel.SshTunnel(ssh_client, 5433, 'localhost', 5432)
        testbase.assert_equal(True, False, "Should have raised RuntimeError")
    except RuntimeError as e:
        testbase.assert_equal("SshTunnel instances should only be created through SshAgent.open_tunnel() method" in str(e), True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_tunnel_internal_creation(ssh_backend):
    """
        Test that internal tunnel creation works correctly.
    """
    ssh_client = make_client(ssh_backend, DummySSHClient())
    
    with create_module_patch(sshtunnel.socket, "socket") as mock_socket:
        mock_socket.configure(side_effect=lambda af, sock_type: DummySocket(5433))
        
        with create_module_patch(sshtunnel.threading, "Thread") as mock_thread:
            mock_thread_instance = DummyThread()
            mock_thread.configure(return_value=mock_thread_instance)
            mock_thread_instance.start = lambda: None
            
            tunnel = sshtunnel.SshTunnel._create_internal(ssh_client, 5433, 'localhost', 5432)
            
            testbase.assert_equal(tunnel.local_port, 5433)
            testbase.assert_equal(tunnel.remote_host, 'localhost')
            testbase.assert_equal(tunnel.remote_port, 5432)
            testbase.assert_equal(tunnel.is_active, True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_tunnel_context_manager(ssh_backend):
    """
        Test that tunnel works as a context manager.
    """
    ssh_client = make_client(ssh_backend, DummySSHClient())
    
    with create_module_patch(sshtunnel.socket, "socket") as mock_socket:
        mock_socket.configure(side_effect=lambda af, sock_type: DummySocket(5433))
        
        with create_module_patch(sshtunnel.threading, "Thread") as mock_thread:
            mock_thread_instance = DummyThread(alive=False)
            mock_thread.configure(return_value=mock_thread_instance)
            mock_thread_instance.start = lambda: None
            mock_thread_instance.is_alive = lambda: False
            
            tunnel = sshtunnel.SshTunnel._create_internal(ssh_client, 5433, 'localhost', 5432)
            
            with tunnel:
                testbase.assert_equal(tunnel.is_active, True)
            
            # Should be shut down after exiting context
            testbase.assert_equal(tunnel.is_active, False)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_get_connection_string(ssh_backend):
    """
        Test generating connection strings.
    """
    ssh_client = make_client(ssh_backend, DummySSHClient())
    
    with create_module_patch(sshtunnel.socket, "socket") as mock_socket:
        mock_socket.configure(side_effect=lambda af, sock_type: DummySocket(5433))
        
        with create_module_patch(sshtunnel.threading, "Thread") as mock_thread:
            mock_thread_instance = DummyThread()
            mock_thread.configure(return_value=mock_thread_instance)
            mock_thread_instance.start = lambda: None
            
            tunnel = sshtunnel.SshTunnel._create_internal(ssh_client, 5433, 'localhost', 5432)
            
            # Test PostgreSQL connection string
            conn_str = tunnel.get_connection_string('mydb', 'user', db_type='postgresql')
            testbase.assert_equal(conn_str, 'postgresql://user@127.0.0.1:5433/mydb')
            
            # Test MySQL connection string
            conn_str = tunnel.get_connection_string('mydb', 'user', db_type='mysql')
            testbase.assert_equal(conn_str, 'mysql://user@127.0.0.1:5433/mydb')
            
            # Test basic host:port
            conn_str = tunnel.get_connection_string()
            testbase.assert_equal(conn_str, '127.0.0.1:5433')
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_tunnel_properties(ssh_backend):
    """
        Test tunnel properties.
    """
    ssh_client = make_client(ssh_backend, DummySSHClient())
    
    with create_module_patch(sshtunnel.socket, "socket") as mock_socket:
        mock_socket.configure(side_effect=lambda af, sock_type: DummySocket(5433))
        
        with create_module_patch(sshtunnel.threading, "Thread") as mock_thread:
            mock_thread_instance = DummyThread()
            mock_thread.configure(return_value=mock_thread_instance)
            mock_thread_instance.start = lambda: None
            
            tunnel = sshtunnel.SshTunnel._create_internal(ssh_client, 5433, 'db.example.com', 3306)
            
            testbase.assert_equal(tunnel.local_port, 5433)
            testbase.assert_equal(tunnel.remote_host, 'db.example.com')
            testbase.assert_equal(tunnel.remote_port, 3306)
            testbase.assert_equal(tunnel.is_active, True)
    return


class ActiveTransport:
    def is_active(self):
        return True


class ActiveSSHClient:
    def __init__(self):
        self.closed = False

    def get_transport(self):
        return ActiveTransport()

    def close(self):
        self.closed = True


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_tunnel_shutdown_is_prompt_and_stops_the_forward_thread(ssh_backend):
    """
        MYT-348: shutdown() returns promptly and the forwarding thread does not stay blocked in accept().
        The tunnel listens on 127.0.0.1 only; no SSH connection is made.
    """
    tunnel = sshtunnel.SshTunnel._create_internal(make_client(ssh_backend, ActiveSSHClient()), 0, "localhost", 5432)
    thread = tunnel._forward_thread
    testbase.assert_equal(thread.name, sshtunnel.TUNNEL_FORWARD_THREAD_NAME)
    start = time.time()
    tunnel.shutdown()
    elapsed = time.time() - start
    alive = thread.is_alive()
    testbase.assert_true(elapsed < 2.0 and not alive,
                         "shutdown took %.1fs, forward thread alive afterwards: %s" % (elapsed, alive))
    return


def test_connection_string_round_trips_special_characters():
    """
        MYT-729: user name, password and database name are percent-encoded in the connection string.
    """
    tunnel = sshtunnel.SshTunnel.__new__(sshtunnel.SshTunnel)
    tunnel._actual_local_port = 15432
    url = tunnel.get_connection_string("my/db", "app@corp", "p@ss/w:rd")
    parts = urllib.parse.urlsplit(url)
    testbase.assert_equal(parts.hostname, "127.0.0.1", "url=%s" % url)
    testbase.assert_equal(parts.port, 15432, "url=%s" % url)
    testbase.assert_equal(urllib.parse.unquote(parts.username or ""), "app@corp", "url=%s" % url)
    testbase.assert_equal(urllib.parse.unquote(parts.password or ""), "p@ss/w:rd", "url=%s" % url)
    testbase.assert_equal(urllib.parse.unquote(parts.path), "/my/db", "url=%s" % url)
    return

"""
    .. module:: sshbackend
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The SSH backend switch: the :class:`SshBackend` interface that the SSH libraries are used through,
               and the resolution of the backend an agent or session uses.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>

    interop runs its SSH connections on one of two libraries (W12 P2; the default is ``"native"`` since 1.10.0,
    W12 P4):

    * ``"native"`` (the default): codecraftai-protocol-ssh.  The objects interop hands out are interop's own types
      (:mod:`ccai.interop.protocols.ssh.backends.nativesshclient` and its siblings), which offer the paramiko-shaped
      methods of the interfaces in :mod:`ccai.interop.protocols.ssh.interfaces`.
    * ``"paramiko"`` (opt-in, until interop 2.0 removes it): paramiko, as interop did up to 1.9.0.  The objects
      interop hands out (clients, transports, channels, SFTP clients) are paramiko's own, unchanged.

    The backend of an :class:`SshAgent` / :class:`SshSession` is chosen when it is created, in this order:

    1. the ``backend`` argument of the constructor (or of :meth:`SshBase.connect`);
    2. the ``ssh_backend`` attribute of the primary credential, when the credential has one (read with ``getattr``,
       so any credential class may carry it; ``None`` means "not set");
    3. the environment variable ``CCAI_SSH_BACKEND``;
    4. ``"native"`` (``"paramiko"`` up to interop 1.9.0).

    Values are compared without case and surrounding spaces.  Any other value is a :class:`ConfigurationError`
    that names the allowed values.  Sessions opened from an agent or a basis session use the backend of that agent
    or session.  Every library specific call of interop goes through :class:`SshBackend`, and paramiko is imported
    only by :mod:`ccai.interop.protocols.ssh.backends.paramikobackend`, so removing paramiko (W12 P4) means deleting
    that module and the names that refer to it here.
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Any, Dict, Optional, Sequence, Tuple

import importlib
import os
import threading

from ccai.errors.exceptions import AbstractMethodError, ConfigurationError

from ccai.xmodules.xlogging.enhancedloggers import getEnhancedLogger

from ccai.interop.protocols.ssh.interfaces.isshchannel import ISshChannel
from ccai.interop.protocols.ssh.interfaces.isshclient import ISshClient
from ccai.interop.protocols.ssh.interfaces.isshsftpclient import ISshSftpClient

logger = getEnhancedLogger()

SSH_BACKEND_PARAMIKO = "paramiko"
SSH_BACKEND_NATIVE = "native"

# The backends interop can run SSH on, and the default.  W12 P4: native is the default since 1.10.0 (paramiko
# up to 1.9.0); interop 2.0 removes "paramiko".
SSH_BACKENDS = (SSH_BACKEND_PARAMIKO, SSH_BACKEND_NATIVE)
DEFAULT_SSH_BACKEND = SSH_BACKEND_NATIVE

# The environment variable and the credential attribute that select a backend when no argument does.
SSH_BACKEND_ENVIRONMENT_VARIABLE = "CCAI_SSH_BACKEND"
SSH_BACKEND_CREDENTIAL_ATTRIBUTE = "ssh_backend"

# Where each backend is implemented, and the package it needs.
SSH_BACKEND_MODULES = {
    SSH_BACKEND_PARAMIKO: ("ccai.interop.protocols.ssh.backends.paramikobackend", "ParamikoSshBackend", "paramiko"),
    SSH_BACKEND_NATIVE: ("ccai.interop.protocols.ssh.backends.nativebackend", "NativeSshBackend",
                         "codecraftai-protocol-ssh"),
}

# The labels of the places a backend can be selected from, for the debug log.
SOURCE_ARGUMENT = "the 'backend' argument"
SOURCE_CREDENTIAL = "the credential attribute '{}'".format(SSH_BACKEND_CREDENTIAL_ATTRIBUTE)
SOURCE_ENVIRONMENT = "the environment variable {}".format(SSH_BACKEND_ENVIRONMENT_VARIABLE)
SOURCE_DEFAULT = "the default"

_BACKEND_INSTANCES: Dict[str, "SshBackend"] = {}
_BACKEND_LOCK = threading.RLock()


class SshBackend:
    """
        The interface interop uses an SSH library through.  It holds every call that differs between the libraries:
        creating and connecting clients, the host key policy, key loading, SFTP sessions and reading a channel with
        a timeout.  Everything else interop does goes through the paramiko-shaped methods of the objects the backend
        creates (see :mod:`ccai.interop.protocols.ssh.interfaces`).

        Implementations: :class:`ParamikoSshBackend` (``"paramiko"``) and :class:`NativeSshBackend` (``"native"``).
    """

    def __init__(self, name: str, library: str):
        """
            :param name: The backend name, one of :data:`SSH_BACKENDS`.
            :param library: The name of the package the backend runs on, for messages.
        """
        self._name = name
        self._library = library
        return

    @property
    def library(self) -> str:
        """
            The package this backend runs on.
        """
        return self._library

    @property
    def name(self) -> str:
        """
            The backend name, one of :data:`SSH_BACKENDS`.
        """
        return self._name

    @property
    def error_types(self) -> Tuple[type, ...]:
        """
            The exception classes of the library that callers of this backend may see, in addition to interop's own
            :class:`SshError` family and the built-in :class:`OSError` / :class:`TimeoutError` classes.  paramiko:
            ``(paramiko.SSHException,)``; native: ``()`` (its errors are raised as interop's own classes).
        """
        raise AbstractMethodError("SshBackend.error_types must be overloaded by '{}'.".format(type(self).__name__)) from None

    @property
    def retryable_connection_errors(self) -> Tuple[type, ...]:
        """
            The exception classes a connection attempt of this backend raises when the server is not reachable yet
            or refuses the login while it is being set up; used by ``UNDER_CONSTRUCTION_SSH_ASPECTS``.
        """
        raise AbstractMethodError("SshBackend.retryable_connection_errors must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def apply_host_key_policy(self, ssh_client: ISshClient, verify_host_keys: bool, known_hosts_path: Optional[str]):
        """
            Configures the host key verification of a client before it connects.

            :param ssh_client: The client, created by :meth:`create_client` or :meth:`create_jumped_client`.
            :param verify_host_keys: ``True`` loads the system known_hosts file (and ``known_hosts_path``) and
                                     rejects unknown host keys; ``False`` accepts unknown host keys.
            :param known_hosts_path: An extra known_hosts file to load when host keys are verified, or ``None``.
        """
        raise AbstractMethodError("SshBackend.apply_host_key_policy must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def connect(self, ssh_client: ISshClient, hostname: str, *, port: int, username: str, password: Optional[str],
                pkey: Any, allow_agent: Optional[bool], look_for_keys: bool, sock: Any = None,
                aspects: Any = None):
        """
            Connects and authenticates a client.

            :param ssh_client: The client to connect.
            :param hostname: The host to connect to; also the name its host key is looked up under.
            :param port: The port of the SSH service.
            :param username: The user to log in as.
            :param password: The password, or ``None``.
            :param pkey: A private key from :meth:`load_private_key` / :meth:`load_private_key_file`, or ``None``.
            :param allow_agent: ``True`` to offer the keys of the ssh-agent at ``SSH_AUTH_SOCK``.
            :param look_for_keys: ``True`` to try the user's default private key files.
            :param sock: An already connected socket-like object to run the connection over (a jump host channel or
                         a ProxyCommand), or ``None`` to connect to ``hostname`` and ``port``.
            :param aspects: The aspects of the agent or session (timeouts, D31).
        """
        raise AbstractMethodError("SshBackend.connect must be overloaded by '{}'.".format(type(self).__name__)) from None

    def create_client(self) -> ISshClient:
        """
            :returns: A new client that is not connected yet.
        """
        raise AbstractMethodError("SshBackend.create_client must be overloaded by '{}'.".format(type(self).__name__)) from None

    def create_jumped_client(self, jump_client: ISshClient) -> ISshClient:
        """
            :param jump_client: The connected client of the jump host.

            :returns: A new client whose connection will run over a channel of ``jump_client``; closing it also
                      closes the jump host client.
        """
        raise AbstractMethodError("SshBackend.create_jumped_client must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def create_proxy_command(self, command: str) -> Any:
        """
            :param command: A ProxyCommand command line.

            :returns: A socket-like object that runs the command and talks to it over its stdin and stdout, to
                      pass to :meth:`connect` as ``sock``.
        """
        raise AbstractMethodError("SshBackend.create_proxy_command must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def get_supported_key_types(self) -> list:
        """
            :returns: The private key types this backend loads, as ``(label, class)`` tuples in the order they are
                      tried.
        """
        raise AbstractMethodError("SshBackend.get_supported_key_types must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def load_private_key(self, keyraw: str, keypasswd: Optional[str]) -> Any:
        """
            Loads a private key from its text.

            :param keyraw: The private key text (OpenSSH or PEM format).
            :param keypasswd: The passphrase of an encrypted key, or ``None``.

            :returns: The key object, for :meth:`connect`.

            :raises ConfigurationError: When the text is not a private key this backend can load.  The message never
                                        shows the key text or the passphrase.
        """
        raise AbstractMethodError("SshBackend.load_private_key must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def load_private_key_file(self, keyfile: str, keypasswd: Optional[str]) -> Any:
        """
            Loads a private key from a file.

            :param keyfile: The path of the key file, with '~' and environment variables already expanded.
            :param keypasswd: The passphrase of an encrypted key, or ``None``.

            :returns: The key object, for :meth:`connect`.

            :raises ConfigurationError: When the file does not hold a private key this backend can load.
        """
        raise AbstractMethodError("SshBackend.load_private_key_file must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def open_direct_tcpip(self, ssh_client: ISshClient, destination: Tuple[str, int], source: Tuple[str, int],
                          aspects: Any = None) -> ISshChannel:
        """
            Opens a 'direct-tcpip' channel through a connected client, for a jump host.

            :param ssh_client: The connected client of the jump host.
            :param destination: The ``(host, port)`` the server connects to.
            :param source: The ``(address, port)`` the connection is reported to come from.
            :param aspects: The aspects of the agent or session (timeouts, D31).

            :returns: The open channel.
        """
        raise AbstractMethodError("SshBackend.open_direct_tcpip must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def open_sftp(self, ssh_client: ISshClient) -> ISshSftpClient:
        """
            Starts an SFTP session on a new channel of a connected client.

            :param ssh_client: The connected client.

            :returns: The SFTP client; ``close()`` ends the session.
        """
        raise AbstractMethodError("SshBackend.open_sftp must be overloaded by '{}'.".format(type(self).__name__)) from None

    def owns(self, ssh_object: Any) -> bool:
        """
            :param ssh_object: A client, transport, channel or SFTP client.

            :returns: ``True`` if the object was made by this backend.
        """
        raise AbstractMethodError("SshBackend.owns must be overloaded by '{}'.".format(type(self).__name__)) from None

    def read_channel(self, channel: ISshChannel, size: int, timeout: float) -> bytes:
        """
            Reads the output (stdout) of a channel, waiting at most ``timeout`` seconds for it.

            :param channel: The channel.
            :param size: The most bytes to return.
            :param timeout: The longest wait in seconds.

            :returns: Between 1 and ``size`` bytes, or ``b""`` once the output has ended (the server sent EOF or
                      closed the channel) and everything was read.

            :raises SshTimeout: When nothing arrived within ``timeout`` seconds and the output has not ended.
        """
        raise AbstractMethodError("SshBackend.read_channel must be overloaded by '{}'.".format(type(self).__name__)) from None

    def read_channel_stderr_nowait(self, channel: ISshChannel, size: int) -> bytes:
        """
            Takes what is already buffered of a channel's stderr, without waiting.

            :param channel: The channel.
            :param size: The most bytes to return.

            :returns: Up to ``size`` bytes, or ``b""`` when nothing is buffered or the stream has ended.
        """
        raise AbstractMethodError("SshBackend.read_channel_stderr_nowait must be overloaded by '{}'.".format(
            type(self).__name__)) from None

    def __repr__(self) -> str:
        rtnval = "<{} name={!r} library={!r}>".format(type(self).__name__, self._name, self._library)
        return rtnval


class SshBackendObject:
    """
        The base of the interop-owned SSH objects a backend hands out (the ``native`` backend's clients, transports,
        channels and SFTP clients).  It records which backend made the object, so the functions that are given one
        (for example :func:`ssh_execute_command_in_channel`) use the same backend.  Objects that are not
        :class:`SshBackendObject` instances, which includes paramiko's own objects, belong to the ``paramiko``
        backend.
    """

    def __init__(self, backend_name: str):
        """
            :param backend_name: The name of the backend that made the object.
        """
        self._backend_name = backend_name
        return

    @property
    def backend_name(self) -> str:
        """
            The name of the backend that made this object.
        """
        return self._backend_name


def normalize_ssh_backend_name(value: Any, source: str) -> str:
    """
        Checks a backend name and brings it into its canonical form (lower case, without surrounding spaces).

        :param value: The value that was given.
        :param source: Where the value came from, for the error message.

        :returns: One of :data:`SSH_BACKENDS`.

        :raises ConfigurationError: When the value is not one of the allowed backend names.
    """
    candidate = None
    if isinstance(value, str):
        candidate = value.strip().lower()

    if candidate is None or candidate not in SSH_BACKENDS:
        allowed = ", ".join("'{}'".format(name) for name in SSH_BACKENDS)
        err_msg_lines = [
            "Unknown SSH backend {!r} given by {}.".format(value, source),
            "ALLOWED: {}".format(allowed),
            "Pass backend=..., set the credential's '{}' attribute or the environment variable {} to one of them.".format(
                SSH_BACKEND_CREDENTIAL_ATTRIBUTE, SSH_BACKEND_ENVIRONMENT_VARIABLE)
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise ConfigurationError(err_msg) from None

    return candidate


def resolve_ssh_backend_name(backend: Optional[str] = None, credential: Optional[Any] = None,
                             environ: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    """
        Decides which backend to use: the ``backend`` argument, else the credential's ``ssh_backend`` attribute, else
        the environment variable ``CCAI_SSH_BACKEND``, else ``"paramiko"``.  An empty environment variable counts as
        not set.

        :param backend: The backend that was asked for explicitly, or ``None``.
        :param credential: The primary credential; its ``ssh_backend`` attribute is read with ``getattr`` when it has
                           one (``None`` counts as not set).
        :param environ: The environment to read, ``os.environ`` when ``None``.

        :returns: The backend name and a description of where it came from.

        :raises ConfigurationError: When the selected value is not one of :data:`SSH_BACKENDS`.
    """
    if environ is None:
        environ = os.environ

    name = None
    source = None

    if backend is not None:
        name = normalize_ssh_backend_name(backend, SOURCE_ARGUMENT)
        source = SOURCE_ARGUMENT

    if name is None and credential is not None:
        credential_value = getattr(credential, SSH_BACKEND_CREDENTIAL_ATTRIBUTE, None)
        if credential_value is not None:
            name = normalize_ssh_backend_name(credential_value, SOURCE_CREDENTIAL)
            source = SOURCE_CREDENTIAL

    if name is None:
        environment_value = environ.get(SSH_BACKEND_ENVIRONMENT_VARIABLE, None)
        if environment_value is not None and len(environment_value.strip()) > 0:
            name = normalize_ssh_backend_name(environment_value, SOURCE_ENVIRONMENT)
            source = SOURCE_ENVIRONMENT

    if name is None:
        name = DEFAULT_SSH_BACKEND
        source = SOURCE_DEFAULT

    return name, source


def get_ssh_backend(name: str) -> SshBackend:
    """
        Returns the backend of a name, importing its module the first time.  paramiko is only imported when the
        ``paramiko`` backend is used.

        :param name: One of :data:`SSH_BACKENDS` (other spellings are normalized as by
                     :func:`normalize_ssh_backend_name`).

        :returns: The backend object, shared by every user of the backend.

        :raises ConfigurationError: When the name is not a backend, or the package the backend needs is not installed.
    """
    canonical = normalize_ssh_backend_name(name, "the backend name")

    try:
        backend = _load_ssh_backend(canonical)
    except ImportError as import_err:
        _, _, package_name = SSH_BACKEND_MODULES[canonical]
        err_msg_lines = [
            "The SSH backend '{}' needs the package '{}', which could not be imported.".format(canonical, package_name),
            "IMPORT ERROR: {}".format(import_err),
            "Install the package, or select another backend ({}).".format(", ".join(SSH_BACKENDS))
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise ConfigurationError(err_msg) from import_err

    return backend


def _load_ssh_backend(canonical: str) -> SshBackend:
    """
        Imports the module of a backend the first time and creates its (shared) backend object.

        :param canonical: A name from :data:`SSH_BACKENDS`.

        :returns: The backend object.

        :raises ImportError: When the module, or the package it needs, cannot be imported.
    """
    with _BACKEND_LOCK:
        backend = _BACKEND_INSTANCES.get(canonical, None)
        if backend is None:
            module_name, class_name, _ = SSH_BACKEND_MODULES[canonical]
            backend_module = importlib.import_module(module_name)
            backend_class = getattr(backend_module, class_name)
            backend = backend_class()
            _BACKEND_INSTANCES[canonical] = backend

    return backend


def ssh_backend_for(ssh_object: Any) -> SshBackend:
    """
        The backend an SSH object belongs to: the backend that made an interop-owned object
        (:class:`SshBackendObject`), and the ``paramiko`` backend for anything else (paramiko's own objects and
        objects shaped like them).

        :param ssh_object: A client, transport, channel or SFTP client.

        :returns: The backend to use with the object.
    """
    if isinstance(ssh_object, SshBackendObject):
        backend = get_ssh_backend(ssh_object.backend_name)
    else:
        # The paramiko-typed compatibility: interop's API has always accepted paramiko objects (W12 P4 removes it).
        backend = get_ssh_backend(SSH_BACKEND_PARAMIKO)
    return backend


def available_ssh_backends() -> Sequence[SshBackend]:
    """
        The backends whose package is installed, in the order of :data:`SSH_BACKENDS`.  A backend whose package
        cannot be imported is left out (it is reported when it is selected, see :func:`get_ssh_backend`).

        :returns: The backend objects.
    """
    backends = []
    for name in SSH_BACKENDS:
        try:
            backend = _load_ssh_backend(name)
            backends.append(backend)
        except ImportError as import_err:
            # Purposefully handled: an SSH library that is not installed contributes nothing to the tables built
            # from every backend.  Selecting that backend still raises a ConfigurationError (get_ssh_backend).
            logger.debug("The SSH backend %r is not available: %s", name, import_err)
    return backends

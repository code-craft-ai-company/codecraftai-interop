"""
    Tests of the SSH backend switch (W12 P2): how SshAgent / SshSession choose their backend, what the backend's
    tables hold, and that interop works without paramiko.  interop 2.0 removed the "paramiko" backend (W12 P4):
    "native" is the only one, and selecting "paramiko" from any source is a ConfigurationError that says so.
"""

import logging
import os
import subprocess
import sys
import textwrap

import ccai.testbase as testbase
from ccai.credentials.sshcredential import SshCredential
from ccai.errors.exceptions import ConfigurationError

from ccai.interop.protocols.ssh import sshaspects, sshbackend
from ccai.interop.protocols.ssh.backends.nativesshclient import NativeSshClient
from ccai.interop.protocols.ssh.exceptions import SshAuthenticationError
from ccai.interop.protocols.ssh.sshagent import SshAgent
from ccai.interop.protocols.ssh.sshbackend import (
    DEFAULT_SSH_BACKEND,
    SSH_BACKEND_ENVIRONMENT_VARIABLE,
    SSH_BACKEND_NATIVE,
    SSH_BACKENDS,
    get_ssh_backend,
    resolve_ssh_backend_name,
    ssh_backend_for
)
from ccai.interop.protocols.ssh.sshsession import SshSession

from ccai.testshared.sshbackendcases import SSH_TEST_BACKENDS


SECRET_PASSWORD = "s3cr3t-backend-pw"

# The backend interop 2.0 removed, and the words its ConfigurationError must contain.
REMOVED_BACKEND = "paramiko"
REMOVAL_TEXT = "removed in codecraftai-interop 2.0"


def make_credential(ssh_backend=None):
    cred = SshCredential(identifier="backend-test", categories=["ssh"], username="u", password=SECRET_PASSWORD)
    if ssh_backend is not None:
        # Any credential may carry 'ssh_backend'; codecraftai-credentials' classes do not declare it (yet).
        cred.ssh_backend = ssh_backend
    return cred


class EnvironmentPatch:
    """
        Sets (or, with None, removes) CCAI_SSH_BACKEND for a block.
    """

    def __init__(self, value):
        self._value = value
        self._saved = None
        return

    def __enter__(self):
        self._saved = os.environ.get(SSH_BACKEND_ENVIRONMENT_VARIABLE, None)
        if self._value is None:
            os.environ.pop(SSH_BACKEND_ENVIRONMENT_VARIABLE, None)
        else:
            os.environ[SSH_BACKEND_ENVIRONMENT_VARIABLE] = self._value
        return self

    def __exit__(self, ex_type, ex_val, ex_tb):
        if self._saved is None:
            os.environ.pop(SSH_BACKEND_ENVIRONMENT_VARIABLE, None)
        else:
            os.environ[SSH_BACKEND_ENVIRONMENT_VARIABLE] = self._saved
        return False


def test_resolution_order_is_argument_then_credential_then_environment_then_default():
    env_native = {SSH_BACKEND_ENVIRONMENT_VARIABLE: "native"}
    env_removed = {SSH_BACKEND_ENVIRONMENT_VARIABLE: REMOVED_BACKEND}

    # A source that decides first means the later ones are never read (their 'paramiko' would be an error).
    testbase.assert_equal(resolve_ssh_backend_name("native", make_credential(REMOVED_BACKEND), env_removed)[0], "native")
    testbase.assert_equal(resolve_ssh_backend_name(None, make_credential("native"), env_removed)[0], "native")
    testbase.assert_equal(resolve_ssh_backend_name(None, make_credential(), env_native)[0], "native")
    # The default is native (since interop 1.10.0; the only backend since 2.0).
    testbase.assert_equal(resolve_ssh_backend_name(None, make_credential(), {})[0], "native")
    testbase.assert_equal(resolve_ssh_backend_name(None, None, {})[0], "native")
    # 'None' on the credential and an empty variable count as not set.
    testbase.assert_equal(resolve_ssh_backend_name(None, make_credential(None), {SSH_BACKEND_ENVIRONMENT_VARIABLE: " "})[0],
                          "native")
    # Case and surrounding spaces do not matter.
    testbase.assert_equal(resolve_ssh_backend_name(" Native ", None, {})[0], "native")
    testbase.assert_equal(resolve_ssh_backend_name(None, None, {SSH_BACKEND_ENVIRONMENT_VARIABLE: "NATIVE"})[0], "native")
    return


def test_the_removed_paramiko_backend_is_a_configuration_error_from_every_source():
    """
        W12 P4 (interop 2.0): "paramiko" from the argument, the credential or CCAI_SSH_BACKEND, in any case, raises
        ConfigurationError saying the backend was removed in 2.0 and that 'native' is the only backend.
    """
    attempts = [
        ("argument", lambda: resolve_ssh_backend_name(REMOVED_BACKEND, None, {})),
        ("argument case", lambda: resolve_ssh_backend_name(" PARAMIKO ", None, {})),
        ("credential", lambda: resolve_ssh_backend_name(None, make_credential(REMOVED_BACKEND), {})),
        ("environment", lambda: resolve_ssh_backend_name(None, None, {SSH_BACKEND_ENVIRONMENT_VARIABLE: "Paramiko"})),
        ("get_ssh_backend", lambda: get_ssh_backend(REMOVED_BACKEND)),
        ("SshAgent backend=", lambda: SshAgent("127.0.0.1", make_credential(), backend=REMOVED_BACKEND)),
        ("SshAgent credential", lambda: SshAgent("127.0.0.1", make_credential(REMOVED_BACKEND))),
        ("SshSession backend=", lambda: SshSession("127.0.0.1", make_credential(), backend=REMOVED_BACKEND)),
    ]
    for label, attempt in attempts:
        raised = None
        with EnvironmentPatch(None):
            try:
                attempt()
            except ConfigurationError as xcpt:
                raised = xcpt
        testbase.assert_true(raised is not None, "{}: 'paramiko' was accepted".format(label))
        testbase.assert_true(REMOVAL_TEXT in str(raised), "{}: the error does not explain the removal: {}".format(
            label, raised))
        testbase.assert_true("'native'" in str(raised), "{}: the error does not name 'native': {}".format(label, raised))

    with EnvironmentPatch(REMOVED_BACKEND):
        raised = None
        try:
            SshAgent("127.0.0.1", make_credential())
        except ConfigurationError as xcpt:
            raised = xcpt
        testbase.assert_true(raised is not None and REMOVAL_TEXT in str(raised), "CCAI_SSH_BACKEND=paramiko: %r" % raised)
        # An explicit argument decides before the environment is read.
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential(), backend="native").backend, SSH_BACKEND_NATIVE)
    return


def test_resolution_reports_where_the_backend_came_from():
    testbase.assert_equal(resolve_ssh_backend_name("native", None, {})[1], sshbackend.SOURCE_ARGUMENT)
    testbase.assert_equal(resolve_ssh_backend_name(None, make_credential("native"), {})[1], sshbackend.SOURCE_CREDENTIAL)
    testbase.assert_equal(resolve_ssh_backend_name(None, None, {SSH_BACKEND_ENVIRONMENT_VARIABLE: "native"})[1],
                          sshbackend.SOURCE_ENVIRONMENT)
    testbase.assert_equal(resolve_ssh_backend_name(None, None, {})[1], sshbackend.SOURCE_DEFAULT)
    return


def test_unknown_backend_is_a_configuration_error_naming_the_allowed_values():
    attempts = [
        lambda: resolve_ssh_backend_name("openssh", None, {}),
        lambda: resolve_ssh_backend_name(None, make_credential("ssh2"), {}),
        lambda: resolve_ssh_backend_name(None, None, {SSH_BACKEND_ENVIRONMENT_VARIABLE: "libssh"}),
        lambda: resolve_ssh_backend_name(None, make_credential(42), {}),
        lambda: get_ssh_backend("pure-python"),
    ]
    for attempt in attempts:
        raised = None
        try:
            attempt()
        except ConfigurationError as xcpt:
            raised = xcpt
        testbase.assert_true(raised is not None, "an unknown backend was accepted")
        for name in SSH_BACKENDS:
            testbase.assert_true("'{}'".format(name) in str(raised), "the error does not name {}: {}".format(name, raised))
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_agent_uses_the_backend_from_each_source(ssh_backend):
    # 'other' is a value that would be an error if it were read: the source that decides first wins.
    other = REMOVED_BACKEND
    with EnvironmentPatch(None):
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential(), backend=ssh_backend).backend, ssh_backend)
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential(ssh_backend)).backend, ssh_backend)
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential(other), backend=ssh_backend).backend, ssh_backend)
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential()).backend, DEFAULT_SSH_BACKEND)
    with EnvironmentPatch(ssh_backend):
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential()).backend, ssh_backend)
        testbase.assert_equal(SshSession("127.0.0.1", make_credential()).backend, ssh_backend)
    with EnvironmentPatch(other):
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential(ssh_backend)).backend, ssh_backend)
    with EnvironmentPatch("bogus"):
        raised = False
        try:
            SshAgent("127.0.0.1", make_credential())
        except ConfigurationError:
            raised = True
        testbase.assert_true(raised, "CCAI_SSH_BACKEND=bogus was accepted")
        # An explicit argument decides before the environment is read.
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential(), backend=ssh_backend).backend, ssh_backend)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_sessions_use_the_backend_of_their_agent_or_basis_session(ssh_backend):
    # 'other' would be an error if it were read: sessions take their agent's or basis session's backend instead.
    other = REMOVED_BACKEND
    with EnvironmentPatch(other):
        agent = SshAgent("127.0.0.1", make_credential(), users={"admin": make_credential(other)}, backend=ssh_backend)
        session = agent.open_session()
        testbase.assert_equal(session.backend, ssh_backend)
        testbase.assert_equal(agent.open_session(user="admin").backend, ssh_backend)
        basis = SshSession("127.0.0.1", make_credential(), backend=ssh_backend)
        testbase.assert_equal(agent.open_session(basis_session=basis).backend, ssh_backend)
        testbase.assert_equal(basis.open_session().backend, ssh_backend)
        testbase.assert_equal(basis.open_session(basis_session=basis).backend, ssh_backend)
    return


class CaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_the_chosen_backend_is_logged_at_debug_without_secrets(ssh_backend):
    root_logger = logging.getLogger()
    handler = CaptureHandler()
    previous_level = root_logger.level
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.DEBUG)
    try:
        SshAgent("127.0.0.1", make_credential(ssh_backend))
    finally:
        root_logger.removeHandler(handler)
        root_logger.setLevel(previous_level)
    lines = [msg for msg in handler.messages if "SSH backend" in msg]
    testbase.assert_equal(len(lines), 1, "backend log lines: %r" % lines)
    testbase.assert_true("'{}'".format(ssh_backend) in lines[0] and "ssh_backend" in lines[0], lines[0])
    leaked = [msg for msg in handler.messages if SECRET_PASSWORD in msg]
    testbase.assert_equal(leaked, [], "log lines show the password")
    return


def test_backend_error_tables():
    native_backend = get_ssh_backend(SSH_BACKEND_NATIVE)

    testbase.assert_equal(SSH_BACKENDS, (SSH_BACKEND_NATIVE,))
    testbase.assert_equal(native_backend.error_types, ())
    testbase.assert_equal(native_backend.retryable_connection_errors, (ConnectionRefusedError, SshAuthenticationError))
    # UNDER_CONSTRUCTION_SSH_ASPECTS retries the native backend's classes (paramiko's are gone with interop 2.0).
    testbase.assert_equal(sshaspects.UNDER_CONSTRUCTION_SSH_ALLOWED_EXCEPTIONS,
                          list(native_backend.retryable_connection_errors))
    testbase.assert_equal(list(sshaspects.UNDER_CONSTRUCTION_SSH_ASPECTS.allowed_connection_exceptions),
                          sshaspects.UNDER_CONSTRUCTION_SSH_ALLOWED_EXCEPTIONS)
    return


def test_objects_are_used_with_the_backend_that_made_them():
    testbase.assert_equal(ssh_backend_for(NativeSshClient()).name, SSH_BACKEND_NATIVE)
    # Objects interop did not make (an unwrapped protocol-ssh object, a test double) use the default backend.
    testbase.assert_equal(ssh_backend_for(object()).name, DEFAULT_SSH_BACKEND)
    testbase.assert_true(get_ssh_backend(SSH_BACKEND_NATIVE).owns(NativeSshClient()))
    testbase.assert_true(not get_ssh_backend(SSH_BACKEND_NATIVE).owns(object()))
    return


def test_no_module_of_interop_imports_paramiko():
    """
        W12 P4: interop 2.0 removed paramiko (backends/paramikobackend.py is gone); no module may import it.
    """
    import ccai.interop.protocols.ssh as ssh_package
    package_dir = os.path.dirname(ssh_package.__file__)
    offenders = []
    for root, _, files in os.walk(os.path.dirname(os.path.dirname(package_dir))):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path, "r", encoding="utf-8") as source_file:
                for lineno, line in enumerate(source_file, start=1):
                    stripped = line.strip()
                    if stripped.startswith("import paramiko") or stripped.startswith("from paramiko"):
                        offenders.append("{}:{}".format(os.path.relpath(path, package_dir), lineno))
    testbase.assert_equal(offenders, [], "paramiko is imported: %s" % offenders)
    testbase.assert_true(not os.path.exists(os.path.join(package_dir, "backends", "paramikobackend.py")))
    return


NO_PARAMIKO_PROGRAM = textwrap.dedent('''
    import sys
    sys.modules["paramiko"] = None      # "import paramiko" now raises ImportError, as if it were not installed

    from ccai.errors.exceptions import ConfigurationError
    from ccai.credentials.sshcredential import SshCredential
    from ccai.interop.aspects import AspectsCmd
    import ccai.interop.protocols.ssh
    from ccai.interop.protocols.ssh import sshaspects
    from ccai.interop.protocols.ssh.sshagent import SshAgent
    from ccai.interop.protocols.ssh.sshbackend import get_ssh_backend
    from ccai.testshared.fakes.embedded_sshd import EmbeddedSshServer

    try:
        get_ssh_backend("paramiko")
        print("paramiko-backend: loaded")
    except ConfigurationError as xcpt:
        print("paramiko-backend: ConfigurationError", "removed in codecraftai-interop 2.0" in str(xcpt))
    print("retryable:", [t.__name__ for t in sshaspects.UNDER_CONSTRUCTION_SSH_ALLOWED_EXCEPTIONS])

    cred = SshCredential(identifier="t", categories=["ssh"], username="tester", password="pw")
    aspects = AspectsCmd(connection_timeout=20, inactivity_timeout=20, inactivity_interval=0.01)
    with EmbeddedSshServer(process=False) as srv:
        agent = SshAgent("127.0.0.1", cred, port=srv.port, verify_host_keys=False, aspects=aspects, backend="native")
        print("run_cmd:", agent.run_cmd("echo no-paramiko", aspects=aspects))
    try:
        SshAgent("127.0.0.1", cred, backend="paramiko")
        print("paramiko-agent: created")
    except ConfigurationError:
        print("paramiko-agent: ConfigurationError")
    print("paramiko-imported:", sys.modules.get("paramiko") is not None)
''')


def test_the_native_backend_works_without_paramiko_installed():
    """
        W12 P4: with paramiko unavailable interop imports, the native backend connects and runs a command; selecting
        "paramiko" is a ConfigurationError (not an ImportError) that explains the removal, and the retry table holds
        the native classes only.
    """
    import ccai.testshared
    # .../testroots/ccai/testshared -> .../testroots, the directory 'ccai.testshared' is imported from.
    testroots = os.path.dirname(os.path.dirname(os.path.abspath(list(ccai.testshared.__path__)[0])))
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([testroots] + [p for p in sys.path if p])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop(SSH_BACKEND_ENVIRONMENT_VARIABLE, None)
    completed = subprocess.run([sys.executable, "-B", "-c", NO_PARAMIKO_PROGRAM], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=120, check=False)
    output = completed.stdout.decode("utf-8", errors="replace")
    errors = completed.stderr.decode("utf-8", errors="replace")
    testbase.assert_equal(completed.returncode, 0, "the program failed:\n%s\n%s" % (output, errors[-3000:]))
    testbase.assert_true("paramiko-backend: ConfigurationError True" in output, output)
    testbase.assert_true("retryable: ['ConnectionRefusedError', 'SshAuthenticationError']" in output, output)
    testbase.assert_true("run_cmd: (0, 'no-paramiko\\n', '')" in output, output)
    testbase.assert_true("paramiko-agent: ConfigurationError" in output, output)
    testbase.assert_true("paramiko-imported: False" in output, output)
    return


def test_default_backend_is_native():
    """
        W12 P4: the native backend (codecraftai-protocol-ssh) is the default since interop 1.10.0 and the only
        backend since 2.0.
    """
    testbase.assert_equal(DEFAULT_SSH_BACKEND, SSH_BACKEND_NATIVE)
    with EnvironmentPatch(None):
        testbase.assert_equal(SshAgent("127.0.0.1", make_credential()).backend, SSH_BACKEND_NATIVE)
        testbase.assert_equal(SshSession("127.0.0.1", make_credential()).backend, SSH_BACKEND_NATIVE)
    return

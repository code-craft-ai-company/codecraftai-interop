"""
    .. module:: sshbackendcases
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Helpers that run the interop SSH tests on each SSH backend (W12 P2; native only since interop 2.0).

    :data:`SSH_TEST_BACKENDS` is the table of backends every backend-dependent SSH test runs on; use it with
    ``testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)``.  Tests that must be skipped as a whole on some hosts
    (``SkipError`` inside a parametrized case would count as a failure) check the skip condition first and then call
    :func:`run_on_each_backend`, which runs the case on every backend and reports every failing backend together.
"""

from typing import Callable, Iterator, List, Optional, Sequence

import contextlib
import os
import shutil
import tempfile
import threading
import time

from ccai.errors.exceptions import ConfigurationError, SemanticError
from ccai.interop.protocols.ssh.sshbackend import SSH_BACKEND_NATIVE

# Every backend-dependent SSH test runs on each of these (interop 2.0 removed "paramiko").
SSH_TEST_BACKENDS = (SSH_BACKEND_NATIVE,)

# How long the threads a test started get to end after it closed its servers and clients.
THREAD_EXIT_GRACE = 5.0


class BackendCaseError(AssertionError):
    """
        One or more backends failed a case run by :func:`run_on_each_backend`.
    """


def run_on_each_backend(case: Callable[[str], None], backends: Sequence[str] = SSH_TEST_BACKENDS):
    """
        Runs ``case(backend)`` for every backend, even after one failed, and raises one error that names every
        failing backend.

        :param case: The test body; it takes the backend name.
        :param backends: The backends to run on.

        :raises BackendCaseError: When the case failed on any backend.
    """
    failures = []
    for backend in backends:
        try:
            case(backend)
        except (Exception, ConfigurationError, SemanticError) as xcpt:  # noqa: BLE001 - every failure is reported
            # ConfigurationError and SemanticError are BaseExceptions that would end the whole test run; inside a
            # test case they are failures of that case, reported like any other (product code never catches them).
            failures.append("ssh_backend={!r}: {}: {}".format(backend, type(xcpt).__name__, xcpt))

    if len(failures) > 0:
        err_msg = "{} of {} SSH backends failed {}:\n{}".format(
            len(failures), len(backends), getattr(case, "__name__", "the case"),
            "\n".join("    " + line for line in failures))
        raise BackendCaseError(err_msg)
    return


def make_private_dir(prefix: str) -> str:
    """
        Creates a private (0700) temporary directory under the configured temporary directory.

        :param prefix: The directory name prefix.

        :returns: The path.
    """
    rtnval = tempfile.mkdtemp(prefix=prefix)
    if os.name != "nt":
        os.chmod(rtnval, 0o700)
    return rtnval


@contextlib.contextmanager
def private_home(extra_environment: Optional[dict] = None) -> Iterator[str]:
    """
        Points HOME (and USERPROFILE) at a new private directory for the duration of the block, so neither SSH
        library reads the user's ~/.ssh (known_hosts, default keys), and sets the given variables (``None`` removes
        one).  Everything is restored afterwards.

        :param extra_environment: Further variables to set, for example SSH_AUTH_SOCK.

        :returns: The private home directory.
    """
    home = make_private_dir("ccai-home-")
    changes = {"HOME": home, "USERPROFILE": home}
    if extra_environment is not None:
        changes.update(extra_environment)

    saved = {}
    for name, value in changes.items():
        saved[name] = os.environ.get(name, None)
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

    try:
        yield home
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        shutil.rmtree(home, ignore_errors=True)
    return


def is_scope_monitor_timer(thread: threading.Thread) -> bool:
    """
        True for the timer of ccai.xmodules' process-wide ScopeMonitor, which SshBase.run_cmd starts and which ends at
        its next tick after the last scope exits.  It belongs to the process, so it is not a leak of the test.
    """
    function = getattr(thread, "function", None)
    owner = getattr(function, "__self__", None)
    rtnval = isinstance(thread, threading.Timer) and type(owner).__name__ == "ScopeMonitor"
    return rtnval


def leftover_threads(before: Sequence[threading.Thread], grace: float = THREAD_EXIT_GRACE) -> List[str]:
    """
        Waits up to ``grace`` seconds for the threads started since ``before`` to end.

        :param before: ``threading.enumerate()`` taken when the test started.
        :param grace: The seconds the threads get to end.

        :returns: The names of the threads still running (the ScopeMonitor timer excepted).
    """
    known = set(before)

    def remaining() -> list:
        rtnval = [thread for thread in threading.enumerate()
                  if thread not in known and thread.is_alive() and not is_scope_monitor_timer(thread)]
        return rtnval

    deadline = time.monotonic() + grace
    current = remaining()
    while len(current) > 0 and time.monotonic() < deadline:
        time.sleep(0.05)
        current = remaining()

    names = sorted(thread.name for thread in current)
    return names

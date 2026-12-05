import os
import tempfile
import warnings

import ccai.testbase as testbase

from ccai.errors.exceptions import SkipError

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)  # telnetlib on Python 3.12
    from ccai.interop.protocols.serial import tcpserialagent
    from ccai.interop.protocols.serial.tcpserialagent import TcpSerialAgent, TcpSerialSession
from ccai.interop.aspects import AspectsCmd

from ccai.testshared.fakes.loopback_console import LOOPBACK_CONSOLE_SUPPORTED, LoopbackConsole

class DummyTelnet:
    def __init__(self, prompt: bytes):
        self.prompt = prompt
        self.timeouts = []
        self.writes = []

    def write(self, data: bytes):
        self.writes.append(data)

    def read_until(self, prompt: bytes, timeout: float | None = None):
        self.timeouts.append(timeout)
        if len(self.timeouts) == 1:
            return b""
        if len(self.timeouts) == 2:
            return b"cmd\nout\n" + self.prompt
        if len(self.timeouts) == 3:
            return b"echo $?\n0\n" + self.prompt
        if len(self.timeouts) == 4:
            return b"cat $TNSTDERR\n" + self.prompt
        return self.prompt

    def close(self):
        return


def test_open_session_uses_aspects() -> None:
    agent = TcpSerialAgent("dummy", port=1)
    aspects = AspectsCmd(connection_timeout=1)
    session = agent.open_session(aspects=aspects)
    testbase.assert_equal(session._aspects.connection_timeout, 1)
    return


def test_run_cmd_uses_timeout() -> None:
    agent = TcpSerialAgent("dummy", port=1)
    dummy = DummyTelnet(agent.SERIAL_PROMPT)
    agent._create_connection = lambda: dummy
    agent._restore_prompt = lambda _c: None

    aspects = AspectsCmd(inactivity_timeout=7)
    status, stdout, stderr = agent.run_cmd("cmd", aspects=aspects)

    testbase.assert_equal(dummy.timeouts, [7, 600, 7, 7])
    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout, "out")
    testbase.assert_equal(stderr, "")
    return


# ----------------------------------------------------------------------------------------------
# Loopback console tests: bash on a pty behind a 127.0.0.1 TCP port (ccai.testshared.fakes.loopback_console).
# ----------------------------------------------------------------------------------------------
DEBIAN_ROOT_PS1 = "\\u@\\h:\\w\\$ #"  # the literal Debian prompt text; trailing '#' for NORMAL_PROMPT sync
CONSOLE_ASPECTS = AspectsCmd(inactivity_timeout=3, completion_timeout=30)


def _require_loopback_console():
    if not LOOPBACK_CONSOLE_SUPPORTED:
        raise SkipError("The loopback console needs a POSIX host (pty).")
    if tcpserialagent.telnetlib is None:
        raise SkipError("TCP serial connections need the stdlib 'telnetlib' module (Python < 3.13).")
    return


def test_command_that_outruns_completion_timeout_raises_timeout() -> None:
    """
        MYT-552: a command still running at completion_timeout raises TimeoutError instead of being
        reported with the wrong output and status; the console is interrupted and stays usable.
    """
    _require_loopback_console()
    with tempfile.TemporaryDirectory() as workdir:
        with LoopbackConsole(ps1=DEBIAN_ROOT_PS1, workdir=workdir) as console:
            session = TcpSerialSession("127.0.0.1", console.port, aspects=CONSOLE_ASPECTS)
            with session:
                raised = False
                try:
                    session.run_cmd("for i in 1 2 3 4 5 6; do echo $i; sleep 0.5; done",
                                    aspects=AspectsCmd(inactivity_timeout=3, completion_timeout=1))
                except TimeoutError:
                    raised = True
                after = session.run_cmd("echo still-usable")
            leftover = os.listdir(workdir)
    testbase.assert_true(raised, "no timeout raised for a command that outran completion_timeout")
    testbase.assert_equal(after, (0, "still-usable", ""))
    testbase.assert_equal([name for name in leftover if name.startswith("tmp")], [], "stderr capture files left behind")
    return


def test_stderr_is_not_captured_through_a_fixed_shared_path() -> None:
    """
        MYT-681: stderr is captured through a private temporary file that is removed afterwards.
    """
    _require_loopback_console()
    with tempfile.TemporaryDirectory() as workdir:
        with LoopbackConsole(ps1=DEBIAN_ROOT_PS1, workdir=workdir) as console:
            agent = TcpSerialAgent("127.0.0.1", console.port, aspects=CONSOLE_ASPECTS)
            result = agent.run_cmd("sh -c 'echo out; echo err >&2'")
            typed = bytes(console.received)
            leftover = os.listdir(workdir)
    testbase.assert_true(b"/tmp/tnstderr" not in typed, "the agent typed the fixed path /tmp/tnstderr")
    testbase.assert_equal(result, (0, "out", "err"))
    testbase.assert_equal([name for name in leftover if name.startswith("tmp")], [], "stderr capture file left behind")
    return


def test_restored_prompt_keeps_backslash_dollar() -> None:
    """
        MYT-858: the console prompt is restored exactly, including '\\$'.
    """
    _require_loopback_console()
    with tempfile.TemporaryDirectory() as workdir:
        with LoopbackConsole(ps1=DEBIAN_ROOT_PS1, workdir=workdir) as console:
            session = TcpSerialSession("127.0.0.1", console.port, aspects=CONSOLE_ASPECTS)
            tnconn = session._create_connection()
            session._restore_prompt(tnconn)
            tnconn.write(b'echo "[$PS1]"\n')
            echoed = tnconn.read_until(b"]\r\n", 3)
            echoed += tnconn.read_until(b"]\r\n", 3)
            tnconn.close()
    testbase.assert_true(("[" + DEBIAN_ROOT_PS1 + "]").encode() in echoed, "PS1 after restore: %r" % echoed)
    return


class SilentTelnet:
    """
        A console that answers the setup but never returns from the command.
    """

    def __init__(self, prompt: bytes):
        self.prompt = prompt
        self.writes = []

    def write(self, data: bytes):
        self.writes.append(data)

    def read_until(self, prompt: bytes, timeout: float | None = None):
        last = self.writes[-1] if self.writes else b""
        if last.startswith(b"sleep"):
            return b"sleep 100 2> $TNSTDERR\r\n"
        return b"\r\n" + self.prompt

    def close(self):
        return


def test_command_timeout_interrupts_the_command() -> None:
    """
        MYT-552: on a command timeout Ctrl-C is sent before the timeout is raised.
    """
    agent = TcpSerialAgent("dummy", port=1)
    dummy = SilentTelnet(agent.SERIAL_PROMPT)
    agent._create_connection = lambda: dummy
    agent._restore_prompt = lambda _c: None
    raised = False
    try:
        agent.run_cmd("sleep 100", aspects=AspectsCmd(inactivity_timeout=1, completion_timeout=1))
    except tcpserialagent.TcpSerialTimeoutError:
        raised = True
    testbase.assert_true(raised, "no TcpSerialTimeoutError")
    testbase.assert_true(b"\x03" in dummy.writes, "Ctrl-C was not sent: %r" % dummy.writes)
    return

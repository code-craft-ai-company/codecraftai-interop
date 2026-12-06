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
        self.prompt_reads = 0

    def write(self, data: bytes):
        self.writes.append(data)

    def read_until(self, prompt: bytes, timeout: float | None = None):
        self.timeouts.append(timeout)
        if prompt.startswith(b"CCAI_SYNC_"):
            # The resync marker that ends the stderr setup (MYT-552): the shell printed it.
            return b"export TNSTDERR=$(mktemp); echo ...\n" + prompt
        self.prompt_reads += 1
        if self.prompt_reads == 1:
            return b"\n" + self.prompt
        if self.prompt_reads == 2:
            return b"cmd\nout\n" + self.prompt
        if self.prompt_reads == 3:
            return b"echo $?\n0\n" + self.prompt
        if self.prompt_reads == 4:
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

    testbase.assert_equal(dummy.timeouts, [7, 7, 600, 7, 7])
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
        if prompt.startswith(b"CCAI_SYNC_"):
            # The resync marker that ends the stderr setup (MYT-552): the shell printed it.
            return b"\r\n" + prompt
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


class StreamTelnet:
    """
        A console modelled as a byte stream: every written line is echoed, its output and a fresh prompt
        follow, and ``read_until`` consumes the stream up to the first match, as telnetlib does.  It can
        start with stale output, such as an extra prompt left from earlier.
    """

    def __init__(self, prompt: bytes, stale: bytes = b""):
        self.prompt = prompt
        self.buffer = bytearray(stale)
        self.writes = []

    def write(self, data: bytes):
        self.writes.append(data)
        line = data.rstrip(b"\n")
        output = b""
        if line.startswith(b"export TNSTDERR="):
            marker = line.split(b"echo ", 1)[1].replace(b'""', b"") if b"echo " in line else b""
            output = marker + b"\r\n" if marker else b""
        elif line == b"sh -c 'echo out; echo err >&2' 2> $TNSTDERR":
            output = b"out\r\n"
        elif line == b"echo $?":
            output = b"0\r\n"
        elif line.startswith(b"cat $TNSTDERR"):
            output = b"err\r\n"
        self.buffer += line + b"\r\n" + output + self.prompt

    def read_until(self, match: bytes, timeout: float | None = None):
        idx = self.buffer.find(match)
        if idx < 0:
            rtnval = bytes(self.buffer)
            self.buffer.clear()
        else:
            end = idx + len(match)
            rtnval = bytes(self.buffer[:end])
            del self.buffer[:end]
        return rtnval

    def close(self):
        return


def test_run_cmd_resynchronises_after_a_stale_prompt() -> None:
    """
        MYT-552: an extra prompt left on the console (seen on a macOS pty) must not shift the reads, which
        made the exit status read return the command's output ("Unable to parse exit status ... b'out'").
    """
    agent = TcpSerialAgent("dummy", port=1)
    console = StreamTelnet(agent.SERIAL_PROMPT, stale=agent.SERIAL_PROMPT)
    agent._create_connection = lambda: console
    agent._restore_prompt = lambda _c: None

    result = agent.run_cmd("sh -c 'echo out; echo err >&2'", aspects=AspectsCmd(inactivity_timeout=1))

    testbase.assert_equal(result, (0, "out", "err"))
    setup_line = console.writes[0]
    testbase.assert_true(setup_line.startswith(b"export TNSTDERR=$(mktemp); echo CCAI_SYNC_\"\""), "setup: %r" % setup_line)
    return


def test_resync_marker_is_new_for_every_command() -> None:
    """
        MYT-552: a marker printed for an earlier command cannot end the sync of a later one.
    """
    agent = TcpSerialAgent("dummy", port=1)
    consoles = []

    def create():
        console = StreamTelnet(agent.SERIAL_PROMPT)
        consoles.append(console)
        return console

    agent._create_connection = create
    agent._restore_prompt = lambda _c: None
    agent.run_cmd("sh -c 'echo out; echo err >&2'", aspects=AspectsCmd(inactivity_timeout=1))
    agent.run_cmd("sh -c 'echo out; echo err >&2'", aspects=AspectsCmd(inactivity_timeout=1))
    testbase.assert_true(consoles[0].writes[0] != consoles[1].writes[0], "the same marker was used twice")
    return

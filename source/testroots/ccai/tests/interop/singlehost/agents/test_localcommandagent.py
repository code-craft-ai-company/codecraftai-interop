"""
    Regression tests for :class:`LocalCommandAgent`.  Only harmless local commands are run (the
    current Python interpreter sleeping or printing).
"""

import logging
import os
import sys
import time
import uuid

import psutil

import ccai.testbase as testbase

from ccai.interop.agents import localcommandagent as localcommandagent_module
from ccai.interop.agents.localcommandagent import LocalCommandAgent, LocalCommandTimeoutError
from ccai.interop.aspects import AspectsCmd, LoggingPattern


def _python_command(code: str, *args: str) -> str:
    """
        Builds a shell command line (sh or cmd.exe) that runs ``code`` with the current interpreter.
    """
    parts = ['"%s"' % sys.executable, "-c", '"%s"' % code]
    parts.extend(args)
    rtnval = " ".join(parts)
    return rtnval


def _processes_with_marker(marker: str):
    found = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        cmdline = proc.info.get("cmdline") or []
        if marker in cmdline:
            found.append(proc)
    return found


def _kill_processes_with_marker(marker: str):
    for proc in _processes_with_marker(marker):
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    return


class CaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def test_timed_out_command_is_killed():
    """
        MYT-340: a command that times out raises a TimeoutError and is not left running, including
        the processes the shell started.
    """
    marker = "ccai-myt340-%s" % uuid.uuid4().hex
    # Two commands, so the shell forks the sleeper instead of exec'ing it.
    command = _python_command("import time; time.sleep(37.25)", marker) + " && " + _python_command("pass")
    raised = None
    try:
        start = time.time()
        try:
            LocalCommandAgent().run_cmd(command, aspects=AspectsCmd(inactivity_timeout=1, completion_timeout=2))
        except TimeoutError as err:
            raised = err
        elapsed = time.time() - start
        time.sleep(0.5)
        leftover = [proc.pid for proc in _processes_with_marker(marker)]
    finally:
        _kill_processes_with_marker(marker)

    testbase.assert_true(isinstance(raised, LocalCommandTimeoutError), "no LocalCommandTimeoutError: %r" % raised)
    testbase.assert_true(elapsed < 5.0, "the 1s timeout took %.1fs" % elapsed)
    testbase.assert_equal(leftover, [], "the timed-out command is still running: pids=%s" % leftover)
    return


def test_completion_timeout_limits_a_single_call():
    """
        MYT-340/MYT-341: completion_timeout is the total limit of a SINGLE_CALL run.
    """
    marker = "ccai-myt341-%s" % uuid.uuid4().hex
    command = _python_command("import time; time.sleep(3.125)", marker)
    raised = False
    try:
        start = time.time()
        try:
            LocalCommandAgent().run_cmd(command, aspects=AspectsCmd(completion_timeout=1))
        except TimeoutError:
            raised = True
        elapsed = time.time() - start
    finally:
        _kill_processes_with_marker(marker)
    testbase.assert_true(raised and elapsed < 2.5, "completion_timeout=1 on a 3s command: raised=%s after %.1fs" % (raised, elapsed))
    return


def test_monitored_scope_built_by_the_agent_can_be_evaluated():
    """
        MYT-343: the MonitoredScope the agent builds with a numeric monitor_delay can be evaluated
        (requires codecraftai-xmodules >= 1.4.0).
    """
    built = []
    original = localcommandagent_module.MonitoredScope

    class RecordingScope(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    localcommandagent_module.MonitoredScope = RecordingScope
    try:
        LocalCommandAgent().run_cmd("exit 0", aspects=AspectsCmd(completion_timeout=0.1, monitor_delay=0.1))
    finally:
        localcommandagent_module.MonitoredScope = original
    time.sleep(0.3)
    expired = built[0].expired
    testbase.assert_true(expired in (True, False))
    return


def test_non_utf8_output_does_not_raise():
    """
        MYT-345: output that is not valid UTF-8 is decoded with 'surrogateescape' by default and with
        the handler selected by aspects.decode_errors.
    """
    command = _python_command("import sys; sys.stdout.buffer.write(bytes([111, 107, 255]))")
    status, stdout, _ = LocalCommandAgent().run_cmd(command)
    _, replaced, _ = LocalCommandAgent().run_cmd(command, aspects=AspectsCmd(decode_errors="replace"))
    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout.encode("utf-8", "surrogateescape"), b"ok\xff")
    testbase.assert_equal(replaced, "ok�")
    return


def test_failure_is_logged_at_error_level_for_int_and_sequence_expected_status():
    """
        MYT-728: a failed command is logged at ERROR whether exp_status is an int or a sequence.
    """
    handler = CaptureHandler()
    localcommandagent_module.logger.addHandler(handler)
    try:
        agent = LocalCommandAgent()
        agent._log_command_result("false", 1, "", "", 0, LoggingPattern.FAILURE_ONLY)
        agent._log_command_result("false", 1, "", "", [0], LoggingPattern.FAILURE_ONLY)
        agent._log_command_result("true", 0, "", "", 0, LoggingPattern.FAILURE_ONLY)
    finally:
        localcommandagent_module.logger.removeHandler(handler)
    levels = [rec.levelname for rec in handler.records]
    testbase.assert_equal(levels, ["ERROR", "ERROR"])
    return

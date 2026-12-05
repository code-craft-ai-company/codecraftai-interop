"""
    Regression tests for :class:`CommandBuilder`.
"""

import logging
import os

import ccai.testbase as testbase

from ccai.errors.exceptions import SkipError

from ccai.interop.agents.localcommandagent import LocalCommandAgent
from ccai.interop.aspects import AspectsCmd
from ccai.interop.models.command.commandbuilder import CommandBuilder, _replace_cmd_aspects


def test_rebuilt_aspects_keep_all_fields():
    """
        MYT-724: with_timeout()/with_retry()/with_logging() keep every field of the configured aspects.
    """
    custom_logger = logging.getLogger("ccai.tests.myt724")
    base = AspectsCmd(must_connect=True, max_attempts=5, logger_name="myt724", logger=custom_logger,
                      decode_errors="replace")
    rebuilt = CommandBuilder(["true"]).with_aspects(base).with_timeout(10)._aspects
    found = (rebuilt.must_connect, rebuilt.max_attempts, rebuilt.logger_name, rebuilt.logger is custom_logger,
             rebuilt.decode_errors, rebuilt.completion_timeout)
    testbase.assert_equal(found, (True, 5, "myt724", True, "replace", 10))
    testbase.assert_equal(_replace_cmd_aspects(base).max_attempts, 5)
    return


def test_with_timeout_actually_times_out():
    """
        MYT-341: with_timeout() limits a SINGLE_CALL run and the result reports timed_out.
    """
    if os.name != "posix":
        raise SkipError("CommandBuilder quotes its arguments for a POSIX shell.")
    result = CommandBuilder(["sleep", "3.125"]).with_timeout(1).execute(LocalCommandAgent())
    testbase.assert_true(result.timed_out and result.duration_ms < 2500,
                         "with_timeout(1) on a 3 s command -> timed_out=%s after %.0f ms" % (result.timed_out, result.duration_ms))
    testbase.assert_equal(result.exit_code, 124)
    return


class ParseFailureAgent:
    def run_cmd(self, command, aspects=None):
        raise RuntimeError("Unable to parse 'TimeoutStartUSec' from output")


class TimeoutAgent:
    def run_cmd(self, command, aspects=None):
        raise TimeoutError("the command did not complete")


def test_non_timeout_error_is_not_reported_as_timeout():
    """
        MYT-725: only a timeout error becomes a timed out result; other errors propagate even when
        their message mentions a timeout.
    """
    raised = False
    try:
        CommandBuilder(["systemctl", "show", "x"]).execute(ParseFailureAgent())
    except RuntimeError:
        raised = True
    testbase.assert_true(raised, "a RuntimeError mentioning 'Timeout' was converted into a timed out result")

    result = CommandBuilder(["true"]).execute(TimeoutAgent())
    testbase.assert_equal((result.timed_out, result.exit_code), (True, 124))
    return


def test_env_is_passed_through_sudo():
    """
        MYT-857 (D24): exported variables are preserved through sudo's environment reset.
    """
    command = CommandBuilder(["env"]).with_env({"FOO": "bar", "BAZ": "q x"}).elevated().build_command()
    testbase.assert_equal(command, "export FOO=bar && export BAZ='q x' && /usr/bin/sudo -n --preserve-env=FOO,BAZ env")

    plain = CommandBuilder(["env"]).with_env({"FOO": "bar"}).build_command()
    testbase.assert_equal(plain, "export FOO=bar && env")
    return


def test_invalid_env_name_is_rejected():
    """
        MYT-857: a variable name that is not a shell name never reaches the command line.
    """
    for name in ("X;echo injected;Y", "1ABC", "A-B", ""):
        raised = False
        try:
            CommandBuilder(["true"]).with_env({name: "v"})
        except ValueError:
            raised = True
        testbase.assert_true(raised, "invalid variable name %r was accepted" % name)
    return

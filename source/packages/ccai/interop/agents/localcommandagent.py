"""
    .. module:: localcommandagent
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module containing the :class:`LocalCommandAgent` class used to
    execute commands on the local host.
    
    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional, Sequence, Tuple, Union

import os
import signal
import subprocess
import threading
import time

import psutil

from ccai.xmodules.xlogging.enhancedloggers import getEnhancedLogger

from ccai.waiting import TimeoutContext

from ccai.errors.exceptions import SemanticError

from ccai.interop.interfaces.isystemcontext import ISystemContext
from ccai.interop.aspects import AspectsCmd, DEFAULT_CMD_ASPECTS, DEFAULT_DECODE_ERRORS, ActionPattern, LoggingPattern

from ccai.xmodules.xformatting import indent_lines, format_command_result
from ccai.xmodules.xlogging.monitoredscope import MonitoredScope

logger = getEnhancedLogger()


class LocalCommandTimeoutError(TimeoutError, subprocess.TimeoutExpired):
    """
        Raised when a local command does not complete within its timeout.  The command and all of
        its descendants have been killed and reaped when this is raised.  It is a :class:`TimeoutError`
        and, for callers written against earlier releases, a :class:`subprocess.TimeoutExpired`.
    """

    def __init__(self, command: str, timeout: float, stdout: str, stderr: str):
        """
            :param command: The command that timed out.
            :param timeout: The timeout in seconds that expired.
            :param stdout: The output the command produced before it was killed.
            :param stderr: The error output the command produced before it was killed.
        """
        errmsg_lines = [
            "The local command did not complete within {} seconds and was killed.".format(timeout),
            "CMD: {}".format(command),
            "STDOUT:",
            indent_lines(stdout, 1),
            "STDERR:",
            indent_lines(stderr, 1)
        ]
        TimeoutError.__init__(self, os.linesep.join(errmsg_lines))
        self.cmd = command
        self.timeout = timeout
        self.output = stdout
        self.stdout = stdout
        self.stderr = stderr
        return


class LocalCommandAgent(ISystemContext):
    """
        Provides command execution capabilities on the local host without
        relying on a remote connection.
    """
    def __init__(self, aspects: AspectsCmd = DEFAULT_CMD_ASPECTS):
        """
            Initializes a :class:`LocalCommandAgent` instance.

            :param aspects: The default :class:`AspectsCmd` object to use when
                             running commands.
        """

        self._aspects = aspects
        return

    @property
    def aspects(self) -> AspectsCmd:
        """
            The logging, iteration and other aspects that govern how commands
            are executed and monitored on the local host.
        """
        return self._aspects

    def open_session(self, sysctx: Optional[ISystemContext] = None, aspects: Optional[AspectsCmd] = None, **kwargs) -> ISystemContext:  # pylint: disable=arguments-differ
        """
            Create and return a system context for executing commands locally.

            :param sysctx: Optional :class:`ISystemContext` instance to reuse.
            :param aspects: Execution aspects to apply for the session.

            :returns: The current :class:`LocalCommandAgent` instance.
        """
        return self

    def run_cmd(self, command: str, exp_status: Union[int, Sequence] = 0, aspects: Optional[AspectsCmd] = None) -> Tuple[int, str, str]:
        """
            Runs a command on the local host using the specified parameters.

            :param command: The command to run.
            :param exp_status: An integer or sequence of integers that specify
                               the set of expected status codes from the
                               command.
            :param aspects: The run aspects to use when running the command.

            :returns: The status, stdout and stderr from the command that was
                      run.

            :raises LocalCommandTimeoutError: When a run of the command exceeds the shorter of
                                              ``aspects.inactivity_timeout`` and ``aspects.completion_timeout``;
                                              the command and its descendants are killed first.
        """
        # Go through the overrides and if they are not passed use the agent defaults.

        if aspects is None:
            aspects = self._aspects

        completion_toctx = TimeoutContext(aspects.completion_timeout, aspects.completion_interval)
        
        inactivity_timeout = aspects.inactivity_timeout
        monitor_delay = aspects.monitor_delay
        logging_pattern = aspects.logging_pattern
        decode_errors = getattr(aspects, "decode_errors", DEFAULT_DECODE_ERRORS)

        # A local process gives no activity signal, so a single run is limited by the shorter of the
        # inactivity and completion timeouts; the completion timeout is the total limit of a SINGLE_CALL.
        process_timeout = min(inactivity_timeout, aspects.completion_timeout)

        status, stdout, stderr = None, None, None

        this_thr = threading.current_thread()
        monmsg= "Thread failed to exit monitored scope. thid=%s thname=%s cmd=%s" % (this_thr.ident, this_thr.name, command)

        # Run the command using the SINGULAR pattern, we run it once and then return the result
        if aspects.action_pattern == ActionPattern.SINGLE_CALL:

            # Setup a monitored scope for the local call in case of timeout failure
            with MonitoredScope("RUNCMD-SINGULAR", monmsg, completion_toctx, notify_delay=monitor_delay) as _:

                status, stdout, stderr = self._run_process(command, process_timeout, decode_errors)

            self._log_command_result(command, status, stdout, stderr, exp_status, logging_pattern)

        # DO_UNTIL_SUCCESS, run the command until we get a successful expected result or a completion timeout has occured
        elif aspects.action_pattern == ActionPattern.DO_UNTIL_SUCCESS:

            completion_toctx.mark_begin()

            while True:

                # Setup a monitored scope for the local call in case of timeout failure
                with MonitoredScope("RUNCMD-DO_UNTIL_SUCCESS", monmsg, completion_toctx, notify_delay=monitor_delay) as _:
                    status, stdout, stderr = self._run_process(command, process_timeout, decode_errors)

                self._log_command_result(command, status, stdout, stderr, exp_status, logging_pattern)

                if isinstance(exp_status, int):
                    if status == exp_status:
                        break
                elif status in exp_status:
                    break

                if completion_toctx.final_attempt:
                    what_for="command success"
                    details = [
                        "CMD: %s" % command,
                        "STDOUT:",
                        indent_lines(stdout, 1),
                        "STDERR:",
                        indent_lines(stderr, 1),
                    ]
                    toerr = completion_toctx.create_timeout(what_for=what_for, detail=details)
                    raise toerr

                elif not completion_toctx.should_continue():
                    completion_toctx.mark_final_attempt()

                time.sleep(completion_toctx.interval)

        # DO_WHILE_SUCCESS, run the command while it is succeeds or a completion timeout has occured
        elif aspects.action_pattern == ActionPattern.DO_WHILE_SUCCESS:

            completion_toctx.mark_begin()

            while True:

                with MonitoredScope("RUNCMD-DO_WHILE_SUCCESS", monmsg, completion_toctx, notify_delay=monitor_delay) as _:
                    status, stdout, stderr = self._run_process(command, process_timeout, decode_errors)

                self._log_command_result(command, status, stdout, stderr, exp_status, logging_pattern)

                if isinstance(exp_status, int):
                    if status != exp_status:
                        break
                elif status not in exp_status:
                    break

                if completion_toctx.final_attempt:
                    what_for="command failure"
                    details = [
                        "CMD: %s" % command,
                        "STDOUT:",
                        indent_lines(stdout, 1),
                        "STDERR:",
                        indent_lines(stderr, 1),
                    ]
                    toerr = completion_toctx.create_timeout(what_for=what_for, detail=details)
                    raise toerr

                elif not completion_toctx.should_continue():
                    completion_toctx.mark_final_attempt()

                time.sleep(completion_toctx.interval)

        elif aspects.action_pattern == ActionPattern.SINGLE_CONNECTED_CALL or aspects.action_pattern == ActionPattern.DO_UNTIL_CONNECTION_FAILURE:
            errmsg = "LocalAgent currently does not support the SINGLE_CONNECTED_CALL or DO_UNTIL_CONNECTION_FAILURE action patterns."
            raise SemanticError(errmsg) from None
        else:
            errmsg = "LocalAgent: Unknown ActionPattern encountered. action_pattern={}".format(aspects.action_pattern)
            raise SemanticError(errmsg) from None

        return status, stdout, stderr

    def verify_connectivity(self) -> bool:
        """
            Method that can be used to verify that the local command execution
            environment is reachable.

            :returns: A boolean value indicating whether connectivity with the
                      local machine was successful.
        """
        return True

    def _log_command_result(self, command: str, status: int, stdout: str, stderr: str, exp_status: Union[int, Sequence[int]],
                            logging_pattern: LoggingPattern):
        """
            Private method that handles the logging of command results based on
            the expected status and logging pattern specified.

            :param command: The command that was run.
            :param status: The status code returned from running the command.
            :param stdout: The contents of the standard output from running the
                           command.
            :param stderr: The contents of the error output from running the
                           command.
            :param exp_status: The status code or possible status codes that was
                               expected to be returned from running the command.
            :param logging_pattern: The result logging pattern (:class:`LoggingPattern`) to use when logging.
        """
        # pylint: disable=no-self-use

        msg = "Command result from a local agent."

        if isinstance(exp_status, int):
            exp_status = [exp_status]

        if status in exp_status:
            if logging_pattern == LoggingPattern.ALL_RESULTS or logging_pattern == LoggingPattern.SUCCESS_ONLY:
                fullmsg = format_command_result(msg, command, status, stdout, stderr)
                logger.info(fullmsg)
        else:
            if logging_pattern == LoggingPattern.ALL_RESULTS or logging_pattern == LoggingPattern.FAILURE_ONLY:
                fullmsg = format_command_result(msg, command, status, stdout, stderr)
                logger.error(fullmsg)

        return

    def _run_process(self, command: str, timeout: float, decode_errors: str) -> Tuple[int, str, str]:
        """
            Runs the command once in a shell and collects its result.  The command runs in its own
            process group (POSIX) so that, on timeout, the shell and everything it started are killed.

            :param command: The command to run.
            :param timeout: The time in seconds the command may run.
            :param decode_errors: The error handler used to decode output that is not valid UTF-8.

            :returns: The status, stdout and stderr from the command that was run.

            :raises LocalCommandTimeoutError: When the command does not complete within ``timeout``.
        """
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True,
                                start_new_session=(os.name == "posix"))
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill_process_tree(proc)
            # Reap the killed process and collect the output it produced before it was killed.
            stdout, stderr = proc.communicate()
            stdout = stdout.decode("utf-8", decode_errors)
            stderr = stderr.decode("utf-8", decode_errors)
            raise LocalCommandTimeoutError(command, timeout, stdout, stderr) from None

        status = proc.returncode
        stdout = stdout.decode("utf-8", decode_errors)
        stderr = stderr.decode("utf-8", decode_errors)

        return status, stdout, stderr

    def _kill_process_tree(self, proc: subprocess.Popen):
        """
            Kills a process started by :meth:`_run_process` and all of its descendants.

            :param proc: The process to kill.
        """
        if os.name == "posix":
            # The process leads its own session and process group, so the group id is its pid.
            try:
                os.killpg(proc.pid, getattr(signal, "SIGKILL"))
            except ProcessLookupError:
                # The whole group has already exited.
                pass
        else:
            descendants = []
            try:
                descendants = psutil.Process(proc.pid).children(recursive=True)
            except psutil.NoSuchProcess:
                # The shell has already exited.
                descendants = []
            for child in descendants:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    # The child exited on its own.
                    pass
            proc.kill()

        return

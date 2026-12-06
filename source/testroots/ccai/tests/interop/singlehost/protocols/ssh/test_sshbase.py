
import logging

import ccai.testbase as testbase
from ccai.credentials.sshcredential import SshCredential
from ccai.interop.protocols.ssh import sshbase
from ccai.interop.protocols.ssh.sshconst import TEMPLATE_COMMAND_SUCCESS, TEMPLATE_COMMAND_FAILURE
from ccai.errors.exceptions import SemanticError
from ccai.errors.xtraceback import format_exception
from ccai.interop.aspects import ActionPattern, AspectsCmd, LoggingPattern
from ccai.interop.protocols.ssh.sshhelpers import RedactedInput
from ccai.testbase.mocking import create_class_patch, create_module_patch

from ccai.testshared.fakes.fake_ssh_exec import FakeExecChannel, FakeExecClient


class DummySsh(sshbase.SshBase):
    """Simple subclass that records commands."""
    def __init__(self, host: str, cred: SshCredential):
        super().__init__(host, cred)
        self.next_result = (0, "", "")
        self.command = None

    def run_cmd(self, command: str, exp_status=0, user=None, pty_params=None, aspects=None):
        self.command = command
        return self.next_result

def create_ssh():
    cred = SshCredential(identifier="dummy", categories=["ssh"], username="u", password="p")
    ssh = DummySsh("localhost", cred)
    return ssh


def test_load_key_file_prefers_rsa():
    ssh = create_ssh()
    with create_class_patch(sshbase.paramiko.RSAKey, "from_private_key_file") as rsa_patch, \
         create_class_patch(sshbase.paramiko.ECDSAKey, "from_private_key_file") as ecdsa_patch, \
         create_class_patch(sshbase.paramiko.Ed25519Key, "from_private_key_file") as ed_patch:
        rsa_patch.configure(return_value="rsa")
        ecdsa_patch.configure(side_effect=lambda *a, **k: (_ for _ in ()).throw(Exception("no")))
        ed_patch.configure(side_effect=lambda *a, **k: (_ for _ in ()).throw(Exception("no")))
        result = ssh._load_key_file("/tmp/key", "pw")
        rsa_patch.assert_called_once_with("/tmp/key", password="pw")
        testbase.assert_equal(ecdsa_patch.call_count, 0)
        testbase.assert_equal(ed_patch.call_count, 0)
        testbase.assert_equal(result, "rsa")
    return


def test_load_key_file_raises_when_all_fail():
    ssh = create_ssh()
    with create_class_patch(sshbase.paramiko.RSAKey, "from_private_key_file") as rsa_patch, \
         create_class_patch(sshbase.paramiko.ECDSAKey, "from_private_key_file") as ecdsa_patch, \
         create_class_patch(sshbase.paramiko.Ed25519Key, "from_private_key_file") as ed_patch:
        rsa_patch.configure(side_effect=lambda *a, **k: (_ for _ in ()).throw(Exception("fail")))
        ecdsa_patch.configure(side_effect=lambda *a, **k: (_ for _ in ()).throw(Exception("fail")))
        ed_patch.configure(side_effect=lambda *a, **k: (_ for _ in ()).throw(Exception("fail")))
        raised = False
        try:
            ssh._load_key_file("/tmp/key", "pw")
        except sshbase.ConfigurationError:
            raised = True
        testbase.assert_equal(raised, True)
    return


def test_log_command_result_success_and_failure():
    ssh = create_ssh()
    with create_module_patch(sshbase, "logger", recursive=True) as mock_logger:
        ssh._log_command_result("cmd", 0, "out", "", 0, LoggingPattern.ALL_RESULTS)
        exp = TEMPLATE_COMMAND_SUCCESS % (ssh._target_tag, "cmd", "out", "")
        mock_logger.info.assert_called_once_with(exp)
        ssh._log_command_result("cmd", 1, "o", "e", [0], LoggingPattern.ALL_RESULTS)
        mock_logger.error.assert_called_once_with(TEMPLATE_COMMAND_FAILURE % (ssh._target_tag, "cmd", "o", "e"))
    return


def test_verify_connectivity_true_and_false():
    ssh = create_ssh()
    ssh.next_result = (0, "Hello\n", "")
    vok = ssh.verify_connectivity()
    testbase.assert_equal(vok, True)
    testbase.assert_equal(ssh.command, "echo Hello")
    ssh.next_result = (1, "bad", "")
    vok = ssh.verify_connectivity()
    testbase.assert_equal(vok, False)
    return


def test_ssh_execute_command_passes_parameters():
    ssh = create_ssh()
    with create_module_patch(sshbase, "ssh_execute_command") as exec_patch:
        exec_patch.configure(return_value=(1, "o", "e"))
        result = ssh._ssh_execute_command("runner", "cmd", pty_params={"a":1}, inactivity_timeout=10, inactivity_interval=2, chunk_size=64)
        exec_patch.assert_called_once_with("runner", "cmd", pty_params={"a":1}, inactivity_timeout=10, inactivity_interval=2, chunk_size=64)
        testbase.assert_equal(result, (1, "o", "e"))
    return


class CaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def test_log_command_result_logs_failure_for_integer_expected_status():
    """
        MYT-728: a failed command is logged at ERROR when exp_status is an int, as it is for a sequence.
    """
    ssh = create_ssh()
    handler = CaptureHandler()
    sshbase.logger.addHandler(handler)
    try:
        ssh._log_command_result("false", 1, "", "", 0, LoggingPattern.FAILURE_ONLY)
        ssh._log_command_result("false", 1, "", "", [0], LoggingPattern.FAILURE_ONLY)
        ssh._log_command_result("true", 0, "", "", 0, LoggingPattern.FAILURE_ONLY)
    finally:
        sshbase.logger.removeHandler(handler)
    levels = [rec.levelname for rec in handler.records]
    testbase.assert_equal(levels, ["ERROR", "ERROR"])
    return


# ----------------------------------------------------------------------------------------------
# W10 (MYT-684, MYT-007): run_cmd(stdin=...) through the shared SshBase layer.
# ----------------------------------------------------------------------------------------------
STDIN_SECRET = "s3cr3t-sudo-pw"


def test_ssh_execute_command_passes_stdin_as_redacted_input():
    ssh = create_ssh()
    with create_module_patch(sshbase, "ssh_execute_command") as exec_patch:
        exec_patch.configure(return_value=(0, "", ""))
        ssh._ssh_execute_command("runner", "sudo -S -v", stdin=STDIN_SECRET + "\n")
        call_kwargs = exec_patch.call_args[1]
    testbase.assert_true(isinstance(call_kwargs["input"], RedactedInput), "input is %r" % type(call_kwargs["input"]))
    testbase.assert_equal(bytes(call_kwargs["input"]), (STDIN_SECRET + "\n").encode("utf-8"))
    testbase.assert_true(STDIN_SECRET not in repr(exec_patch.call_args), "the recorded call shows the stdin")
    return


def test_run_cmd_writes_stdin_to_the_exec_channel():
    ssh = create_ssh()
    channel = FakeExecChannel()
    status, stdout, _ = ssh._run_cmd(FakeExecClient(channel), "cat", stdin=STDIN_SECRET + "\n",
                                     aspects=AspectsCmd(inactivity_timeout=5, inactivity_interval=0.01, logging_pattern=LoggingPattern.FAILURE_ONLY))
    testbase.assert_equal(status, 0)
    testbase.assert_equal(channel.command, "cat")
    testbase.assert_equal(bytes(channel.sent), (STDIN_SECRET + "\n").encode("utf-8"))
    testbase.assert_equal(channel.write_shut, True)
    testbase.assert_equal(channel.pty, None)
    testbase.assert_equal(stdout, STDIN_SECRET + "\n")
    return


def test_run_cmd_refuses_stdin_with_a_pty():
    ssh = create_ssh()
    channel = FakeExecChannel()
    raised = None
    try:
        ssh._run_cmd(FakeExecClient(channel), "sudo -S -v", pty_params={"term": "vt100"}, stdin=STDIN_SECRET)
    except SemanticError as xcpt:
        raised = xcpt
    testbase.assert_true(raised is not None, "stdin with a PTY was not refused")
    testbase.assert_true(STDIN_SECRET not in str(raised), "the error shows the stdin")
    testbase.assert_equal(channel.events, [])
    return


def test_run_cmd_refuses_stdin_with_the_default_pty_of_the_object():
    ssh = create_ssh()
    ssh._pty_params = {"term": "vt100"}
    raised = False
    try:
        ssh._run_cmd(FakeExecClient(), "sudo -S -v", stdin=STDIN_SECRET)
    except SemanticError:
        raised = True
    testbase.assert_equal(raised, True)
    return


def test_run_cmd_refuses_stdin_that_is_not_text():
    ssh = create_ssh()
    raised = None
    try:
        ssh._run_cmd(FakeExecClient(), "cat", stdin=STDIN_SECRET.encode("utf-8"))
    except SemanticError as xcpt:
        raised = xcpt
    testbase.assert_true(raised is not None, "bytes stdin was not refused")
    testbase.assert_true(STDIN_SECRET not in str(raised), "the error shows the stdin")
    return


def test_run_cmd_without_stdin_does_not_pass_one():
    ssh = create_ssh()
    calls = []

    def fake_execute(ssh_runner, command, pty_params=None, inactivity_timeout=None, inactivity_interval=None, chunk_size=1024):
        calls.append(command)
        return 0, "", ""

    ssh._ssh_execute_command = fake_execute
    status, _, _ = ssh._run_cmd("runner", "true")
    testbase.assert_equal(status, 0)
    testbase.assert_equal(calls, ["true"])
    return


def test_stdin_is_written_on_every_attempt_and_never_logged():
    """
        A repeating action pattern writes the stdin to each attempt; neither the result logging nor the
        completion timeout error shows it.
    """
    ssh = create_ssh()
    received = []

    def fake_execute(ssh_runner, command, pty_params=None, inactivity_timeout=None, inactivity_interval=None, chunk_size=1024, *, stdin=None):
        received.append(stdin)
        return 1, "out", "err"

    ssh._ssh_execute_command = fake_execute
    aspects = AspectsCmd(action_pattern=ActionPattern.DO_UNTIL_SUCCESS, completion_timeout=0.3, completion_interval=0.05,
                         logging_pattern=LoggingPattern.ALL_RESULTS)

    handler = CaptureHandler()
    sshbase.logger.addHandler(handler)
    timeout_error = None
    try:
        ssh._run_cmd("runner", "sudo -S -v", stdin=STDIN_SECRET, aspects=aspects)
    except TimeoutError as xcpt:
        timeout_error = xcpt
    finally:
        sshbase.logger.removeHandler(handler)

    testbase.assert_true(timeout_error is not None, "DO_UNTIL_SUCCESS did not time out")
    testbase.assert_true(len(received) >= 2, "attempts: %d" % len(received))
    testbase.assert_equal(set(received), {STDIN_SECRET})
    testbase.assert_true(len(handler.records) >= 2, "no command results were logged")
    for record in handler.records:
        testbase.assert_true(STDIN_SECRET not in record.getMessage(), "a log line shows the stdin")
    testbase.assert_true(STDIN_SECRET not in str(timeout_error), "the timeout error shows the stdin")
    return


def test_inactivity_timeout_report_does_not_show_stdin():
    """
        The enhanced traceback prints the argument values of every frame; the stdin is not among them.
    """
    ssh = create_ssh()
    channel = FakeExecChannel(hang=True)
    timeout_error = None
    try:
        ssh._run_cmd(FakeExecClient(channel), "cat", stdin=STDIN_SECRET,
                     aspects=AspectsCmd(inactivity_timeout=0.2, inactivity_interval=0.02, logging_pattern=LoggingPattern.FAILURE_ONLY))
    except TimeoutError as xcpt:
        timeout_error = xcpt
    testbase.assert_true(timeout_error is not None, "the hanging command did not time out")
    testbase.assert_equal(bytes(channel.sent), STDIN_SECRET.encode("utf-8"))
    report = "\n".join(format_exception(timeout_error))
    testbase.assert_true("_ssh_execute_command" in report or "ssh_execute_command" in report, "unexpected report:\n%s" % report)
    testbase.assert_true(STDIN_SECRET not in report, "the failure report shows the stdin:\n%s" % report)
    testbase.assert_true(STDIN_SECRET not in str(timeout_error), "the timeout error shows the stdin")
    return

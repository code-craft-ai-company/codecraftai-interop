
import logging
import os
import shutil

import ccai.testbase as testbase
from ccai.credentials.sshcredential import SshCredential
from ccai.interop.protocols.ssh import sshbase
from ccai.interop.protocols.ssh.backends import paramikobackend
from ccai.interop.protocols.ssh.sshconst import TEMPLATE_COMMAND_SUCCESS, TEMPLATE_COMMAND_FAILURE
from ccai.errors.exceptions import SemanticError
from ccai.errors.xtraceback import format_exception
from ccai.interop.aspects import ActionPattern, AspectsCmd, LoggingPattern
from ccai.interop.protocols.ssh.sshhelpers import RedactedInput
from ccai.testbase.mocking import create_class_patch, create_module_patch

from ccai.testshared.fakes.fake_ssh_exec import FakeExecChannel, make_fake_exec_client
from ccai.testshared.fakes.ssh_test_keys import CLIENT_KEY_TYPES, private_key_text, write_client_key
from ccai.testshared.sshbackendcases import SSH_TEST_BACKENDS, make_private_dir

from ccai.protocols.ssh.sshkeys import SshECDSAKey, SshEd25519Key, SshRSAKey


# Every test of this module that builds an SshBase runs on both backends (W12 P2).  The key loading tests patch
# paramiko's key classes on the paramiko backend (which moved from sshbase to backends.paramikobackend) and load
# real key files on the native backend, whose single loader recognizes the key type itself.


class DummySsh(sshbase.SshBase):
    """Simple subclass that records commands."""
    def __init__(self, host: str, cred: SshCredential, backend: str = None):
        super().__init__(host, cred, backend=backend)
        self.next_result = (0, "", "")
        self.command = None

    def run_cmd(self, command: str, exp_status=0, user=None, pty_params=None, aspects=None):
        self.command = command
        return self.next_result

def create_ssh(backend=None):
    cred = SshCredential(identifier="dummy", categories=["ssh"], username="u", password="p")
    ssh = DummySsh("localhost", cred, backend=backend)
    return ssh


def test_load_key_file_prefers_rsa():
    ssh = create_ssh()
    with create_class_patch(paramikobackend.paramiko.RSAKey, "from_private_key_file") as rsa_patch, \
         create_class_patch(paramikobackend.paramiko.ECDSAKey, "from_private_key_file") as ecdsa_patch, \
         create_class_patch(paramikobackend.paramiko.Ed25519Key, "from_private_key_file") as ed_patch:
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
    with create_class_patch(paramikobackend.paramiko.RSAKey, "from_private_key_file") as rsa_patch, \
         create_class_patch(paramikobackend.paramiko.ECDSAKey, "from_private_key_file") as ecdsa_patch, \
         create_class_patch(paramikobackend.paramiko.Ed25519Key, "from_private_key_file") as ed_patch:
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


NATIVE_KEY_CLASSES = {"ed25519": SshEd25519Key, "ecdsa": SshECDSAKey, "rsa": SshRSAKey}
PARAMIKO_KEY_CLASS_NAMES = {"ed25519": "Ed25519Key", "ecdsa": "ECDSAKey", "rsa": "RSAKey"}
KEY_PASSPHRASE = "k3y-passphrase"


def expected_key_class(ssh_backend, label):
    if ssh_backend == "paramiko":
        rtnval = getattr(paramikobackend.paramiko, PARAMIKO_KEY_CLASS_NAMES[label])
    else:
        rtnval = NATIVE_KEY_CLASSES[label]
    return rtnval


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_load_key_file_loads_every_key_type_and_expands_the_path(ssh_backend):
    """
        Real key files (plain and encrypted) load on each backend into the backend's key class; '~' is expanded.
    """
    ssh = create_ssh(ssh_backend)
    keydir = make_private_dir("ccai-keys-")
    saved_home = os.environ.get("HOME", None)
    try:
        os.environ["HOME"] = keydir
        for label in CLIENT_KEY_TYPES:
            write_client_key(keydir, label)
            write_client_key(keydir, label, passphrase=KEY_PASSPHRASE)
            plain = ssh._load_key_file(os.path.join("~", "id_" + label), None)
            encrypted = ssh._load_key_file(os.path.join(keydir, "id_{}_enc".format(label)), KEY_PASSPHRASE)
            testbase.assert_true(isinstance(plain, expected_key_class(ssh_backend, label)),
                                 "{} key loaded as {}".format(label, type(plain).__name__))
            testbase.assert_true(isinstance(encrypted, expected_key_class(ssh_backend, label)),
                                 "encrypted {} key loaded as {}".format(label, type(encrypted).__name__))
    finally:
        if saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved_home
        shutil.rmtree(keydir, ignore_errors=True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_load_key_raw_and_failures_are_configuration_errors(ssh_backend):
    """
        keyraw loads on each backend; a wrong passphrase, a file that is no key and a missing file are
        ConfigurationError, and the message never shows the key text or the passphrase.
    """
    ssh = create_ssh(ssh_backend)
    raw = private_key_text("ed25519")
    testbase.assert_true(isinstance(ssh._load_key(raw, None), expected_key_class(ssh_backend, "ed25519")))

    keydir = make_private_dir("ccai-keys-")
    try:
        enc_path, _ = write_client_key(keydir, "ecdsa", passphrase=KEY_PASSPHRASE)
        garbage_path = os.path.join(keydir, "not_a_key")
        with open(garbage_path, "w") as garbage_file:
            garbage_file.write("this is not a private key\n")

        attempts = [
            lambda: ssh._load_key_file(enc_path, "wrong-passphrase"),
            lambda: ssh._load_key_file(garbage_path, None),
            lambda: ssh._load_key_file(os.path.join(keydir, "missing"), None),
            lambda: ssh._load_key(private_key_text("rsa", passphrase=KEY_PASSPHRASE), "wrong-passphrase"),
        ]
        for attempt in attempts:
            raised = None
            try:
                attempt()
            except sshbase.ConfigurationError as xcpt:
                raised = xcpt
            testbase.assert_true(raised is not None, "a key that cannot be loaded was not a ConfigurationError")
            testbase.assert_true("wrong-passphrase" not in str(raised), "the error shows the passphrase")
            testbase.assert_true("PRIVATE KEY" not in str(raised), "the error shows the key text")
    finally:
        shutil.rmtree(keydir, ignore_errors=True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_log_command_result_success_and_failure(ssh_backend):
    ssh = create_ssh(ssh_backend)
    with create_module_patch(sshbase, "logger", recursive=True) as mock_logger:
        ssh._log_command_result("cmd", 0, "out", "", 0, LoggingPattern.ALL_RESULTS)
        exp = TEMPLATE_COMMAND_SUCCESS % (ssh._target_tag, "cmd", "out", "")
        mock_logger.info.assert_called_once_with(exp)
        ssh._log_command_result("cmd", 1, "o", "e", [0], LoggingPattern.ALL_RESULTS)
        mock_logger.error.assert_called_once_with(TEMPLATE_COMMAND_FAILURE % (ssh._target_tag, "cmd", "o", "e"))
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_verify_connectivity_true_and_false(ssh_backend):
    ssh = create_ssh(ssh_backend)
    ssh.next_result = (0, "Hello\n", "")
    vok = ssh.verify_connectivity()
    testbase.assert_equal(vok, True)
    testbase.assert_equal(ssh.command, "echo Hello")
    ssh.next_result = (1, "bad", "")
    vok = ssh.verify_connectivity()
    testbase.assert_equal(vok, False)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_passes_parameters(ssh_backend):
    ssh = create_ssh(ssh_backend)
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


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_log_command_result_logs_failure_for_integer_expected_status(ssh_backend):
    """
        MYT-728: a failed command is logged at ERROR when exp_status is an int, as it is for a sequence.
    """
    ssh = create_ssh(ssh_backend)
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


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_passes_stdin_as_redacted_input(ssh_backend):
    ssh = create_ssh(ssh_backend)
    with create_module_patch(sshbase, "ssh_execute_command") as exec_patch:
        exec_patch.configure(return_value=(0, "", ""))
        ssh._ssh_execute_command("runner", "sudo -S -v", stdin=STDIN_SECRET + "\n")
        call_kwargs = exec_patch.call_args[1]
    testbase.assert_true(isinstance(call_kwargs["input"], RedactedInput), "input is %r" % type(call_kwargs["input"]))
    testbase.assert_equal(bytes(call_kwargs["input"]), (STDIN_SECRET + "\n").encode("utf-8"))
    testbase.assert_true(STDIN_SECRET not in repr(exec_patch.call_args), "the recorded call shows the stdin")
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_run_cmd_writes_stdin_to_the_exec_channel(ssh_backend):
    ssh = create_ssh(ssh_backend)
    channel = FakeExecChannel()
    status, stdout, _ = ssh._run_cmd(make_fake_exec_client(ssh_backend, channel), "cat", stdin=STDIN_SECRET + "\n",
                                     aspects=AspectsCmd(inactivity_timeout=5, inactivity_interval=0.01, logging_pattern=LoggingPattern.FAILURE_ONLY))
    testbase.assert_equal(status, 0)
    testbase.assert_equal(channel.command, "cat")
    testbase.assert_equal(bytes(channel.sent), (STDIN_SECRET + "\n").encode("utf-8"))
    testbase.assert_equal(channel.write_shut, True)
    testbase.assert_equal(channel.pty, None)
    testbase.assert_equal(stdout, STDIN_SECRET + "\n")
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_run_cmd_refuses_stdin_with_a_pty(ssh_backend):
    ssh = create_ssh(ssh_backend)
    channel = FakeExecChannel()
    raised = None
    try:
        ssh._run_cmd(make_fake_exec_client(ssh_backend, channel), "sudo -S -v", pty_params={"term": "vt100"}, stdin=STDIN_SECRET)
    except SemanticError as xcpt:
        raised = xcpt
    testbase.assert_true(raised is not None, "stdin with a PTY was not refused")
    testbase.assert_true(STDIN_SECRET not in str(raised), "the error shows the stdin")
    testbase.assert_equal(channel.events, [])
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_run_cmd_refuses_stdin_with_the_default_pty_of_the_object(ssh_backend):
    ssh = create_ssh(ssh_backend)
    ssh._pty_params = {"term": "vt100"}
    raised = False
    try:
        ssh._run_cmd(make_fake_exec_client(ssh_backend), "sudo -S -v", stdin=STDIN_SECRET)
    except SemanticError:
        raised = True
    testbase.assert_equal(raised, True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_run_cmd_refuses_stdin_that_is_not_text(ssh_backend):
    ssh = create_ssh(ssh_backend)
    raised = None
    try:
        ssh._run_cmd(make_fake_exec_client(ssh_backend), "cat", stdin=STDIN_SECRET.encode("utf-8"))
    except SemanticError as xcpt:
        raised = xcpt
    testbase.assert_true(raised is not None, "bytes stdin was not refused")
    testbase.assert_true(STDIN_SECRET not in str(raised), "the error shows the stdin")
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_run_cmd_without_stdin_does_not_pass_one(ssh_backend):
    ssh = create_ssh(ssh_backend)
    calls = []

    def fake_execute(ssh_runner, command, pty_params=None, inactivity_timeout=None, inactivity_interval=None, chunk_size=1024):
        calls.append(command)
        return 0, "", ""

    ssh._ssh_execute_command = fake_execute
    status, _, _ = ssh._run_cmd("runner", "true")
    testbase.assert_equal(status, 0)
    testbase.assert_equal(calls, ["true"])
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_stdin_is_written_on_every_attempt_and_never_logged(ssh_backend):
    """
        A repeating action pattern writes the stdin to each attempt; neither the result logging nor the
        completion timeout error shows it.
    """
    ssh = create_ssh(ssh_backend)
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


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_inactivity_timeout_report_does_not_show_stdin(ssh_backend):
    """
        The enhanced traceback prints the argument values of every frame; the stdin is not among them.
    """
    ssh = create_ssh(ssh_backend)
    channel = FakeExecChannel(hang=True)
    timeout_error = None
    try:
        ssh._run_cmd(make_fake_exec_client(ssh_backend, channel), "cat", stdin=STDIN_SECRET,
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

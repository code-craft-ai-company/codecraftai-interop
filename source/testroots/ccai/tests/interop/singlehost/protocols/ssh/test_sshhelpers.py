import os
import tempfile
import threading
import time

import ccai.testbase as testbase
from ccai.errors.exceptions import ProtocolError
from ccai.testbase.mocking import create_module_patch
from ccai.interop.protocols.ssh import sshhelpers
from ccai.interop.protocols.ssh.backends import paramikobackend
from ccai.interop.protocols.ssh.backends.nativesshchannel import NativeSshChannel
from ccai.interop.protocols.ssh.sshhelpers import (
    lookup_entry_type,
    primitive_parse_directory_listing,
    primitive_directory_exists,
    primitive_file_exists,
    primitive_file_pull,
    primitive_file_push,
    ssh_execute_command_in_channel,
)
from ccai.interop.protocols.ssh.sshconst import INTERACTIVE_PROMPT_BYTES
from ccai.testshared.fakes.fake_native_channel import FakeNativeChannel
from ccai.testshared.fakes.fake_ssh_exec import FakeExecChannel, make_fake_exec_client
from ccai.testshared.sshbackendcases import SSH_TEST_BACKENDS
import stat

from ccai.protocols.ssh.sshsftp import SshSFTPAttributes


# The tests below that use an SSH object run on both backends (W12 P2): "paramiko" with paramiko-shaped fakes and
# paramiko's own classes, "native" with the native backend's wrapper types around protocol-ssh shaped fakes.  The
# text parsing tests (directory listings, decode handlers, RedactedInput) and the primitive_* tests that patch
# ssh_execute_command use no SSH object, so they have no backend to run on.


def make_sftp_attributes(ssh_backend, mode):
    """
        The SFTP attributes class of each backend: paramiko.SFTPAttributes, or protocol-ssh's SshSFTPAttributes.
    """
    if ssh_backend == "paramiko":
        attr = paramikobackend.paramiko.SFTPAttributes()
        attr.st_mode = mode
        attr.st_uid = 1000
        attr.st_gid = 1000
        attr.st_size = 0
    else:
        attr = SshSFTPAttributes(size=0, uid=1000, gid=1000, mode=mode, atime=0, mtime=0)
    return attr


class DummySFTPAttr:
    def __init__(self, mode):
        self.st_mode = mode
        self.st_uid = 1000
        self.st_gid = 1000
        self.st_size = 0
        self.st_atime = 0
        self.st_mtime = 0


def test_lookup_entry_type():
    file_attr = DummySFTPAttr(stat.S_IFREG)
    dir_attr = DummySFTPAttr(stat.S_IFDIR)
    link_attr = DummySFTPAttr(stat.S_IFLNK)
    char_attr = DummySFTPAttr(stat.S_IFCHR)
    block_attr = DummySFTPAttr(stat.S_IFBLK)

    testbase.assert_equal(lookup_entry_type("/", "f", file_attr), "file")
    testbase.assert_equal(lookup_entry_type("/", "d", dir_attr), "dir")
    testbase.assert_equal(lookup_entry_type("/", "l", link_attr), "link")
    testbase.assert_equal(lookup_entry_type("/", "c", char_attr), "char")
    testbase.assert_equal(lookup_entry_type("/", "b", block_attr), "block")
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_lookup_entry_type_with_the_sftp_attributes_of_each_backend(ssh_backend):
    file_attr = make_sftp_attributes(ssh_backend, stat.S_IFREG | 0o644)
    dir_attr = make_sftp_attributes(ssh_backend, stat.S_IFDIR | 0o755)
    link_attr = make_sftp_attributes(ssh_backend, stat.S_IFLNK | 0o777)
    char_attr = make_sftp_attributes(ssh_backend, stat.S_IFCHR)
    block_attr = make_sftp_attributes(ssh_backend, stat.S_IFBLK)

    testbase.assert_equal(lookup_entry_type("/", "f", file_attr), "file")
    testbase.assert_equal(lookup_entry_type("/", "d", dir_attr), "dir")
    testbase.assert_equal(lookup_entry_type("/", "l", link_attr), "link")
    testbase.assert_equal(lookup_entry_type("/", "c", char_attr), "char")
    testbase.assert_equal(lookup_entry_type("/", "b", block_attr), "block")
    return


def test_primitive_parse_directory_listing():
    content = (
        "drwxr-xr-x 2 user group 4096 Jul 4 00:37 dir1\n"
        "-rw-r--r-- 1 user group  123 Jul 4 00:37 file1\n"
        "lrwxrwxrwx 1 user group   10 Jul 4 00:37 link1 -> /tmp/target\n"
    )
    entries = primitive_parse_directory_listing("/", content)
    testbase.assert_equal(entries["dir1"]["type"], "dir")
    testbase.assert_equal(entries["file1"]["type"], "file")
    testbase.assert_equal(entries["link1"]["type"], "link")
    testbase.assert_equal(entries["link1"]["name"], "link1")
    return


class DummyChannel:
    def __init__(self, stdout_chunks, stderr_chunks=None):
        self.sent = []
        self.in_buffer = DummyPipe(stdout_chunks)
        self.in_stderr_buffer = DummyPipe(stderr_chunks or [])

    def sendall(self, data):
        self.sent.append(data)


class DummyPipe:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.index = 0

    def read(self, nbytes, timeout):
        if self.index >= len(self.chunks):
            raise paramikobackend.paramiko.buffered_pipe.PipeTimeout()
        out = self.chunks[self.index]
        self.index += 1
        return out


def make_chunk_channel(ssh_backend, stdout_chunks):
    """
        An interactive channel whose output is already buffered: DummyChannel (paramiko-shaped pipes), or a
        non-blocking FakeNativeChannel in the native backend's NativeSshChannel.
    """
    if ssh_backend == "paramiko":
        rtnval = DummyChannel(stdout_chunks, [])
    else:
        fake = FakeNativeChannel(blocking=False)
        for chunk in stdout_chunks:
            fake.feed(chunk)
        rtnval = NativeSshChannel(fake)
    return rtnval


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_in_channel_success(ssh_backend):
    chunks = [
        b"cmd\n", b"out\n" + INTERACTIVE_PROMPT_BYTES,
        b"echo $?\n", b"0\n" + INTERACTIVE_PROMPT_BYTES,
    ]
    chan = make_chunk_channel(ssh_backend, [chunks[0] + chunks[1]])
    # For the recursive status check call, use second set of chunks
    status_chunks = [chunks[2] + chunks[3]]
    chan_status = make_chunk_channel(ssh_backend, status_chunks)

    # Patch status helper so that the exit-status check uses the dedicated status channel
    def status_side_effect(channel, *, read_timeout, inactivity_timeout, inactivity_interval, chunk_size):
        status_stdout_buffer, status_stderr_buffer = sshhelpers._ssh_execute_command_in_channel_imp(
            chan_status, "echo $?", read_timeout, inactivity_timeout, inactivity_interval, chunk_size
        )
        status_stdout, _ = sshhelpers._process_channel_output("echo $?", status_stdout_buffer, status_stderr_buffer)
        return int(status_stdout)

    with create_module_patch(sshhelpers, "_get_exit_status_in_channel") as mock_status:
        mock_status.configure(side_effect=status_side_effect)
        status, stdout, stderr = ssh_execute_command_in_channel(chan, "cmd", read_timeout=0.1)
    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout, "out")
    testbase.assert_equal(stderr, "")
    return


def test_primitive_directory_exists_and_file_exists():
    with create_module_patch(sshhelpers, "ssh_execute_command") as mock_exec:
        mock_exec.configure(return_value=(0, "exists\n", ""))
        testbase.assert_equal(primitive_directory_exists(None, "/tmp"), True)
        testbase.assert_equal(primitive_file_exists(None, "/tmp/x"), True)
        mock_exec.configure(return_value=(1, "", "err"))
        testbase.assert_equal(primitive_directory_exists(None, "/tmp"), False)
        testbase.assert_equal(primitive_file_exists(None, "/tmp/x"), False)
    return


def test_primitive_file_pull_and_push():
    with tempfile.TemporaryDirectory() as tdir:
        local_in = os.path.join(tdir, "in.txt")
        local_out = os.path.join(tdir, "out.txt")
        with open(local_in, "w") as f:
            f.write("content")

        calls = []

        def fake_exec(client, command, **kwargs):
            calls.append((command, kwargs))
            if command.startswith("cat >"):
                return 0, b"", b""
            return 0, b"content", b""

        with create_module_patch(sshhelpers, "ssh_execute_command") as mock_exec:
            mock_exec.configure(side_effect=fake_exec)
            primitive_file_pull(None, "remote", local_out)
            primitive_file_push(None, local_in, "remote")

        with open(local_out) as f:
            outdata = f.read()

        testbase.assert_equal(outdata, "content")
        testbase.assert_equal(calls[0][0], "cat remote")
        testbase.assert_equal(calls[1][0], "cat > remote")
    return


class ScriptedChannel:
    """
        Stand-in for a paramiko interactive channel: real BufferedPipe objects for stdout and stderr,
        fed by a scripted list of (delay_seconds, bytes) chunks once the command is sent.
    """

    def __init__(self, script):
        self.in_buffer = paramikobackend.paramiko.buffered_pipe.BufferedPipe()
        self.in_stderr_buffer = paramikobackend.paramiko.buffered_pipe.BufferedPipe()
        self.sent = []
        self._script = script

    def sendall(self, data):
        self.sent.append(data)
        script = self._script
        self._script = []

        def feed():
            for delay, chunk in script:
                time.sleep(delay)
                self.in_buffer.feed(chunk)

        threading.Thread(target=feed, name="scripted-channel-feeder", daemon=True).start()


def make_scripted_channel(ssh_backend, script):
    """
        An interactive channel fed by a script once the command is sent: ScriptedChannel (paramiko BufferedPipe), or
        a FakeNativeChannel in the native backend's NativeSshChannel.
    """
    if ssh_backend == "paramiko":
        rtnval = ScriptedChannel(script)
    else:
        rtnval = NativeSshChannel(FakeNativeChannel(script=script))
    return rtnval


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_interactive_command_is_not_slowed_by_stderr_polling(ssh_backend):
    """
        MYT-039: a command whose output and prompt arrive at once returns without waiting on the
        (always empty) stderr pipe of the pty channel.
    """
    chan = make_scripted_channel(ssh_backend, [(0, b"true\r\n" + INTERACTIVE_PROMPT_BYTES)])
    start = time.time()
    ssh_execute_command_in_channel(chan, "true", read_timeout=2, inactivity_timeout=10, status_check=True)
    elapsed = time.time() - start
    testbase.assert_true(elapsed < 1.5, "a command that answered at once took %.1fs" % elapsed)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_interactive_command_silent_longer_than_read_timeout_is_not_cut_off(ssh_backend):
    """
        MYT-039: a command may stay silent for longer than read_timeout; only inactivity_timeout ends the wait.
    """
    command = "sleep 3; echo done"
    chan = make_scripted_channel(ssh_backend, [(0, command.encode() + b"\r\n"), (3.0, b"done\r\n" + INTERACTIVE_PROMPT_BYTES)])
    result = ssh_execute_command_in_channel(chan, command, read_timeout=0.5, inactivity_timeout=10, status_check=True)
    testbase.assert_equal(result, (0, "done", ""))
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_interactive_command_inactivity_timeout_raises(ssh_backend):
    """
        MYT-039: a command that never returns to the prompt raises TimeoutError after inactivity_timeout.
    """
    chan = make_scripted_channel(ssh_backend, [(0, b"sleep 100\r\n")])
    raised = False
    start = time.time()
    try:
        ssh_execute_command_in_channel(chan, "sleep 100", read_timeout=0.2, inactivity_timeout=1, status_check=True)
    except TimeoutError:
        raised = True
    elapsed = time.time() - start
    testbase.assert_true(raised, "no TimeoutError for a command that never returned to the prompt")
    testbase.assert_true(elapsed < 3.0, "the inactivity timeout of 1s took %.1fs" % elapsed)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_exit_status_parsed_through_bracketed_paste_sequences(ssh_backend):
    """
        MYT-040: bash >= 5.1 on a vt100 pty wraps every command in bracketed paste mode switches.
    """
    chan = make_scripted_channel(ssh_backend, [(0, b"echo $?\r\n\x1b[?2004l\r0\r\n\x1b[?2004h" + INTERACTIVE_PROMPT_BYTES)])
    status = sshhelpers._get_exit_status_in_channel(chan, read_timeout=0.2, inactivity_timeout=10,
                                                    inactivity_interval=0.1, chunk_size=1024)
    testbase.assert_equal(status, 0)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_interactive_output_drops_bracketed_paste_sequences(ssh_backend):
    """
        MYT-040: the bracketed paste mode switches are not part of the command output.
    """
    chan = make_scripted_channel(ssh_backend, [(0, b"true\r\n\x1b[?2004l\r\x1b[?2004h" + INTERACTIVE_PROMPT_BYTES)])
    result = ssh_execute_command_in_channel(chan, "true", read_timeout=0.2, inactivity_timeout=10, status_check=True)
    testbase.assert_equal(result, (0, "", ""))
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_unparsable_exit_status_raises(ssh_backend):
    """
        MYT-039/MYT-040: an exit status that cannot be read is an error, not status 1.
    """
    chan = make_scripted_channel(ssh_backend, [(0, b"echo $?\r\nnot-a-number\r\n" + INTERACTIVE_PROMPT_BYTES)])
    raised = False
    try:
        sshhelpers._get_exit_status_in_channel(chan, read_timeout=0.2, inactivity_timeout=10,
                                               inactivity_interval=0.1, chunk_size=1024)
    except ProtocolError:
        raised = True
    testbase.assert_true(raised, "an unparsable exit status did not raise ProtocolError")
    return


def test_primitive_listing_with_fifo_and_socket_entries_parses():
    """
        MYT-344: FIFO, socket and other entry types do not make the listing raise.
    """
    listing = "\n".join([
        "total 8",
        "drwxr-xr-x  2 root root 4096 Dec  4 10:00 .",
        "drwxr-xr-x 20 root root 4096 Dec  4 10:00 ..",
        "prw-------  1 root root    0 Dec  4 10:00 initctl",
        "srw-rw-rw-  1 root root    0 Dec  4 10:00 docker.sock",
        "?rw-rw-rw-  1 root root    0 Dec  4 10:00 oddity",
        "-rw-r--r--  1 root root   12 Dec  4 10:00 utmp",
    ])
    entries = primitive_parse_directory_listing("/run", listing)
    testbase.assert_equal(sorted(entries.keys()), ["docker.sock", "initctl", "oddity", "utmp"])
    testbase.assert_equal(entries["initctl"]["type"], "fifo")
    testbase.assert_equal(entries["docker.sock"]["type"], "socket")
    testbase.assert_equal(entries["oddity"]["type"], "unknown")
    return


def test_redecode_output_selects_the_error_handler():
    """
        MYT-345: output decoded with 'surrogateescape' can be re-decoded with the handler the aspects select.
    """
    text = b"ok\xff\xfe".decode("utf-8", "surrogateescape")
    testbase.assert_equal(sshhelpers.redecode_output(text, "surrogateescape"), text)
    testbase.assert_equal(sshhelpers.redecode_output(text, "replace"), "ok��")
    testbase.assert_equal(text.encode("utf-8", "surrogateescape"), b"ok\xff\xfe")
    return


# ----------------------------------------------------------------------------------------------
# W10 (MYT-684, MYT-007): text for the standard input of an exec command.
# ----------------------------------------------------------------------------------------------
STDIN_SECRET = "s3cr3t pass;$(id)'\"\n"


def test_redacted_input_never_shows_its_content():
    redacted = sshhelpers.create_redacted_input(STDIN_SECRET)
    testbase.assert_equal(bytes(redacted), STDIN_SECRET.encode("utf-8"))
    testbase.assert_true("s3cr3t" not in repr(redacted), "repr shows the content: %r" % repr(redacted))
    testbase.assert_true("s3cr3t" not in str(redacted), "str shows the content")
    testbase.assert_true("s3cr3t" not in "{}|{!r}".format(redacted, redacted), "format shows the content")
    testbase.assert_equal(type(redacted[0:4]), bytes)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_writes_input_then_shuts_down_write(ssh_backend):
    channel = FakeExecChannel(max_send=3)
    client = make_fake_exec_client(ssh_backend, channel)
    status, stdout, _ = sshhelpers.ssh_execute_command(client, "cat", input=sshhelpers.create_redacted_input(STDIN_SECRET),
                                                       inactivity_timeout=5, inactivity_interval=0.01, chunk_size=4)
    testbase.assert_equal(status, 0)
    testbase.assert_equal(channel.command, "cat")
    testbase.assert_equal(bytes(channel.sent), STDIN_SECRET.encode("utf-8"))
    testbase.assert_equal(stdout, STDIN_SECRET)
    testbase.assert_equal(channel.write_shut, True)
    kinds = [event[0] for event in channel.events]
    testbase.assert_equal(kinds[0], "exec_command")
    testbase.assert_equal(kinds[-1], "shutdown_write")
    testbase.assert_equal(set(kinds[1:-1]), {"send"})
    testbase.assert_equal(channel.close_called, True)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_empty_input_sends_only_end_of_file(ssh_backend):
    channel = FakeExecChannel()
    status, stdout, _ = sshhelpers.ssh_execute_command(make_fake_exec_client(ssh_backend, channel), "cat", input=sshhelpers.create_redacted_input(""),
                                                       inactivity_timeout=5, inactivity_interval=0.01)
    testbase.assert_equal(status, 0)
    testbase.assert_equal(stdout, "")
    testbase.assert_equal([event[0] for event in channel.events], ["exec_command", "shutdown_write"])
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_does_not_send_to_a_closed_channel(ssh_backend):
    """
        A command that finished and closed its channel before reading its input does not make the send fail.
    """
    channel = FakeExecChannel(closed_before_input=True)
    status, _, _ = sshhelpers.ssh_execute_command(make_fake_exec_client(ssh_backend, channel), "true", input=sshhelpers.create_redacted_input(STDIN_SECRET),
                                                  inactivity_timeout=5, inactivity_interval=0.01)
    testbase.assert_equal(status, 0)
    testbase.assert_equal(len(channel.sent), 0)
    return


@testbase.parametrize("ssh_backend", SSH_TEST_BACKENDS)
def test_ssh_execute_command_without_input_does_not_shut_down_write(ssh_backend):
    channel = FakeExecChannel(closed_before_input=True)
    sshhelpers.ssh_execute_command(make_fake_exec_client(ssh_backend, channel), "true", inactivity_timeout=5, inactivity_interval=0.01)
    testbase.assert_equal(channel.write_shut, False)
    testbase.assert_equal(len(channel.sent), 0)
    return

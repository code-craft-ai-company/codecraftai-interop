
"""
    .. module:: sshhelpers
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: sshhelpers module.
    
    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Callable, Optional, Tuple

from ccai.xmodules.xlogging.enhancedloggers import getEnhancedLogger
import codecs
import os
import re
import shlex
import stat
import time

from ccai.errors.exceptions import CommandError, ProtocolError, UnExpectedSessionClosureError

from ccai.xmodules.xformatting import indent_lines, format_command_result

from ccai.interop.protocols.ssh.exceptions import SshTimeout
from ccai.interop.protocols.ssh.interfaces.isshchannel import ISshChannel
from ccai.interop.protocols.ssh.interfaces.isshclient import ISshClient
from ccai.interop.protocols.ssh.interfaces.isshsftpattributes import ISshSftpAttributes
from ccai.interop.protocols.ssh.interfaces.isshsftpclient import ISshSftpClient
from ccai.interop.protocols.ssh.sshbackend import ssh_backend_for
from ccai.interop.protocols.ssh.sshconst import (
    DEFAULT_SSH_TIMEOUT,
    DEFAULT_SSH_RETRY_INTERVAL,
    INTERACTIVE_PROMPT,
    INTERACTIVE_PROMPT_BYTES,
    REGEX_DIRECTORY_ENTRY
)

logger = getEnhancedLogger()

DEFAULT_OUTPUT_DECODE_ERRORS = "surrogateescape"

# The directory listing type characters of 'ls -l' and the entry type labels they map to.
LISTING_ENTRY_TYPES = {
    '-': "file",
    'd': "dir",
    'l': "link",
    'c': "char",
    'b': "block",
    'p': "fifo",
    's': "socket",
    'D': "door"
}

# Bash 5.1 and later switch bracketed paste mode on before every prompt and off after every
# command line on terminals that support it (paramiko's default pty TERM is 'vt100').  The
# sequences are terminal mode switches, not command output.
REGEX_BRACKETED_PASTE_TOGGLE = re.compile(rb"\x1b\[\?2004[hl]")

# CSI (ESC [ ... final byte) and OSC (ESC ] ... BEL or ESC \\) escape sequences.
REGEX_TERMINAL_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


class RedactedInput(bytes):
    """
        The bytes written to the standard input of a remote command, for content that may be a secret (a sudo
        password, a credentials file).  It behaves as :class:`bytes` for sending, but its ``repr`` and ``str``
        show only the length, so the content does not reach a log line, an exception message or the argument
        values that the enhanced traceback prints for each frame.
    """

    def __repr__(self) -> str:
        rtnval = "<RedactedInput: %d bytes>" % len(self)
        return rtnval

    def __str__(self) -> str:
        rtnval = self.__repr__()
        return rtnval


def create_redacted_input(stdin: str) -> RedactedInput:
    """
        Encodes the text to write to the standard input of a remote command as UTF-8, wrapped so that it is never
        shown by ``repr`` or ``str``.

        :param stdin: The text to write to the standard input of the command.

        :returns: The encoded text as :class:`RedactedInput`.
    """
    rtnval = RedactedInput(stdin.encode("utf-8"))
    return rtnval


def lookup_entry_type(pdir: str, ename: str, finfo: ISshSftpAttributes) -> str:
    """
        Determines the entry type labelto assign to a file entry based on the st_mode of the file information.

        :param pdir: The parent directory of the file, passed for logging purposes.
        :param ename: The entry name of the file in the directory listing.
        :param finfo: The file information as returned by lstat on the file entry.

        :returns: A label indicating the type of directory entry.
    """
    etype = None
    if stat.S_ISREG(finfo.st_mode):
        etype = "file"
    elif stat.S_ISDIR(finfo.st_mode):
        etype = "dir"
    elif stat.S_ISLNK(finfo.st_mode):
        etype = "link"
    elif stat.S_ISCHR(finfo.st_mode):
        etype = "char"
    elif stat.S_ISBLK(finfo.st_mode):
        etype = "block"
    else:
        logger.warning("Unknown entry type. pdir=%s, ename=%s" % (pdir, ename))
        etype = "unknown"

    return etype

def primitive_list_directory(ssh_client: ISshClient, directory: str) -> dict:
    """
        Uses a primitive method to create a list of the files and folders in a directory
        by running the 'ls -al' commands on the directory.  This is required if the SSH
        server does not support sftp.

        :param ssh_client: A connected client (:class:`ISshClient`)
                           to the remote server.
        :param directory: The remote directory to get a list catalog for.

        :returns: A dictionary with the information about the items in the target directory.
    """
    # Default to an empty dict (not None) so the '-> dict' contract holds even on a
    # permission-denied directory; callers iterate .values() unconditionally.
    entries = {}

    ls_cmd = "ls -al %s" % shlex.quote(directory)

    status, stdout, stderr = ssh_execute_command(ssh_client, ls_cmd)

    if status == 0:
        entries = primitive_parse_directory_listing(directory, stdout)
    else:
        # Allow permission denied errors
        if stderr.find("Permission denied") < 0:
            errmsg = "Error attempting to get a primitive directory listing.\n    CMD=%s\n    STDERR:\n%s" % (ls_cmd, stderr)
            raise Exception(errmsg)

    return entries

def primitive_list_tree(ssh_client: ISshClient, treeroot: str, max_depth: int=1) -> dict:
    """
        Uses a primitive method to create an information tree about the files and folders
        in a directory tree by running 'ls -al' commands on the directory tree.  This is
        required if the SSH server does not support sftp.

        :param ssh_client: A connected client (:class:`ISshClient`)
                           to the remote server.
        :param treeroot: The remote root directory to get a directory tree catalog for.
        :param max_depth: The maximum descent depth to go to when building the tree catalog.

        :returns: A dictionary with the information about the root directory and its children.
    """

    level_items = primitive_list_directory(ssh_client, treeroot)

    if max_depth > 1:
        if not treeroot.endswith("/"):
            treeroot = treeroot + "/"

        for nxtitem in level_items.values():
            nxtname = nxtitem["name"]
            if nxtitem["type"] == "dir":
                nxtroot = treeroot + nxtname
                nxtchildren = primitive_list_tree_recurse(ssh_client, nxtroot, max_depth - 1)
                nxtitem.update(nxtchildren)

    tree_info = {
        "name": treeroot,
        "items": level_items
    }

    return tree_info

def primitive_list_tree_recurse(ssh_client: ISshClient, targetdir: str, remaining: int) -> dict:
    """
        Method which is called recursively to list the items in a directory and to form a tree
        of information about the files under a room directory.  This method utilizes primitive
        shell commands in order to get directory information and is used when the SSH server on a
        device does not support FTP based access or file queries

        :param ssh_client: A connected client (:class:`ISshClient`) to use for running commands to discover the information
            about a directory.
        :param targetdir: The target directory of the local tree to scan.
        :param remaining: The remaining levels to descend

        :returns: A dictionary with the information about the target directory and its children.
    """

    level_items = primitive_list_directory(ssh_client, targetdir)

    if remaining > 1:
        if not targetdir.endswith("/"):
            targetdir = targetdir + "/"

        for nxtitem in level_items.values():
            nxtname = nxtitem["name"]
            if nxtitem["type"] == "dir":
                nxttarget = targetdir + nxtname
                nxtchildren = primitive_list_tree_recurse(ssh_client, nxttarget, remaining - 1)
                nxtitem.update(nxtchildren)

    children_info = {
        "items": level_items
    }

    return children_info

def primitive_parse_directory_listing(listing_dir:str, content: str) -> dict:
    """
        Method which is called parse the information associated with a directory listing.

        :param listing_dir: The directory path associated with the directory listing content being parsed.
        :param content: The directory listing content to be parsed.

        :returns: A dictionary with the directory entry items from a directory based on the directory listing content being parsed.
    """
    entries = {}

    listing_lines = content.splitlines(False)
    for nxtline in listing_lines:
        nxtline = nxtline.strip()

        mobj = REGEX_DIRECTORY_ENTRY.match(nxtline)
        if mobj is not None:
            mgroups = mobj.groups()

            name = mgroups[6]
            if name == "." or name == "..":
                continue

            perms = mgroups[0]

            perms_tc = perms[0]
            etype = None
            link_target = None
            if perms_tc in LISTING_ENTRY_TYPES:
                etype = LISTING_ENTRY_TYPES[perms_tc]
            else:
                logger.warning("Unknown directory listing entry type. dir=%s tc=%s name=%s" % (listing_dir, perms_tc, name))
                etype = "unknown"

            if etype == "link":
                # For symlinks, the name field contains "linkname -> target"
                # We need to find the last " -> " occurrence to properly separate them
                arrow_pos = name.rfind(" -> ")
                if arrow_pos != -1:
                    link_target = name[arrow_pos + 4:]  # +4 to skip " -> "
                    name = name[:arrow_pos]
                # If no arrow, keep the original name (shouldn't happen in normal ls output)

            dentry = {
                "name": name,
                "perms": perms,
                "type": etype,
                "owner": mgroups[2],
                "group": mgroups[3],
                "size": mgroups[4],
                "modified": mgroups[5]
            }

            # Add link target for symlinks
            if etype == "link" and link_target is not None:
                dentry["link_target"] = link_target

            entries[name] = dentry

    return entries

def primitive_directory_exists(ssh_client: ISshClient, remotedir: str) -> bool:
    """
        Checks to see if the specified directory exists.

        :param ssh_client: A connected client (:class:`ISshClient`) to run commands over.
        :param remotedir: The path of the remote directory to check for existence.

        :returns: A boolean indicating if the directory exists.
    """
    exists = False

    existscmd = 'test -d {0} && echo exists'.format(shlex.quote(remotedir))
    status, stdout, stderr = ssh_execute_command(ssh_client, existscmd)

    if status == 0:
        exists = stdout.strip() == 'exists'

    return exists

def primitive_file_exists(ssh_client: ISshClient, remotepath: str) -> bool:
    """
        Checks to see if the specified file exists.

        :param ssh_client: A connected client (:class:`ISshClient`) to run commands over.
        :param remotepath: The path of the remote file to check for existence.

        :returns: A boolean indicating if the file exists.
    """
    exists = False

    existscmd = 'test -f {0} && echo exists'.format(shlex.quote(remotepath))
    status, stdout, stderr = ssh_execute_command(ssh_client, existscmd)

    if status == 0:
        exists = stdout.strip() == 'exists'

    return exists

def primitive_file_pull(ssh_client: ISshClient, remotepath: str, localpath: str):
    """
        Pulls the contents of a file to a local path using a primitive 'cat' command.

        :param ssh_client: A connected client (:class:`ISshClient`) to run commands over.
        :param remotepath: The path to the file on the remote machine.
        :param localpath: The local path to a file to write the contents of the remote file too.
    """
    copycmd = "cat %s" % shlex.quote(remotepath)

    status, stdout, stderr = ssh_execute_command(ssh_client, copycmd, decode=False)

    if status != 0:
        stderr = stderr.decode()
        errmsg_lines = [
            "Error pulling file using command. cmd=%s" % copycmd,
            "STDERR:",
            indent_lines(stderr, 1)
        ]
        raise Exception(os.linesep.join(errmsg_lines))

    with open(localpath, 'wb') as lfile:
        lfile.write(stdout)

    return

def primitive_file_push(ssh_client: ISshClient, localpath: str, remotepath: str, read_size: int=1024):
    """
        Pushes the contents of a local file to a file on a remote machine at the path specified by remotepath.

        :param ssh_client: A connected client (:class:`ISshClient`) to run commands over.
        :param localpath: The local path to a file to read contents from.
        :param remotepath: The path to file on the remote machine to write the contents of the local file too.
        :param read_size: The chunk size to use for reading the local file and sending data.
    """
    cat_cmd = "cat > {}".format(shlex.quote(remotepath))

    # Read the entire file - ssh_execute_command handles transmission efficiently.  The content may hold
    # credentials, so it is wrapped to keep it out of reprs and failure reports.
    with open(localpath, "rb") as file:
        content = RedactedInput(file.read())

    status, stdout, stderr = ssh_execute_command(ssh_client, command=cat_cmd, chunk_size=read_size, input=content, decode=False)
    if status != 0:
        errmsg = "Error pushing file={} to remote path.".format(remotepath)
        fmt_errmsg = format_command_result(errmsg, cat_cmd, status, stdout.decode(), stderr.decode())
        raise CommandError(fmt_errmsg)

    return

def sftp_list_directory(sftp, directory, userlookup, grouplookup) -> dict:
    """
        Gets a listing of the directory entries of a remote directory.

        :param sftp: An SFTP client (:class:`ISshSftpClient`) that is connected to a remote machine.
        :param directory: The remote directory to get the directory listing for.
        :param userlookup: A callable function to lookup the user associated with a directory item by uid.
        :param grouplookup: A callable function to lookup the group associated with a directory item by gid.

        :returns: A dictionary with the information about the items in the target directory.
    """
    entries = {}

    try:
        sftp.chdir(directory)
        directory_items = sftp.listdir()

        for nname in directory_items:

            try:
                ninfo = sftp.lstat(nname)
                perms = ""
                dentry = {
                    "name": nname,
                    "perms": perms,
                    "type": lookup_entry_type(directory, nname, ninfo),
                    "owner": userlookup(ninfo.st_uid),
                    "group": grouplookup(ninfo.st_gid),
                    "size": ninfo.st_size,
                    "accessed": ninfo.st_atime,
                    "modified": ninfo.st_mtime
                }

                entries[nname] = dentry
            except PermissionError:
                logger.exception("Unable to perform lstat on remote directory item %r." % nname)
    except PermissionError:
        logger.exception("Unable to perform listdir on remote directory %r." % directory)

    return entries

def sftp_list_tree(sftp: ISshSftpClient, treeroot: str, userlookup: Callable[[int, Optional[bool]], str], grouplookup: Callable[[int, Optional[bool]], str], max_depth: int=1) -> dict:
    """
        Gets a tree of the directory entries of a remote directory.

        :param sftp: An SFTP client (:class:`ISshSftpClient`) that is connected to a remote machine.
        :param treeroot: The root directory to get the directory listing for.
        :param userlookup: A callable function to lookup the user associated with a directory item by uid.
        :param grouplookup: A callable function to lookup the group associated with a directory item by gid.
        :param max_depth: The maximum depth to create the directory tree.

        :returns: A dictionary with the information about the root directory and its children.
    """
    level_items = sftp_list_directory(sftp, treeroot, userlookup, grouplookup)

    if max_depth > 1:
        if not treeroot.endswith("/"):
            treeroot = treeroot + "/"

        for nxtitem in level_items.values():
            nxtname = nxtitem["name"]
            if nxtitem["type"] == "dir":
                nxtroot = treeroot + nxtname
                nxtchildren = sftp_list_tree_recurse(sftp, nxtroot, userlookup, grouplookup, max_depth - 1)
                nxtitem.update(nxtchildren)

    tree_info = {
        "name": treeroot,
        "items": level_items
    }

    return tree_info

def sftp_list_tree_recurse(sftp: ISshSftpClient, targetdir: str, userlookup: Callable[[int, Optional[bool]], str], grouplookup: Callable[[int, Optional[bool]], str], remaining: int) -> dict:
    """
        Gets a listing of the directory passed and then recursively calls itself to create sub directory listings up to the remaining depth.

        :param sftp: An SFTP client (:class:`ISshSftpClient`) that is connected to a remote machine.
        :param targetdir: The target directory to get the directory tree listing for.
        :param userlookup: A callable function to lookup the user associated with a directory item by uid.
        :param grouplookup: A callable function to lookup the group associated with a directory item by gid.
        :param remaining: The depth remaining to create the directory tree.

        :returns: A dictionary with the information about the target directory and its children.
    """
    level_items = sftp_list_directory(sftp, targetdir, userlookup, grouplookup)

    if remaining > 1:
        if not targetdir.endswith("/"):
            targetdir = targetdir + "/"

        for nxtitem in level_items.values():
            nxtname = nxtitem["name"]
            if nxtitem["type"] == "dir":
                nxtroot = targetdir + nxtname
                nxtchildren = sftp_list_tree_recurse(sftp, nxtroot, userlookup, grouplookup, remaining - 1)
                nxtitem.update(nxtchildren)

    children_info = {
        "items": level_items
    }

    return children_info

def ssh_execute_command(ssh_client: ISshClient, command: str, pty_params=None,
                        inactivity_timeout: float=DEFAULT_SSH_TIMEOUT, inactivity_interval: float=DEFAULT_SSH_RETRY_INTERVAL,
                        chunk_size: int=1024, input: Optional[str]=None, decode=True,
                        decode_errors: str=DEFAULT_OUTPUT_DECODE_ERRORS,
                        on_output: Optional[Callable[[str], None]]=None,
                        on_error: Optional[Callable[[str], None]]=None) -> Tuple[int, str, str]:
    """
        Runs a command on a remote server using the specified ssh_client.  We implement our own version of ssh_execute_command
        in order to have better control over the timeouts and to make sure all the checks are sequenced properly in order
        to prevent SSH lockups.

        :param ssh_client: The connected client (:class:`ISshClient`) to utilize when running the command.
        :param command: The commandline to run.
        :param inactivity_timeout: The timeout for the channel for the ssh transaction.
        :param inactivity_interval: The retry interval to wait for the channel to have data ready.
        :param chunk_size: The size of the chunks that are read during receive operations
        :param input: Optional data to send to the standard input of the command.  The write side of the channel
                      is shut down after it has been sent, so the command sees end-of-file.  Pass secret content
                      as :class:`RedactedInput` (see :func:`create_redacted_input`) so it is never shown.
        :param decode: If ``True`` the output is decoded to text, otherwise the raw bytes are returned.
        :param decode_errors: The error handler used to decode output that is not valid UTF-8.
        :param on_output: Optional callable that receives the standard output as text, chunk by chunk, as it
                          arrives (decoded incrementally with ``decode_errors``, so a character split between two
                          reads is delivered whole).  The returned output is complete either way.
        :param on_error: The same for the standard error output.

        :returns: A tuple with the command result code, the standard output and the standard error output.
    """
    status = None
    stdout_buffer = bytearray()
    stderr_buffer = bytearray()

    stdout_stream = _OutputStream(on_output, decode_errors)
    stderr_stream = _OutputStream(on_error, decode_errors)

    start_time = time.time()
    end_time = start_time + inactivity_timeout

    channel = ssh_client.get_transport().open_session(timeout=inactivity_timeout)

    try:
        if pty_params is not None:
            channel.get_pty(**pty_params)

        channel.exec_command(command)

        input_length = 0
        if input is not None:
            if isinstance(input, str):
                input = input.encode()
            input_length = len(input)
        input_pos = 0
        input_shutdown = False

        while True:
            # Grab exit status ready and the end of the output streams before checking to see if stdout_ready
            # or stderr_ready are True, so no data that arrived before the EOF can be missed this round.
            exit_status_ready = channel.exit_status_ready()
            output_ended = channel.eof_received or channel.closed
            stdout_ready = channel.recv_ready()
            stderr_ready = channel.recv_stderr_ready()

            # If stdout_ready or stderr_ready are true, we read this round
            if stdout_ready or stderr_ready:
                if stdout_ready:
                    rcv_data = channel.recv(chunk_size)
                    stdout_buffer.extend(rcv_data)
                    stdout_stream.feed(rcv_data)
                if stderr_ready:
                    rcv_data = channel.recv_stderr(chunk_size)
                    stderr_buffer.extend(rcv_data)
                    stderr_stream.feed(rcv_data)

                # We only want to timeout if there is inactivity
                start_time = time.time()
                end_time = start_time + inactivity_timeout

            # If there is data left to send and the send channel is ready
            # for input, send a chunk from the input buffer.  Once the remote end has closed the
            # channel (the command finished without reading all of its input) nothing more is sent.
            elif input_length > 0 and input_pos < input_length and not channel.closed and channel.send_ready():

                send_size = chunk_size
                avail_length = input_length - input_pos
                if avail_length < chunk_size:
                    send_size = avail_length

                send_chunk = input[input_pos: input_pos + send_size]
                sent_size = channel.send(send_chunk)

                input_pos = input_pos + sent_size

            # If we have written everything there is to write, and writting to the
            # channel has not been shutdown, then shutdown writing.
            elif input is not None and not input_shutdown and input_pos >= input_length:
                channel.shutdown_write()
                input_shutdown = True

            # If we did not read any data this round, our exit status was ready and the remote end has sent
            # its EOF, its time to exit.  The exit status can arrive before the trailing output (OpenSSH sends
            # it as soon as the child is reaped while stdout may still be queued behind the channel window),
            # so the exit status alone does not mean the output is complete.
            elif exit_status_ready and output_ended:
                status = channel.recv_exit_status()
                stdout_stream.finish()
                stderr_stream.finish()
                break
            # We didn't have any data to read and our exit status was not ready, go to sleep for interval
            else:
                now_time = time.time()
                if now_time > end_time:
                    diff_time = now_time - start_time
                    peername = ssh_client.get_transport().sock.getpeername()
                    err_msg = "Timeout while executing SSH command.\n  peer=%r  command=%s\n  start=%r end=%r now=%r diff=%r" % (
                        peername, command, start_time, end_time, now_time, diff_time)
                    raise TimeoutError(err_msg)

                # If we did not timeout, go to sleep for the interval before we make another attempt to read
                time.sleep(inactivity_interval)

            # End while True

    finally:
        # Always close the channel to prevent resource leaks
        try:
            channel.close()
        except Exception:
            pass  # Ignore errors when closing the channel

    stdout = stdout_buffer
    if decode:
        stdout = stdout_buffer.decode("utf-8", decode_errors)
    del stdout_buffer

    stderr = stderr_buffer
    if decode:
        stderr = stderr_buffer.decode("utf-8", decode_errors)
    del stderr_buffer

    return status, stdout, stderr

def redecode_output(text: str, decode_errors: str) -> str:
    """
        Re-applies a decode error handler to text that was decoded with the default
        'surrogateescape' handler.  The conversion is lossless because 'surrogateescape' keeps
        every undecodable byte.

        :param text: Text decoded from UTF-8 with the 'surrogateescape' error handler.
        :param decode_errors: The error handler to apply ('surrogateescape', 'replace', 'strict', ...).

        :returns: The text as it would have been decoded with ``decode_errors``.
    """
    rtnval = text
    if text is not None and decode_errors != DEFAULT_OUTPUT_DECODE_ERRORS:
        rtnval = text.encode("utf-8", DEFAULT_OUTPUT_DECODE_ERRORS).decode("utf-8", decode_errors)
    return rtnval

class _OutputStream:
    """
        Hands the output of a command to a callable as text while it arrives.  An incremental UTF-8
        decoder keeps the bytes of a character that is split between two reads until it is complete.
    """

    def __init__(self, callback: Optional[Callable[[str], None]], decode_errors: str):
        self._callback = callback
        self._decoder = None
        if callback is not None:
            self._decoder = codecs.getincrementaldecoder("utf-8")(errors=decode_errors)
        return

    def feed(self, data: bytes):
        """
            Decodes ``data`` and passes the complete characters to the callable.
        """
        if self._callback is not None and len(data) > 0:
            text = self._decoder.decode(bytes(data))
            if len(text) > 0:
                self._callback(text)
        return

    def finish(self):
        """
            Passes on whatever is left once the output has ended (an incomplete character, decoded with
            the error handler).
        """
        if self._callback is not None:
            text = self._decoder.decode(b"", final=True)
            if len(text) > 0:
                self._callback(text)
        return

def _drain_channel_stderr(ssh_channel: ISshChannel, stderr_buffer: bytearray, chunk_size: int):
    """
        Moves whatever is buffered on the stderr pipe of an interactive channel into ``stderr_buffer``
        without waiting.  A pty channel merges stderr into stdout, so its stderr pipe stays empty and
        must never be waited on.

        :param ssh_channel: The interactive channel (:class:`ISshChannel`).
        :param stderr_buffer: The buffer to extend with the stderr data.
        :param chunk_size: The size of the chunks to read.
    """
    while True:
        try:
            rcv_data = ssh_backend_for(ssh_channel).read_channel_stderr_nowait(ssh_channel, chunk_size)
        except SshTimeout:
            # Nothing buffered right now.
            break
        if len(rcv_data) == 0:
            # Nothing buffered right now, or the pipe is closed and empty.
            break
        stderr_buffer.extend(rcv_data)

    return

def _ssh_execute_command_in_channel_imp(ssh_channel: ISshChannel, command: str, read_timeout: float=2, inactivity_timeout: float=DEFAULT_SSH_TIMEOUT, inactivity_interval: float=DEFAULT_SSH_RETRY_INTERVAL, chunk_size: int=1024) -> Tuple[bytearray, bytearray]:
    """
        Core implementation that executes a command in a channel and returns raw output buffers.
        
        :param ssh_channel: The interactive channel (:class:`ISshChannel`) to utilize when running the command.
        :param command: The commandline to run.
        :param read_timeout: The longest single wait on the channel pipe.
        :param inactivity_timeout: The time in seconds without any output after which a :class:`TimeoutError` is raised.
        :param inactivity_interval: Unused, kept for signature compatibility.
        :param chunk_size: The size of the chunks that are read during receive operations

        :returns: A tuple with stdout_buffer and stderr_buffer as bytearrays.
    """
    stdout_buffer = bytearray()
    stderr_buffer = bytearray()

    ssh_channel.sendall(command + "\n")

    # The command has completed when the output ends with the interactive prompt.  'read_timeout' only
    # bounds a single wait on the pipe; the command may stay silent for as long as 'inactivity_timeout'
    # allows, and every byte received restarts the inactivity window.
    backend = ssh_backend_for(ssh_channel)
    last_activity = time.time()
    while True:
        rcv_data = None
        try:
            rcv_data = backend.read_channel(ssh_channel, chunk_size, read_timeout)
        except SshTimeout:
            # Nothing arrived within read_timeout, check the inactivity window below.
            rcv_data = None

        if rcv_data is not None:
            if len(rcv_data) == 0:
                errmsg = "The interactive SSH channel was closed while running command={}".format(command)
                raise UnExpectedSessionClosureError(errmsg)

            stdout_buffer.extend(rcv_data)
            last_activity = time.time()

        _drain_channel_stderr(ssh_channel, stderr_buffer, chunk_size)

        if stdout_buffer.endswith(INTERACTIVE_PROMPT_BYTES):
            break

        now_time = time.time()
        if now_time - last_activity > inactivity_timeout:
            errmsg = "Timeout while running command={}, no output for {} seconds.".format(command, inactivity_timeout)
            raise TimeoutError(errmsg)

    return stdout_buffer, stderr_buffer

def _process_channel_output(command: str, stdout_buffer: bytearray, stderr_buffer: bytearray,
                            decode_errors: str=DEFAULT_OUTPUT_DECODE_ERRORS) -> Tuple[str, str]:
    """
        Processes the stdout and stderr buffers from a channel command execution, validating that
        the command was echoed and terminated with the interactive prompt, then returning trimmed output.
        Bracketed paste mode switches sent by the shell around each command line are removed.

        :param command: The command that was run.
        :param stdout_buffer: The raw output of the channel.
        :param stderr_buffer: The raw error output of the channel.
        :param decode_errors: The error handler used to decode output that is not valid UTF-8.

        :returns: A tuple with the trimmed standard output and the standard error output.
    """
    stdout_raw = REGEX_BRACKETED_PASTE_TOGGLE.sub(b"", bytes(stdout_buffer))
    stdout = stdout_raw.decode("utf-8", decode_errors)
    if not stdout.startswith(command):
        errmsg = "The first line should have been an echo of our command."
        raise Exception(errmsg)

    if not stdout.endswith(INTERACTIVE_PROMPT):
        errmsg = "The output should have ended with the interactive prompt."
        raise Exception(errmsg)

    stdout = stdout[len(command):-len(INTERACTIVE_PROMPT)].strip()
    stderr = bytes(stderr_buffer).decode("utf-8", decode_errors)

    return stdout, stderr


def _get_exit_status_in_channel(ssh_channel: ISshChannel, *, read_timeout: float, inactivity_timeout: float, inactivity_interval: float, chunk_size: int) -> int:
    """
        Executes ``echo $?`` in the provided channel and parses the resulting exit status without
        re-entering :func:`ssh_execute_command_in_channel`, avoiding recursion concerns.
    """
    status_stdout_buffer, status_stderr_buffer = _ssh_execute_command_in_channel_imp(
        ssh_channel, "echo $?", read_timeout, inactivity_timeout, inactivity_interval, chunk_size
    )

    status_stdout, _ = _process_channel_output("echo $?", status_stdout_buffer, status_stderr_buffer)

    # Remove any remaining terminal escape sequences and carriage returns; the status is the last
    # non-empty line of the reply.
    status_text = REGEX_TERMINAL_ESCAPE.sub("", status_stdout).replace("\r", "\n")
    status_lines = [line.strip() for line in status_text.split("\n") if len(line.strip()) > 0]

    if len(status_lines) == 0 or not status_lines[-1].isdigit():
        errmsg = "Unable to parse the exit status from the reply to 'echo $?': {!r}".format(status_stdout)
        raise ProtocolError(errmsg)

    status = int(status_lines[-1])

    return status


def ssh_execute_command_in_channel(ssh_channel: ISshChannel, command: str, read_timeout: float=2, inactivity_timeout: float=DEFAULT_SSH_TIMEOUT, inactivity_interval: float=DEFAULT_SSH_RETRY_INTERVAL, chunk_size: int=1024, status_check=False) -> Tuple[int, str, str]:
    """
        Runs a command on a remote server using the specified ssh_channel.  We implement our own version of ssh_execute_command
        in order to have better control over the timeouts and to make sure all the checks are sequenced properly in order
        to prevent SSH lockups.

        :param ssh_channel: The interactive channel (:class:`ISshChannel`) to utilize when running the command.
        :param command: The commandline to run.
        :param read_timeout: The longest single wait on the channel pipe; a command may stay silent for up to
                             ``inactivity_timeout`` seconds.
        :param inactivity_timeout: The timeout for the channel for the ssh transaction.
        :param inactivity_interval: The retry interval to wait for the channel to have data ready.
        :param chunk_size: The size of the chunks that are read during receive operations
        :param status_check: If True, skip getting exit status (used internally)

        :returns: A tuple with the command result code, the standard output and the standard error output.
    """
    # Execute the main command
    stdout_buffer, stderr_buffer = _ssh_execute_command_in_channel_imp(
        ssh_channel, command, read_timeout, inactivity_timeout, inactivity_interval, chunk_size
    )

    status = 0  # Default to success
    if not status_check:
        # Get exit status by running echo $? immediately after the command.  A failure to read the
        # status propagates: it must not be reported as a command that ran and failed.
        status = _get_exit_status_in_channel(
            ssh_channel,
            read_timeout=read_timeout,
            inactivity_timeout=inactivity_timeout,
            inactivity_interval=inactivity_interval,
            chunk_size=chunk_size
        )

    stdout, stderr = _process_channel_output(command, stdout_buffer, stderr_buffer)

    return status, stdout, stderr

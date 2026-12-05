"""
    .. module:: tailscaleclient
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the :class:`TailscaleClient` host-side
                   client which drives the local ``tailscale`` CLI through an
                   injected :class:`ICommandRunner`.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


import logging
import os
import posixpath
from typing import Dict, List, Optional

from ccai.interfaces.icommandrunner import ICommandRunner, RunResult
from ccai.interfaces.ifileoperator import IFileOperator
from ccai.interfaces.ivpnclient import VPNStatus

from ccai.interop.vpn.aspectsvpnclient import (
    AspectsVPNClient, DEFAULT_VPN_CLIENT_ASPECTS
)
from ccai.interop.vpn.tailscale.exceptions import (
    VPNBringDownError, VPNBringUpError
)
from ccai.interop.vpn.tailscale.statusparser import (
    StatusParser, PROVIDER_TAILSCALE
)


TAILSCALE_BINARY = "tailscale"

# The private auth key file route of 'bring_up' (MYT-682). It is POSIX-only:
# the file operator is asked for POSIX_SHELL_PATH to decide whether the host
# offers it, 'mktemp -d' creates a directory only its owner can enter (no
# permissions for group or others, whatever the umask is) and the key file is
# written inside it.
POSIX_SHELL_PATH = "/bin/sh"
MKTEMP_BINARY = "mktemp"
RMDIR_BINARY = "rmdir"
AUTH_KEY_FILE_NAME = "authkey"
AUTH_KEY_FILE_PREFIX = "file:"


class TailscaleClient:
    """
        :class:`TailscaleClient` is the canonical host-side client for a
        Tailscale-joined node. It implements the
        :class:`ccai.interfaces.ivpnclient.IVPNClient` protocol and drives
        the local ``tailscale`` CLI through an injected
        :class:`ICommandRunner`.

        The class never talks to ``api.tailscale.com`` directly; that surface
        belongs to :class:`TailscaleControlPlane`. Behaviour-modifying
        parameters ride on :class:`AspectsVPNClient`; no decorator-based
        retries or timeouts are used.
    """

    def __init__(self, *, command_runner: ICommandRunner,
                 file_operator: Optional[IFileOperator] = None,
                 aspects: AspectsVPNClient = DEFAULT_VPN_CLIENT_ASPECTS):
        """
            Initialize a Tailscale client bound to an injected command runner.

            :param command_runner: Command runner used to invoke
                ``tailscale`` subcommands. The runner can be a local runner or
                an SSH runner with no code differences.
            :param file_operator: Optional file operator. When supplied,
                :meth:`bring_up` keeps the auth key off the command line by
                handing it to ``tailscale up`` through a private file (see
                :meth:`bring_up`). It must operate on the same host, and as
                the same account, as ``command_runner``. When omitted, the
                auth key is passed on the command line.
            :param aspects: Default aspects applied when a call omits an
                explicit ``aspects`` argument.

            :returns: ``None``.
        """
        self._command_runner = command_runner
        self._file_operator = file_operator
        self._aspects = aspects
        self._logger = logging.getLogger(__name__)
        self._parser = StatusParser()
        self._last_status: Optional[VPNStatus] = None
        return

    @property
    def aspects(self) -> AspectsVPNClient:
        """
            Default aspects for this client.

            :returns: The :class:`AspectsVPNClient` instance supplied at
                construction time.
        """
        rtnval = self._aspects
        return rtnval

    def bring_up(self, *, authkey: str, hostname: Optional[str] = None,
                 advertise_tags: Optional[List[str]] = None,
                 aspects: AspectsVPNClient = DEFAULT_VPN_CLIENT_ASPECTS) -> VPNStatus:
        """
            Bring the local ``tailscaled`` daemon up and join the tailnet.

            How the auth key reaches ``tailscale up`` depends on whether the
            client was constructed with a file operator:

            * Without a file operator the key is passed on the command line
              as ``--authkey=<key>``. It is then visible in the process list
              of the host (``ps``, ``/proc/<pid>/cmdline``) for as long as
              the command runs, and to anything that records the argv the
              command runner is given.
            * With a file operator the key is passed as
              ``--auth-key=file:<path>``. The command runner creates a
              directory with ``mktemp -d``, which only its owner can enter,
              the file operator writes the key to a file inside it, and the
              file and the directory are removed after ``tailscale up``
              returns or raises. This route needs a POSIX host and a
              ``tailscale`` whose ``--auth-key`` flag accepts the ``file:``
              form. Where the file operator finds no ``/bin/sh`` (a Windows
              host) or ``mktemp -d`` does not return a directory, the key is
              passed on the command line as described above.

            :param authkey: A Tailscale auth key. Must be non-empty.
            :param hostname: Hostname to register with the control plane, or
                ``None`` to defer to the daemon default.
            :param advertise_tags: Tags to advertise, or ``None``/empty to
                omit the flag.
            :param aspects: Behaviour control for the call.

            :returns: A :class:`VPNStatus` reflecting the post-bring-up state.

            :raises: :class:`VPNBringUpError` when ``tailscale up`` exits
                non-zero.
        """
        if authkey is None:
            raise ValueError("'authkey' must be a non-empty string.")
        if len(authkey) == 0:
            raise ValueError("'authkey' must be a non-empty string.")

        if aspects.dry_run:
            rtnval = self._dry_run_status()
            self._last_status = rtnval
            return rtnval

        authkey_file: Optional[str] = None
        if self._file_operator is not None:
            authkey_file = self._create_authkey_file_path(aspects=aspects)

        if authkey_file is None:
            argv = self._compose_up_argv(authkey=authkey,
                                         hostname=hostname,
                                         advertise_tags=advertise_tags)

            run_result = self._command_runner.run(argv,
                                                  elevated=aspects.elevated,
                                                  timeout=aspects.command_timeout_seconds)
        else:
            argv = self._compose_up_argv(authkey=authkey,
                                         hostname=hostname,
                                         advertise_tags=advertise_tags,
                                         authkey_file=authkey_file)

            # No 'except' here: the 'finally' only removes the key file, every
            # exception still reaches the caller.
            try:
                self._file_operator.write_text(authkey_file, authkey)

                run_result = self._command_runner.run(argv,
                                                      elevated=aspects.elevated,
                                                      timeout=aspects.command_timeout_seconds)
            finally:
                self._remove_authkey_file(authkey_file=authkey_file, aspects=aspects)

        if run_result.exit_code != 0:
            err_msg_lines = ["'tailscale up' returned a non-zero exit code."]
            err_msg_lines.append("EXIT_CODE: {}".format(run_result.exit_code))
            err_msg_lines.append("STDERR:")
            err_msg_lines.append(run_result.stderr)
            err_msg = os.linesep.join(err_msg_lines)
            raise VPNBringUpError(err_msg,
                                  exit_code=run_result.exit_code,
                                  stderr=run_result.stderr)

        rtnval = self.status(aspects=aspects)
        return rtnval

    def bring_down(self, *, aspects: AspectsVPNClient = DEFAULT_VPN_CLIENT_ASPECTS) -> None:
        """
            Bring the local ``tailscaled`` daemon down.

            :param aspects: Behaviour control for the call.

            :returns: ``None``.

            :raises: :class:`VPNBringDownError` when ``tailscale down`` exits
                non-zero.
        """
        if aspects.dry_run:
            return

        argv = [TAILSCALE_BINARY, "down"]
        run_result = self._command_runner.run(argv,
                                              elevated=aspects.elevated,
                                              timeout=aspects.command_timeout_seconds)

        if run_result.exit_code != 0:
            err_msg_lines = ["'tailscale down' returned a non-zero exit code."]
            err_msg_lines.append("EXIT_CODE: {}".format(run_result.exit_code))
            err_msg_lines.append("STDERR:")
            err_msg_lines.append(run_result.stderr)
            err_msg = os.linesep.join(err_msg_lines)
            raise VPNBringDownError(err_msg,
                                    exit_code=run_result.exit_code,
                                    stderr=run_result.stderr)

        self._last_status = None
        return

    def status(self, *, aspects: AspectsVPNClient = DEFAULT_VPN_CLIENT_ASPECTS) -> VPNStatus:
        """
            Query the local daemon for its current status.

            :param aspects: Behaviour control for the call.

            :returns: A :class:`VPNStatus` snapshot.

            :raises: :class:`VPNStatusError` when the JSON body cannot be
                parsed.
        """
        if aspects.dry_run:
            rtnval = self._dry_run_status()
            self._last_status = rtnval
            return rtnval

        argv = [TAILSCALE_BINARY, "status", "--json"]
        run_result: RunResult = self._command_runner.run(argv,
                                                         elevated=False,
                                                         timeout=aspects.command_timeout_seconds)

        rtnval = self._parser.parse_status(stdout=run_result.stdout,
                                           stderr=run_result.stderr,
                                           exit_code=run_result.exit_code)
        self._last_status = rtnval
        return rtnval

    def self_address(self) -> Optional[str]:
        """
            Return the local overlay address, refreshing the cached status
            with default aspects when no cached snapshot is present.

            :returns: An overlay address string, or ``None`` when none is
                assigned.
        """
        if self._last_status is None:
            self.status(aspects=self._aspects)

        if self._last_status is None:
            rtnval: Optional[str] = None
            return rtnval

        rtnval = self._last_status.self_address
        return rtnval

    def peer_addresses(self) -> Dict[str, str]:
        """
            Return a mapping of peer short hostname to overlay IP from the
            latest ``tailscale status --json`` payload.

            :returns: A mapping of peer hostname to overlay IP. An empty dict
                is returned when no peers are present.
        """
        argv = [TAILSCALE_BINARY, "status", "--json"]
        run_result: RunResult = self._command_runner.run(argv,
                                                         elevated=False,
                                                         timeout=self._aspects.command_timeout_seconds)

        if run_result.exit_code != 0:
            rtnval: Dict[str, str] = {}
            return rtnval

        rtnval = self._parser.parse_peers(stdout=run_result.stdout)
        return rtnval

    def _compose_up_argv(self, *, authkey: str, hostname: Optional[str],
                         advertise_tags: Optional[List[str]],
                         authkey_file: Optional[str] = None) -> List[str]:
        """
            Compose the ``tailscale up`` argv list for the supplied flag set.

            :param authkey: The auth key to embed in the ``--authkey`` flag.
                Not embedded when ``authkey_file`` is supplied.
            :param hostname: Optional hostname flag value.
            :param advertise_tags: Optional advertise-tag list.
            :param authkey_file: Path of a file that holds the auth key, or
                ``None``. When supplied the argv carries
                ``--auth-key=file:<path>`` in place of the key itself.

            :returns: The fully composed argv list ready for the command
                runner.
        """
        if authkey_file is None:
            argv: List[str] = [TAILSCALE_BINARY, "up", "--authkey={}".format(authkey)]
        else:
            argv = [TAILSCALE_BINARY, "up",
                    "--auth-key={}{}".format(AUTH_KEY_FILE_PREFIX, authkey_file)]

        if hostname is not None:
            argv.append("--hostname={}".format(hostname))

        if advertise_tags is not None and len(advertise_tags) > 0:
            tag_csv = ",".join(advertise_tags)
            argv.append("--advertise-tags={}".format(tag_csv))

        return argv

    def _create_authkey_file_path(self, *, aspects: AspectsVPNClient) -> Optional[str]:
        """
            Create a directory that only its owner can enter on the host the
            command runner drives, and return the path of the auth key file
            to write inside it.

            The directory comes from ``mktemp -d``, which creates it with
            no permissions for group or others whatever the umask is, so the
            key file is out of reach of other accounts from the moment it is
            created, however the file operator creates or replaces it and
            whatever mode it gives the file. ``mktemp`` is run without
            elevation so the file operator can write into the directory
            without elevation; an elevated ``tailscale up`` can still read
            the file.

            No exception is handled here. A host is taken to be without this
            route when the file operator reports no ``/bin/sh`` or when
            ``mktemp -d`` does not exit with 0 and print one absolute path.

            :param aspects: Behaviour control for the call.

            :returns: The path of the auth key file to write, or ``None``
                when the route is not available and the key has to be passed
                on the command line.
        """
        rtnval: Optional[str] = None

        if self._file_operator.exists(POSIX_SHELL_PATH):
            run_result = self._command_runner.run([MKTEMP_BINARY, "-d"],
                                                  elevated=False,
                                                  timeout=aspects.command_timeout_seconds)

            if run_result.exit_code == 0 and run_result.stdout is not None:
                private_dir = run_result.stdout.strip()
                if private_dir.startswith("/") and len(private_dir.splitlines()) == 1:
                    rtnval = posixpath.join(private_dir, AUTH_KEY_FILE_NAME)

        if rtnval is None:
            self._logger.info("No private auth key file could be created on this host; "
                              "the auth key is passed to 'tailscale up' on the command line.")

        return rtnval

    def _remove_authkey_file(self, *, authkey_file: str, aspects: AspectsVPNClient) -> None:
        """
            Remove the auth key file and the private directory created for it
            by :meth:`_create_authkey_file_path`.

            :param authkey_file: The path :meth:`_create_authkey_file_path`
                returned.
            :param aspects: Behaviour control for the call.

            :returns: ``None``.
        """
        if self._file_operator.exists(authkey_file):
            self._file_operator.delete(authkey_file)

        private_dir = posixpath.dirname(authkey_file)
        run_result = self._command_runner.run([RMDIR_BINARY, private_dir],
                                              elevated=False,
                                              timeout=aspects.command_timeout_seconds)

        if run_result.exit_code != 0:
            self._logger.warning("The private auth key directory %r could not be removed (exit code %r).",
                                 private_dir, run_result.exit_code)

        return

    def _dry_run_status(self) -> VPNStatus:
        """
            Build the sentinel :class:`VPNStatus` returned for dry-run calls.

            :returns: A :class:`VPNStatus` with ``connected=False`` and the
                backend state set to the ``dry-run`` sentinel.
        """
        rtnval = VPNStatus(connected=False,
                           backend_state="dry-run",
                           self_address=None,
                           hostname=None,
                           tags=[],
                           provider=PROVIDER_TAILSCALE)
        return rtnval

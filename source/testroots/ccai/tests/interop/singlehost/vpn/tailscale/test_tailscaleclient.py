"""
Tests for :class:`TailscaleClient` covering bring_up/down, status parsing,
peer enumeration, and aspect-driven elevation/dry-run.
"""

import pathlib
from typing import Dict, List, Optional

from ccai.testbase.properties import given
from ccai.testbase.properties import strategies as st

from ccai.interfaces.icommandrunner import RunResult
from ccai.interfaces.ivpnclient import IVPNClient, VPNStatus

from ccai.interop.vpn.aspectsvpnclient import AspectsVPNClient
from ccai.interop.vpn.tailscale.exceptions import (
    VPNBringDownError, VPNBringUpError, VPNStatusError
)
from ccai.interop.vpn.tailscale.tailscaleclient import TailscaleClient
from ccai import testbase


FIXTURES_DIR = pathlib.Path(__file__).parent / "fixtures"


class RecorderRunner:
    """Records each invocation and returns a configured RunResult."""

    def __init__(self):
        self.calls: List[Dict] = []
        self.next_result = RunResult(exit_code=0, stdout="", stderr="")

    def run(self, args, *, elevated: bool = False, cwd: Optional[str] = None,
            env: Optional[Dict] = None, stdin: Optional[str] = None,
            timeout: Optional[float] = None, on_output=None, on_error=None,
            capture_output: bool = True) -> RunResult:
        call_record = {
            "args": list(args),
            "elevated": elevated,
            "timeout": timeout,
        }
        self.calls.append(call_record)
        return self.next_result


def _load_fixture(name: str) -> str:
    path = FIXTURES_DIR / name
    rtnval = path.read_text(encoding="utf-8")
    return rtnval


def _ts_argv_match(call_args: List[str], expected_first: List[str]) -> bool:
    if len(call_args) < len(expected_first):
        return False
    return call_args[: len(expected_first)] == expected_first


def test_isinstance_ivpnclient():
    runner = RecorderRunner()
    client = TailscaleClient(command_runner=runner)
    assert isinstance(client, IVPNClient) is True
    return


def test_bring_up_composes_argv_with_all_flags():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)

    client.bring_up(authkey="tskey-AUTH", hostname="lab-01",
                    advertise_tags=["tag:lab", "tag:test"])

    up_call = runner.calls[0]
    assert up_call["args"] == [
        "tailscale", "up",
        "--authkey=tskey-AUTH",
        "--hostname=lab-01",
        "--advertise-tags=tag:lab,tag:test",
    ]
    return


def test_bring_up_omits_hostname_when_none():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    client.bring_up(authkey="tskey-AUTH", hostname=None, advertise_tags=["tag:lab"])
    up_args = runner.calls[0]["args"]
    assert "--hostname" not in " ".join(up_args)
    assert any(a.startswith("--advertise-tags=") for a in up_args)
    return


def test_bring_up_omits_tags_when_empty():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    client.bring_up(authkey="tskey-AUTH", hostname="h", advertise_tags=[])
    up_args = runner.calls[0]["args"]
    assert not any(a.startswith("--advertise-tags") for a in up_args)
    return


def test_bring_up_dry_run_does_not_invoke_runner():
    runner = RecorderRunner()
    client = TailscaleClient(command_runner=runner)
    aspects = AspectsVPNClient(dry_run=True)
    result = client.bring_up(authkey="tskey-AUTH", aspects=aspects)
    assert len(runner.calls) == 0
    assert result.connected is False
    assert result.backend_state == "dry-run"
    return


def test_bring_up_non_zero_raises_vpnbringuperror():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=1, stdout="", stderr="auth rejected")
    client = TailscaleClient(command_runner=runner)
    with testbase.raises(VPNBringUpError) as excinfo:
        client.bring_up(authkey="tskey-AUTH")
    assert excinfo.value.exit_code == 1
    assert "auth rejected" in excinfo.value.stderr
    return


def test_bring_down_invokes_tailscale_down():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout="", stderr="")
    client = TailscaleClient(command_runner=runner)
    client.bring_down()
    assert runner.calls[0]["args"] == ["tailscale", "down"]
    return


def test_bring_down_non_zero_raises():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=2, stdout="", stderr="not running")
    client = TailscaleClient(command_runner=runner)
    with testbase.raises(VPNBringDownError) as excinfo:
        client.bring_down()
    assert excinfo.value.exit_code == 2
    return


def test_bring_down_dry_run_skips_runner():
    runner = RecorderRunner()
    client = TailscaleClient(command_runner=runner)
    aspects = AspectsVPNClient(dry_run=True)
    client.bring_down(aspects=aspects)
    assert len(runner.calls) == 0
    return


def test_status_parses_running_fixture():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    result: VPNStatus = client.status()
    assert result.connected is True
    assert result.backend_state == "Running"
    assert result.self_address == "100.64.10.5"
    assert result.hostname == "lab-host-01"
    assert "tag:lab" in result.tags
    assert result.provider == "tailscale"
    return


def test_status_handles_logged_out_without_raising():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=1, stdout="",
                                   stderr="Logged out. Use tailscale up to log back in.")
    client = TailscaleClient(command_runner=runner)
    result = client.status()
    assert result.connected is False
    return


def test_status_corrupt_json_raises_vpnstatuserror():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout="{not-json", stderr="")
    client = TailscaleClient(command_runner=runner)
    with testbase.raises(VPNStatusError):
        client.status()
    return


def test_self_address_returns_cached_value():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    client.status()
    addr = client.self_address()
    assert addr == "100.64.10.5"
    # self_address with cached state should not invoke a second call
    assert len(runner.calls) == 1
    return


def test_self_address_refreshes_when_no_cache():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    addr = client.self_address()
    assert addr == "100.64.10.5"
    assert len(runner.calls) == 1
    return


def test_peer_addresses_picks_cgnat_address():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_with_peers.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    peers = client.peer_addresses()
    assert peers["peer-a"] == "100.64.20.7"
    assert peers["peer-b"] == "100.64.30.8"
    # peer-c has no addresses -> omitted
    assert "peer-c" not in peers
    return


def test_peer_addresses_empty_when_no_peers():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    peers = client.peer_addresses()
    assert peers == {}
    return


def test_writes_elevate_when_aspect_set():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    aspects = AspectsVPNClient(elevated=True)
    client.bring_up(authkey="tskey-X", aspects=aspects)
    up_call = runner.calls[0]
    assert up_call["elevated"] is True
    # The status follow-up should not elevate
    status_call = runner.calls[1]
    assert status_call["elevated"] is False
    return


def test_reads_never_elevate():
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    aspects = AspectsVPNClient(elevated=True)
    client.status(aspects=aspects)
    assert runner.calls[0]["elevated"] is False
    return


# ---------- property tests ----------

_TAG_STRAT = st.lists(st.sampled_from(["tag:lab", "tag:test", "tag:ci", "tag:prov"]),
                       min_size=0, max_size=4, unique=True)


@given(
    constraints={"max_examples": 25},authkey=st.text(min_size=1, max_size=24,
                       alphabet=st.characters(min_codepoint=33, max_codepoint=126,
                                              blacklist_characters=" \t\n\r")),
       hostname=st.one_of(st.none(), st.text(min_size=1, max_size=10,
                                             alphabet=st.characters(
                                                 whitelist_categories=("Ll", "Lu", "Nd")))),
       tags=_TAG_STRAT)
def test_bring_up_argv_is_deterministic(authkey, hostname, tags):
    runner_a = RecorderRunner()
    runner_a.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client_a = TailscaleClient(command_runner=runner_a)
    client_a.bring_up(authkey=authkey, hostname=hostname, advertise_tags=tags)

    runner_b = RecorderRunner()
    runner_b.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client_b = TailscaleClient(command_runner=runner_b)
    client_b.bring_up(authkey=authkey, hostname=hostname, advertise_tags=tags)

    assert runner_a.calls[0]["args"] == runner_b.calls[0]["args"]
    return


@given(call_count=st.integers(min_value=2, max_value=6), constraints={"max_examples": 15})
def test_bring_up_idempotent_sequence_converges(call_count):
    runner = RecorderRunner()
    runner.next_result = RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")
    client = TailscaleClient(command_runner=runner)
    last_result = None
    for _ in range(call_count):
        last_result = client.bring_up(authkey="tskey-K")
    assert last_result is not None
    assert last_result.connected is True
    return


# ---------- MYT-682: auth key through a private file when a file operator is supplied ----------

MKTEMP_DIR = "/tmp/tmp.ccaiPRIVATE"
AUTHKEY_FILE = MKTEMP_DIR + "/authkey"
SECRET_AUTHKEY = "tskey-auth-kREGRESSION-NOTREAL0000"


class RunnerUpFailure(Exception):
    """Raised by :class:`KeyFileRunner` in place of running ``tailscale up``."""


class RecorderFileOperator:
    """A test double for :class:`IFileOperator` that keeps its files in a dict
    and appends each write and delete to an event list shared with the runner."""

    def __init__(self, events: List[str], *, posix: bool = True, write_raises: bool = False):
        self.events = events
        self.posix = posix
        self.write_raises = write_raises
        self.files: Dict[str, str] = {}
        self.writes: List[Dict] = []
        self.deletes: List[Dict] = []
        return

    def write_text(self, path: str, content: str, elevated: bool = False) -> None:
        self.events.append("write")
        if self.write_raises:
            raise OSError("no space left on device")
        self.writes.append({"path": path, "content": content, "elevated": elevated})
        self.files[path] = content
        return

    def delete(self, path: str, elevated: bool = False) -> None:
        self.events.append("delete")
        self.deletes.append({"path": path, "elevated": elevated})
        del self.files[path]
        return

    def read_text(self, path: str, elevated: bool = False) -> str:
        rtnval = self.files[path]
        return rtnval

    def list_dir(self, path: str, elevated: bool = False) -> List[str]:
        rtnval: List[str] = []
        return rtnval

    def exists(self, path: str, elevated: bool = False) -> bool:
        if path == "/bin/sh":
            return self.posix
        rtnval = path in self.files
        return rtnval


class KeyFileRunner:
    """A test double for :class:`ICommandRunner` that answers ``mktemp -d``,
    ``tailscale up``, ``tailscale status`` and ``rmdir`` and records each call."""

    def __init__(self, events: List[str], file_operator: RecorderFileOperator, *,
                 mktemp_result: Optional[RunResult] = None,
                 up_result: Optional[RunResult] = None,
                 up_raises: bool = False):
        self.events = events
        self.file_operator = file_operator
        self.calls: List[Dict] = []
        self.files_seen_by_up: Optional[Dict[str, str]] = None
        self.mktemp_result = mktemp_result
        if self.mktemp_result is None:
            self.mktemp_result = RunResult(exit_code=0, stdout=MKTEMP_DIR + "\n", stderr="")
        self.up_result = up_result
        if self.up_result is None:
            self.up_result = RunResult(exit_code=0, stdout="", stderr="")
        self.up_raises = up_raises
        return

    def run(self, args, *, elevated: bool = False, cwd: Optional[str] = None,
            env: Optional[Dict] = None, stdin: Optional[str] = None,
            timeout: Optional[float] = None, on_output=None, on_error=None,
            capture_output: bool = True) -> RunResult:
        argv = list(args)
        self.calls.append({"args": argv, "elevated": elevated, "timeout": timeout})

        if argv[0] == "mktemp":
            self.events.append("mktemp")
            return self.mktemp_result

        if argv[0] == "rmdir":
            self.events.append("rmdir")
            return RunResult(exit_code=0, stdout="", stderr="")

        if argv[:2] == ["tailscale", "up"]:
            self.events.append("up")
            self.files_seen_by_up = dict(self.file_operator.files)
            if self.up_raises:
                raise RunnerUpFailure("the runner failed while running 'tailscale up'")
            return self.up_result

        self.events.append("status")
        return RunResult(exit_code=0, stdout=_load_fixture("status_running.json"), stderr="")


def _key_file_client(*, posix: bool = True, write_raises: bool = False,
                     mktemp_result: Optional[RunResult] = None,
                     up_result: Optional[RunResult] = None,
                     up_raises: bool = False):
    events: List[str] = []
    file_operator = RecorderFileOperator(events, posix=posix, write_raises=write_raises)
    runner = KeyFileRunner(events, file_operator, mktemp_result=mktemp_result,
                           up_result=up_result, up_raises=up_raises)
    client = TailscaleClient(command_runner=runner, file_operator=file_operator)
    return client, runner, file_operator, events


def _calls_of(runner: KeyFileRunner, first_args: List[str]) -> List[Dict]:
    rtnval = [call for call in runner.calls if _ts_argv_match(call["args"], first_args)]
    return rtnval


def test_bring_up_with_file_operator_keeps_authkey_out_of_argv():
    client, runner, _, _ = _key_file_client()

    client.bring_up(authkey=SECRET_AUTHKEY, hostname="lab-01",
                    advertise_tags=["tag:lab", "tag:test"])

    leaked = [arg for call in runner.calls for arg in call["args"] if SECRET_AUTHKEY in arg]
    assert leaked == []

    up_calls = _calls_of(runner, ["tailscale", "up"])
    assert len(up_calls) == 1
    assert up_calls[0]["args"] == [
        "tailscale", "up",
        "--auth-key=file:" + AUTHKEY_FILE,
        "--hostname=lab-01",
        "--advertise-tags=tag:lab,tag:test",
    ]
    return


def test_bring_up_with_file_operator_writes_key_inside_mktemp_directory_before_up():
    client, runner, file_operator, events = _key_file_client()

    client.bring_up(authkey=SECRET_AUTHKEY)

    assert runner.calls[0]["args"] == ["mktemp", "-d"]
    assert file_operator.writes == [
        {"path": AUTHKEY_FILE, "content": SECRET_AUTHKEY, "elevated": False},
    ]
    assert runner.files_seen_by_up == {AUTHKEY_FILE: SECRET_AUTHKEY}
    assert events == ["mktemp", "write", "up", "delete", "rmdir", "status"]
    return


def test_bring_up_with_file_operator_removes_key_file_after_success():
    client, runner, file_operator, _ = _key_file_client()

    client.bring_up(authkey=SECRET_AUTHKEY)

    assert file_operator.files == {}
    assert file_operator.deletes == [{"path": AUTHKEY_FILE, "elevated": False}]
    rmdir_calls = _calls_of(runner, ["rmdir"])
    assert len(rmdir_calls) == 1
    assert rmdir_calls[0]["args"] == ["rmdir", MKTEMP_DIR]
    return


def test_bring_up_with_file_operator_removes_key_file_when_up_exits_non_zero():
    up_result = RunResult(exit_code=1, stdout="", stderr="auth rejected")
    client, runner, file_operator, events = _key_file_client(up_result=up_result)

    with testbase.raises(VPNBringUpError) as excinfo:
        client.bring_up(authkey=SECRET_AUTHKEY)

    assert excinfo.value.exit_code == 1
    assert runner.files_seen_by_up == {AUTHKEY_FILE: SECRET_AUTHKEY}
    assert file_operator.files == {}
    assert events == ["mktemp", "write", "up", "delete", "rmdir"]
    return


def test_bring_up_with_file_operator_removes_key_file_when_runner_raises():
    client, runner, file_operator, events = _key_file_client(up_raises=True)

    with testbase.raises(RunnerUpFailure):
        client.bring_up(authkey=SECRET_AUTHKEY)

    assert runner.files_seen_by_up == {AUTHKEY_FILE: SECRET_AUTHKEY}
    assert file_operator.files == {}
    assert events == ["mktemp", "write", "up", "delete", "rmdir"]
    return


def test_bring_up_with_file_operator_removes_directory_when_write_raises():
    client, runner, file_operator, events = _key_file_client(write_raises=True)

    with testbase.raises(OSError):
        client.bring_up(authkey=SECRET_AUTHKEY)

    assert _calls_of(runner, ["tailscale", "up"]) == []
    assert file_operator.deletes == []
    assert events == ["mktemp", "write", "rmdir"]
    return


def test_bring_up_with_file_operator_elevates_only_tailscale_up():
    client, runner, file_operator, _ = _key_file_client()
    aspects = AspectsVPNClient(elevated=True)

    client.bring_up(authkey=SECRET_AUTHKEY, aspects=aspects)

    assert _calls_of(runner, ["mktemp"])[0]["elevated"] is False
    assert _calls_of(runner, ["tailscale", "up"])[0]["elevated"] is True
    assert _calls_of(runner, ["rmdir"])[0]["elevated"] is False
    assert file_operator.writes[0]["elevated"] is False
    assert file_operator.deletes[0]["elevated"] is False
    return


def test_bring_up_with_file_operator_falls_back_to_argv_without_posix_shell():
    client, runner, file_operator, events = _key_file_client(posix=False)

    client.bring_up(authkey=SECRET_AUTHKEY, hostname="lab-01")

    assert runner.calls[0]["args"] == [
        "tailscale", "up",
        "--authkey=" + SECRET_AUTHKEY,
        "--hostname=lab-01",
    ]
    assert file_operator.writes == []
    assert events == ["up", "status"]
    return


def test_bring_up_with_file_operator_falls_back_to_argv_when_mktemp_fails():
    mktemp_result = RunResult(exit_code=1, stdout="", stderr="mktemp: failed to create directory")
    client, runner, file_operator, events = _key_file_client(mktemp_result=mktemp_result)

    client.bring_up(authkey=SECRET_AUTHKEY)

    up_calls = _calls_of(runner, ["tailscale", "up"])
    assert up_calls[0]["args"] == ["tailscale", "up", "--authkey=" + SECRET_AUTHKEY]
    assert file_operator.writes == []
    assert events == ["mktemp", "up", "status"]
    return


def test_bring_up_with_file_operator_falls_back_to_argv_when_mktemp_prints_no_absolute_path():
    mktemp_result = RunResult(exit_code=0, stdout="tmp.relative\n", stderr="")
    client, runner, file_operator, events = _key_file_client(mktemp_result=mktemp_result)

    client.bring_up(authkey=SECRET_AUTHKEY)

    up_calls = _calls_of(runner, ["tailscale", "up"])
    assert up_calls[0]["args"] == ["tailscale", "up", "--authkey=" + SECRET_AUTHKEY]
    assert file_operator.writes == []
    assert events == ["mktemp", "up", "status"]
    return


def test_bring_up_dry_run_with_file_operator_touches_nothing():
    client, runner, file_operator, events = _key_file_client()
    aspects = AspectsVPNClient(dry_run=True)

    result = client.bring_up(authkey=SECRET_AUTHKEY, aspects=aspects)

    assert result.backend_state == "dry-run"
    assert runner.calls == []
    assert file_operator.writes == []
    assert events == []
    return

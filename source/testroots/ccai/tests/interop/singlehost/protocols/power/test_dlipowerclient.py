"""
    Regression tests for :class:`DliPowerRestClient`.  The client talks to an ``http.server`` bound
    to 127.0.0.1 that records the request bodies; no power controller is contacted.
"""

import http.server
import inspect
import json
import threading

import ccai.testbase as testbase

from ccai.credentials.basiccredential import BasicCredential
from ccai.restclient.base.aspectsrest import AspectsRest

from ccai.interop.protocols.power.dlipower import dlipowerclient as dlipowerclient_module
from ccai.interop.protocols.power.dlipower.dlipowerclient import DliPowerRestClient


class RecordingHandler(http.server.BaseHTTPRequestHandler):
    bodies = []

    def _record(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.bodies.append((self.command, self.path, self.headers.get("Content-Type"), self.rfile.read(length)))
        self.send_response(204)
        self.end_headers()

    do_PUT = _record
    do_PATCH = _record
    do_POST = _record

    def log_message(self, *args):
        return


class LoopbackRestEndpoint:
    def __enter__(self):
        RecordingHandler.bodies = []
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RecordingHandler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        return False

    @property
    def bodies(self):
        return RecordingHandler.bodies


def _basic_cred():
    rtnval = BasicCredential(identifier="dli", categories=["basic"], username="admin", password="not-a-real-password")
    return rtnval


def test_outlet_state_is_sent_as_a_json_boolean():
    """
        MYT-147: the outlet state goes on the wire as the JSON constant, not a JSON string.
    """
    with LoopbackRestEndpoint() as rest:
        client = DliPowerRestClient("127.0.0.1", _basic_cred(), port=rest.port, scheme="http")
        client.relay.set_outlet_state(index=0, state=True)
        client.relay.set_outlet_state(index=1, state=False)
        bodies = list(rest.bodies)
    testbase.assert_equal([(cmd, path) for cmd, path, _, _ in bodies],
                          [("PUT", "/restapi/relay/outlets/0/state/"), ("PUT", "/restapi/relay/outlets/1/state/")])
    testbase.assert_true(json.loads(bodies[0][3]) is True, "body on the wire: %r" % bodies[0][3])
    testbase.assert_true(json.loads(bodies[1][3]) is False, "body on the wire: %r" % bodies[1][3])
    testbase.assert_equal(bodies[0][2], "application/json")
    return


def test_change_password_is_sent_as_a_json_object():
    """
        MYT-147: an object body goes on the wire as a JSON object, not a JSON string.
    """
    with LoopbackRestEndpoint() as rest:
        client = DliPowerRestClient("127.0.0.1", _basic_cred(), port=rest.port, scheme="http")
        client.auth.change_password("fred", "s3cret")
        _, _, _, body = rest.bodies[0]
    testbase.assert_equal(json.loads(body), {"password": "s3cret"}, "body on the wire: %r" % body)
    return


def test_constructor_aspects_are_used():
    """
        MYT-727: the aspects passed to the constructor become the client's aspects.
    """
    aspects = AspectsRest()
    client = DliPowerRestClient("127.0.0.1", _basic_cred(), port=1, scheme="http", aspects=aspects)
    testbase.assert_true(client.aspects is aspects, "client.aspects is not the AspectsRest passed in")
    testbase.assert_true(not isinstance(client._headers, AspectsRest), "the aspects object landed in _headers")
    return


def test_module_carries_no_hard_coded_credential():
    """
        MYT-662: the module ships no credential or lab address.
    """
    source = inspect.getsource(dlipowerclient_module)
    testbase.assert_true("password=\"" not in source and "172.16.1.150" not in source,
                         "dlipowerclient.py ships a credential/address")
    return


def test_verify_certificate_defaults_to_verified_and_scheme_stays_http():
    """
        MYT-664 (W10): without 'verify_certificate' the certificate is verified (RestClientBase default) and the
        scheme default is unchanged ('http').
    """
    client = DliPowerRestClient("127.0.0.1", _basic_cred(), port=1)
    testbase.assert_equal(client._verify_certificate, True)
    testbase.assert_true(client._host_url.startswith("http://127.0.0.1:1"), "host url: %r" % client._host_url)
    client.authenticate()
    testbase.assert_equal(client._session.verify, True)
    return


def test_verify_certificate_is_keyword_only_and_passed_to_the_base():
    """
        MYT-664 (W10): 'verify_certificate' is a keyword-only pass-through to RestClientBase; the existing
        positional parameters keep their order.
    """
    params = inspect.signature(DliPowerRestClient.__init__).parameters
    testbase.assert_equal(list(params)[:6], ["self", "host", "credential", "port", "scheme", "aspects"])
    testbase.assert_equal(params["verify_certificate"].kind, inspect.Parameter.KEYWORD_ONLY)

    client = DliPowerRestClient("dli.example.invalid", _basic_cred(), port=443, scheme="https", verify_certificate=True)
    testbase.assert_equal(client._verify_certificate, True)
    testbase.assert_true(client._host_url.startswith("https://dli.example.invalid:443"), "host url: %r" % client._host_url)
    return


def test_verify_certificate_opt_out_reaches_every_request():
    """
        MYT-664 (W10): an explicit verify_certificate=False opt-out is applied to the session and to each request
        that goes on the wire.
    """
    with LoopbackRestEndpoint() as rest:
        client = DliPowerRestClient("127.0.0.1", _basic_cred(), port=rest.port, scheme="http", verify_certificate=False)
        testbase.assert_equal(client._verify_certificate, False)

        client.authenticate()
        testbase.assert_equal(client._session.verify, False)

        sent_verify = []
        original_send = client._session.send

        def recording_send(request, **kwargs):
            sent_verify.append(kwargs.get("verify"))
            return original_send(request, **kwargs)

        client._session.send = recording_send
        client.relay.set_outlet_state(index=0, state=True)
        bodies = list(rest.bodies)

    testbase.assert_equal(len(bodies), 1)
    testbase.assert_equal(sent_verify, [False])
    return

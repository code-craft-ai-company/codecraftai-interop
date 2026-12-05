import struct
import threading
import time

import ccai.testbase as testbase
from ccai.errors.exceptions import SemanticError
from ccai.interop.protocols.dns.aspectsdnsreceiver import AspectsDnsReceiver
from ccai.interop.protocols.dns.mdnsbrowser import MdnsBrowser
from ccai.interop.protocols.dns.dnsoutboundmessage import DnsOutboundMessage
from ccai.testbase.mocking import create_class_patch


class DummySocket:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


def test_discover_services_sends_packets():
    browser = MdnsBrowser()
    browser._running = True

    dummy_socket = DummySocket()
    browser._get_search_socket = lambda: dummy_socket

    with create_class_patch(DnsOutboundMessage, "packets") as mock_packets:
        mock_packets.configure(return_value=[b"p1", b"p2"])
        browser.discover_services(["_http._tcp.local"])

    testbase.assert_equal(len(dummy_socket.sent), 2)
    for sent, expected in zip(dummy_socket.sent, [b"p1", b"p2"]):
        packet, addr = sent
        testbase.assert_equal(packet, expected)
        testbase.assert_equal(addr, (browser._multicast_address, browser._multicast_port))



class StubReceiveSocket:
    """
        Stand-in for the search socket: hands out the scripted datagrams, then reports drained.
    """

    def __init__(self, packets, on_drained):
        self._packets = list(packets)
        self._on_drained = on_drained

    def recvfrom(self, size):
        if self._packets:
            return self._packets.pop(0), ("192.0.2.10", 5353)
        self._on_drained()
        time.sleep(0.05)
        raise OSError("drained")

    def close(self):
        return


def _dns_header(flags, qdcount=0, ancount=0):
    return struct.pack("!HHHHHH", 0, flags, qdcount, ancount, 0, 0)


def _services_ptr_response():
    name = b"\x09_services\x07_dns-sd\x04_udp\x05local\x00"
    target = b"\x05_http\x04_tcp\x05local\x00"
    answer = name + struct.pack("!HHIH", 12, 1, 120, len(target)) + target
    return _dns_header(0x8400, ancount=1) + answer


def _run_search_thread(browser, packets):
    processed = threading.Event()
    stub = StubReceiveSocket(packets, on_drained=processed.set)
    browser._get_search_socket = lambda: stub
    thread = threading.Thread(target=browser._mdns_search_thread_entry, args=(threading.Event(),), daemon=True)
    thread.start()
    processed.wait(3)
    alive = thread.is_alive()
    browser._running = False
    thread.join(2)
    return alive


def test_search_thread_survives_a_malformed_packet():
    """
        MYT-213/MYT-214: a NOTIMP response does not end the search thread and the next packet is processed.
    """
    browser = MdnsBrowser()
    alive = _run_search_thread(browser, [_dns_header(0x8404), _services_ptr_response()])
    testbase.assert_true(alive, "search thread died on the NOTIMP packet")
    testbase.assert_equal(list(browser.known_service_classes), ["_http._tcp.local."])
    return


def test_search_thread_skips_packets_per_receiver_aspects():
    """
        MYT-214 (D24): a packet whose processing fails is skipped when the receiver aspects cover the
        failure, and ends the thread when they do not.
    """
    def failing_process(from_endpoint, msg_bytes):
        if msg_bytes == b"bad":
            raise ValueError("cannot process")
        return original_process(from_endpoint, msg_bytes)

    browser = MdnsBrowser()
    original_process = browser.process_search_response
    browser.process_search_response = failing_process
    alive = _run_search_thread(browser, [b"bad", _services_ptr_response()])
    testbase.assert_true(alive, "the default aspects did not skip the failing packet")
    testbase.assert_equal(list(browser.known_service_classes), ["_http._tcp.local."])

    strict = MdnsBrowser(aspects=AspectsDnsReceiver(skip_packet_exceptions=()))
    original_process = strict.process_search_response
    strict.process_search_response = failing_process
    stub = StubReceiveSocket([b"bad"], on_drained=lambda: None)
    strict._get_search_socket = lambda: stub
    raised = False
    try:
        strict._mdns_search_thread_entry(threading.Event())
    except ValueError:
        raised = True
    testbase.assert_true(raised, "a failure the aspects do not cover was swallowed")
    return


def test_receiver_aspects_reject_configuration_and_semantic_errors():
    """
        MYT-214: the skip list may not cover ConfigurationError or SemanticError.
    """
    raised = False
    try:
        AspectsDnsReceiver(skip_packet_exceptions=(BaseException,))
    except SemanticError:
        raised = True
    testbase.assert_true(raised, "BaseException was accepted in skip_packet_exceptions")
    return

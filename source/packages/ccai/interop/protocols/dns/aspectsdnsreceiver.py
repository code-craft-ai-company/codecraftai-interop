"""
    .. module:: aspectsdnsreceiver
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Module that contains the :class:`AspectsDnsReceiver` dataclass and the
                   :data:`DEFAULT_DNS_RECEIVER_ASPECTS` used by the DNS and mDNS receive threads.

    The receive threads of :class:`MdnsBrowser` and :class:`DnsServer` process datagrams from the
    network.  Whether a datagram that cannot be processed ends the thread or is logged and skipped
    is the application's decision, declared through these aspects.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Tuple, Type

from dataclasses import dataclass

from ccai.aspects.aspects import Aspects as AspectsBase
from ccai.errors.exceptions import ConfigurationError, SemanticError


@dataclass(eq=False)
class AspectsDnsReceiver(AspectsBase):
    """
        Behaviour-control aspects for the DNS and mDNS receive threads.

        :param skip_packet_exceptions: The exception types that, when raised while one received
            datagram is processed, are logged and the datagram skipped so the receive thread keeps
            running.  Any other exception ends the receive thread.  The default skips every ordinary
            :class:`Exception`; an empty tuple lets every failure end the thread.  ``ConfigurationError``
            and ``SemanticError`` always propagate and may not be covered.
    """
    skip_packet_exceptions: Tuple[Type[BaseException], ...] = (Exception,)

    def __post_init__(self) -> None:
        self.skip_packet_exceptions = tuple(self.skip_packet_exceptions)
        for extype in self.skip_packet_exceptions:
            if issubclass(ConfigurationError, extype) or issubclass(SemanticError, extype):
                errmsg = "AspectsDnsReceiver.skip_packet_exceptions may not cover ConfigurationError or SemanticError, got {!r}.".format(extype)
                raise SemanticError(errmsg)
        self.freeze()
        return


DEFAULT_DNS_RECEIVER_ASPECTS = AspectsDnsReceiver()


__all__ = ["AspectsDnsReceiver", "DEFAULT_DNS_RECEIVER_ASPECTS"]

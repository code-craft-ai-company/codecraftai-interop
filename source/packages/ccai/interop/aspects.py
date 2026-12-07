"""
    .. module:: aspects
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that re-exports the :class:`Aspects` class and the constants used to provide aspect behaviors.

    The command aspects types moved to ``codecraftai-foundations`` 1.5.0 as
    :mod:`ccai.aspects.aspectscmd`. This module re-exports the same objects under their original
    names, so ``ccai.interop.aspects.AspectsCmd is ccai.aspects.aspectscmd.AspectsCmd`` and every
    existing import keeps working. Importing it installs ``getEnhancedLogger`` as the process-wide
    default logger factory, which is the logger interop aspects have always defaulted to.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from ccai.aspects.aspects import Aspects as AspectsBase  # noqa: F401  (kept: the old module exposed this name)
from ccai.aspects.aspectscmd import (  # noqa: F401  (re-exports)
    ActionPattern,
    LoggingPattern,
    DEFAULT_COMPLETION_TIMEOUT,
    DEFAULT_COMPLETION_INTERVAL,
    DEFAULT_CONNECTION_TIMEOUT,
    DEFAULT_CONNECTION_INTERVAL,
    DEFAULT_ALLOWED_CONNECTION_EXCEPTIONS,
    DEFAULT_INACTIVITY_TIMEOUT,
    DEFAULT_INACTIVITY_INTERVAL,
    DEFAULT_MONITOR_DELAY,
    DEFAULT_RETRY_LOGGING_INTERVAL,
    DEFAULT_LOGGING_PATTERN,
    DEFAULT_MUST_CONNECT,
    DEFAULT_ALLOWED_ERROR_CODES,
    DEFAULT_DECODE_ERRORS,
    Aspects,
    AspectsCmd,
    DEFAULT_ASPECTS,
    DEFAULT_CMD_ASPECTS,
    set_default_logger_factory,
)
from ccai.xmodules.xlogging.enhancedloggers import getEnhancedLogger

# Interop aspects default their logger to the enhanced root logger.  Installing the factory also
# gives DEFAULT_ASPECTS and DEFAULT_CMD_ASPECTS an enhanced logger.
set_default_logger_factory(getEnhancedLogger)

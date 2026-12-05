"""
    .. module:: aspects
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`Aspects` class and the constants used to provide aspect behaviors.
    
    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Tuple, Type, Optional, Union

from enum import IntEnum

import logging

from ccai.aspects.aspects import Aspects as AspectsBase
from ccai.xmodules.xlogging.enhancedloggers import getEnhancedLogger


class ActionPattern(IntEnum):
    """
        An action pattern to use when using aspects to change the behavior of an API.
    """
    SINGLE_CALL = 0
    SINGLE_CONNECTED_CALL = 1
    DO_UNTIL_SUCCESS = 2
    DO_WHILE_SUCCESS = 3
    DO_UNTIL_CONNECTION_FAILURE = 4

class LoggingPattern:
    """
        A logging pattern to use when logging commands.
    """
    ALL_RESULTS = 0
    FAILURE_ONLY = 1
    SUCCESS_ONLY = 2


DEFAULT_COMPLETION_TIMEOUT = 600
DEFAULT_COMPLETION_INTERVAL = 10

DEFAULT_CONNECTION_TIMEOUT = 16
DEFAULT_CONNECTION_INTERVAL = 2
DEFAULT_ALLOWED_CONNECTION_EXCEPTIONS: Tuple[Type[BaseException], ...] = ()

DEFAULT_INACTIVITY_TIMEOUT = 600
DEFAULT_INACTIVITY_INTERVAL = .5

DEFAULT_MONITOR_DELAY = 30

DEFAULT_RETRY_LOGGING_INTERVAL = 5

DEFAULT_LOGGING_PATTERN = LoggingPattern.ALL_RESULTS

DEFAULT_MUST_CONNECT = False

DEFAULT_ALLOWED_ERROR_CODES: Tuple[int, ...] = ()

# How command output bytes that are not valid UTF-8 are decoded.  'surrogateescape' keeps the
# original bytes recoverable with ``text.encode("utf-8", "surrogateescape")``; 'replace' substitutes
# U+FFFD; 'strict' raises :class:`UnicodeDecodeError` (the behaviour before this setting existed).
DEFAULT_DECODE_ERRORS = "surrogateescape"

class Aspects(AspectsBase):
    """
        Aspects are utilized with the interop APIs and agents such as the :class:`SSHAgent` class in order
        to modify the behavior of APIs with respect to retry parameter such as timeout, interval, looping patterns
        logging, etc.  The aspects object provides a way to package this common criteria into a single parameter
        or constant you can  pass to multiple APIs

        This class derives from :class:`ccai.aspects.aspects.Aspects`, the root of the aspects hierarchy,
        so any interop aspects object is accepted wherever the contract-layer base is expected. Instances
        compare by identity, are hashable and are frozen at the end of ``__init__``; a subclass that adds
        fields sets them before calling ``super().__init__``.
    """

    def __init__(self, action_pattern: ActionPattern = ActionPattern.SINGLE_CALL,
                       completion_timeout: float = DEFAULT_COMPLETION_TIMEOUT,
                       completion_interval: float = DEFAULT_COMPLETION_INTERVAL,
                       connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT,
                       connection_interval: float = DEFAULT_CONNECTION_INTERVAL,
                       inactivity_timeout: float = DEFAULT_INACTIVITY_TIMEOUT,
                       inactivity_interval: float = DEFAULT_INACTIVITY_INTERVAL,
                       monitor_delay: float = DEFAULT_MONITOR_DELAY,
                       logging_pattern: LoggingPattern = DEFAULT_LOGGING_PATTERN,
                       retry_logging_interval: int = DEFAULT_RETRY_LOGGING_INTERVAL,
                       allowed_error_codes: Tuple[int] = DEFAULT_ALLOWED_ERROR_CODES,
                       allowed_connection_exceptions: Tuple[BaseException] = DEFAULT_ALLOWED_CONNECTION_EXCEPTIONS,
                       must_connect: bool = DEFAULT_MUST_CONNECT,
                       max_attempts: int = 1,
                       logger_name: Optional[str] = None,
                       logger: Optional[logging.Logger]=None):
        """
            Creates an :class:`Aspects` instance package.

            :param action_pattern: The :class:`ActionPattern` that the API should exhibit such as
                                   SINGULAR, DO_UNTIL_SUCCESS, DO_WHILE_SUCCESS
            :param completion_timeout: The time in seconds as a float that is the max time before
                                       timeout for the activity to complete.
            :param completion_interval: The time in seconds as a float that is waited before reattempting
                                        an activity.
            :param connection_timeout: The time in seconds as a float that is the timeout for making a connection.
            :param connection_interval: The time in seconds as a float that is waited before reattempting
                                        to connect.
            :param inactivity_timeout: The time in seconds as a float that is the max time before timeout
                                       that is waited before a :class:`TimeoutError` is raised due to inactivity.
            :param inactivity_interval: The time in seconds as a float that is waited before reattempting an activity.
            :param monitor_delay: Delay in seconds before monitoring activity after startup.
            :param logging_pattern: Pattern controlling how command results are logged.
            :param retry_logging_interval: The logging interval for retry loops.
            :param allowed_error_codes: A list of error codes that allow retry
            :param allowed_connection_exceptions: List of exceptions that do not count as connection failures.
            :param must_connect: Used to indicate that connection failures should be raised.
            :param max_attempts: Maximum attempts for callers that reconcile against a remote system.
            :param logger_name: Optional logger name a caller can route logs into.
            :param logger: Optional logger for output.
        """
        super().__init__(completion_interval=completion_interval, completion_timeout=completion_timeout,
                         connection_timeout=connection_timeout, max_attempts=max_attempts, logger_name=logger_name)

        self.action_pattern = action_pattern
        self.connection_interval = connection_interval
        self.inactivity_timeout = inactivity_timeout
        self.inactivity_interval = inactivity_interval
        self.monitor_delay = monitor_delay
        self.logging_pattern = logging_pattern
        self.retry_logging_interval = retry_logging_interval
        self.allowed_error_codes = tuple(allowed_error_codes)
        self.allowed_connection_exceptions = tuple(allowed_connection_exceptions)
        self.must_connect=must_connect

        if logger is None:
            self.logger = getEnhancedLogger()
        else:
            self.logger = logger

        self.freeze()
        return


class AspectsCmd(Aspects):
    """
        Extends :class:`Aspects` with command-specific parameters.
    """
    def __init__(self, expected_status: Union[int, Tuple[int]]=0,
                       user: Optional[str]=None,
                       pty_params: Optional[dict]=None,
                       action_pattern: ActionPattern = ActionPattern.SINGLE_CALL,
                       completion_timeout: float = DEFAULT_COMPLETION_TIMEOUT,
                       completion_interval: float = DEFAULT_COMPLETION_INTERVAL,
                       connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT,
                       connection_interval: float = DEFAULT_CONNECTION_INTERVAL,
                       inactivity_timeout: float = DEFAULT_INACTIVITY_TIMEOUT,
                       inactivity_interval: float = DEFAULT_INACTIVITY_INTERVAL,
                       monitor_delay: float = DEFAULT_MONITOR_DELAY,
                       logging_pattern: LoggingPattern = DEFAULT_LOGGING_PATTERN,
                       retry_logging_interval: int = DEFAULT_RETRY_LOGGING_INTERVAL,
                       allowed_error_codes: Tuple[int] = DEFAULT_ALLOWED_ERROR_CODES,
                       allowed_connection_exceptions: Tuple[BaseException] = DEFAULT_ALLOWED_CONNECTION_EXCEPTIONS,
                       must_connect: bool = DEFAULT_MUST_CONNECT,
                       max_attempts: int = 1,
                       logger_name: Optional[str] = None,
                       logger: Optional[logging.Logger]=None,
                       decode_errors: str = DEFAULT_DECODE_ERRORS):
        """
            Creates an :class:`AspectsCmd` instance.

            :param expected_status: Status code or list of acceptable status codes.
            :param user: Optional user name to use for command execution.
            :param pty_params: Dictionary of pseudo-terminal parameters.
            :param action_pattern: The :class:`ActionPattern` that the API should exhibit such as
                                   SINGULAR, DO_UNTIL_SUCCESS, DO_WHILE_SUCCESS
            :param completion_timeout: The time in seconds as a float that is the max time before
                                       timeout for the activity to complete.
            :param completion_interval: The time in seconds as a float that is waited before reattempting
                                        an activity.
            :param connection_timeout: The time in seconds as a float that is the timeout for making a connection.
            :param connection_interval: The time in seconds as a float that is waited before reattempting
                                        to connect.
            :param inactivity_timeout: The time in seconds as a float that is the max time before timeout
                                       that is waited before a :class:`TimeoutError` is raised due to inactivity.
            :param inactivity_interval: The time in seconds as a float that is waited before reattempting an activity.
            :param monitor_delay: Delay in seconds before monitoring activity after startup.
            :param logging_pattern: Pattern controlling how command results are logged.
            :param retry_logging_interval: The logging interval for retry loops.
            :param allowed_error_codes: A list of error codes that allow retry
            :param allowed_connection_exceptions: List of exceptions that do not count as connection failures.
            :param must_connect: Used to indicate that connection failures should be raised.
            :param max_attempts: Maximum attempts for callers that reconcile against a remote system.
            :param logger_name: Optional logger name a caller can route logs into.
            :param logger: Optional logger for output.
            :param decode_errors: The error handler used to decode command output that is not valid
                                  UTF-8: 'surrogateescape' (default, the original bytes stay
                                  recoverable), 'replace' or 'strict'.
        """
        # Command fields are set first because the base initialiser freezes the instance.
        self.expected_status = expected_status
        self.user = user
        self.pty_params = pty_params
        self.decode_errors = decode_errors

        super().__init__(action_pattern=action_pattern,
                         completion_timeout=completion_timeout,
                         completion_interval=completion_interval,
                         connection_timeout=connection_timeout,
                         connection_interval=connection_interval,
                         inactivity_timeout=inactivity_timeout,
                         inactivity_interval=inactivity_interval,
                         monitor_delay=monitor_delay,
                         logging_pattern=logging_pattern,
                         retry_logging_interval=retry_logging_interval,
                         allowed_error_codes=allowed_error_codes,
                         allowed_connection_exceptions=allowed_connection_exceptions,
                         must_connect=must_connect,
                         max_attempts=max_attempts,
                         logger_name=logger_name,
                         logger=logger)

        return




DEFAULT_ASPECTS = Aspects()
DEFAULT_CMD_ASPECTS = AspectsCmd()

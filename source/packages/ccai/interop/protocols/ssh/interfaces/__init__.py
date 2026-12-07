"""
    .. module:: __init__
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The interop-owned SSH protocol types (W12 P2).

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>

    The structural interfaces of the SSH objects interop works with and hands out: :class:`ISshClient`,
    :class:`ISshTransport`, :class:`ISshChannel`, :class:`ISshSftpClient` and :class:`ISshSftpAttributes`.  They name
    the paramiko-shaped methods interop and the suite's callers use.  paramiko's own classes match them (the
    ``paramiko`` backend hands those out unchanged), and so do the interop-owned classes of the ``native`` backend.
    Type hints in interop's API use these interfaces instead of paramiko's classes.
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

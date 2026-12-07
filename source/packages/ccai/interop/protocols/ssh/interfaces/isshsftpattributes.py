"""
    .. module:: isshsftpattributes
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`ISshSftpAttributes` protocol.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional, Protocol


class ISshSftpAttributes(Protocol):
    """
        The attributes of a remote file, with the field names of ``paramiko.SFTPAttributes`` and :func:`os.stat`.
        A field is ``None`` when the server did not send it.  ``paramiko.SFTPAttributes`` and the ``native``
        backend's :class:`NativeSshSftpAttributes` both match it.
    """

    st_mode: Optional[int]
    st_uid: Optional[int]
    st_gid: Optional[int]
    st_size: Optional[int]
    st_atime: Optional[int]
    st_mtime: Optional[int]

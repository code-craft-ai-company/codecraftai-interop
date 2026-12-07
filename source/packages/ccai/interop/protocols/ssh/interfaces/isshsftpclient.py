"""
    .. module:: isshsftpclient
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`ISshSftpClient` protocol.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import List, Optional, Protocol

from ccai.interop.protocols.ssh.interfaces.isshsftpattributes import ISshSftpAttributes


class ISshSftpClient(Protocol):
    """
        An SFTP session with the methods of ``paramiko.SFTPClient`` that interop uses.  ``paramiko.SFTPClient`` and
        the ``native`` backend's :class:`NativeSshSftpClient` both match it.  Every failure is an :class:`OSError`
        (``FileNotFoundError``, ``PermissionError``, ...), as paramiko's ``IOError``.
    """

    def chdir(self, path: Optional[str] = None):
        """
            Sets the directory relative paths are resolved against.
        """
        ...

    def close(self):
        """
            Ends the SFTP session.
        """
        ...

    def get(self, remotepath: str, localpath: str):
        """
            Copies a remote file to a local file.
        """
        ...

    def listdir(self, path: str = ".") -> List[str]:
        """
            :returns: The names in a remote directory, without '.' and '..'.
        """
        ...

    def listdir_attr(self, path: str = ".") -> List[ISshSftpAttributes]:
        """
            :returns: The entries of a remote directory with their attributes.
        """
        ...

    def lstat(self, path: str) -> ISshSftpAttributes:
        """
            :returns: The attributes of a remote path, not following a symbolic link.
        """
        ...

    def mkdir(self, path: str, mode: int = 0o777):
        """
            Creates a remote directory.
        """
        ...

    def put(self, localpath: str, remotepath: str):
        """
            Copies a local file to a remote file.
        """
        ...

    def remove(self, path: str):
        """
            Removes a remote file.
        """
        ...

    def rename(self, oldpath: str, newpath: str):
        """
            Renames a remote file or directory.
        """
        ...

    def rmdir(self, path: str):
        """
            Removes an empty remote directory.
        """
        ...

    def stat(self, path: str) -> ISshSftpAttributes:
        """
            :returns: The attributes of a remote path.
        """
        ...

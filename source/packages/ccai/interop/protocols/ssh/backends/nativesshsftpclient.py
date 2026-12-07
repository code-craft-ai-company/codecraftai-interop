"""
    .. module:: nativesshsftpclient
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that contains the :class:`NativeSshSftpClient` of the ``native`` SSH backend.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import List, Optional

from ccai.protocols.ssh.sshsftp import SshSFTPClient

from ccai.interop.protocols.ssh.interfaces.isshsftpattributes import ISshSftpAttributes
from ccai.interop.protocols.ssh.interfaces.isshsftpclient import ISshSftpClient
from ccai.interop.protocols.ssh.sshbackend import SSH_BACKEND_NATIVE, SshBackendObject


class NativeSshSftpClient(SshBackendObject, ISshSftpClient):
    """
        An SFTP session of the ``native`` backend: a codecraftai-protocol-ssh :class:`SshSFTPClient` behind the
        paramiko-shaped methods of :class:`ISshSftpClient`.  Failures are :class:`OSError` subclasses
        (``FileNotFoundError``, ``PermissionError``, ``SshSFTPError``), as paramiko's ``IOError`` (D66).  The
        attributes it returns are codecraftai-protocol-ssh ``SshSFTPAttributes`` objects, which carry the ``st_*``
        fields of :class:`ISshSftpAttributes` (and ``filename`` / ``longname`` for directory entries).

        :param sftp: The codecraftai-protocol-ssh SFTP client.
    """

    def __init__(self, sftp: SshSFTPClient):
        SshBackendObject.__init__(self, SSH_BACKEND_NATIVE)
        self._sftp = sftp
        return

    @property
    def native(self) -> SshSFTPClient:
        """
            The codecraftai-protocol-ssh SFTP client underneath.
        """
        return self._sftp

    def chdir(self, path: Optional[str] = None):
        """
            Sets the directory relative paths are resolved against.
        """
        self._sftp.chdir(path)
        return

    def close(self):
        """
            Ends the SFTP session and its channel.
        """
        self._sftp.close()
        return

    def get(self, remotepath: str, localpath: str):
        """
            Copies a remote file to a local file.
        """
        self._sftp.get(remotepath, localpath)
        return

    def listdir(self, path: str = ".") -> List[str]:
        """
            :returns: The names in a remote directory, without '.' and '..'.
        """
        rtnval = self._sftp.listdir(path)
        return rtnval

    def listdir_attr(self, path: str = ".") -> List[ISshSftpAttributes]:
        """
            :returns: The entries of a remote directory with their attributes.
        """
        rtnval = self._sftp.listdir_attr(path)
        return rtnval

    def lstat(self, path: str) -> ISshSftpAttributes:
        """
            :returns: The attributes of a remote path, not following a symbolic link.
        """
        rtnval = self._sftp.lstat(path)
        return rtnval

    def mkdir(self, path: str, mode: int = 0o777):
        """
            Creates a remote directory.
        """
        self._sftp.mkdir(path, mode)
        return

    def put(self, localpath: str, remotepath: str):
        """
            Copies a local file to a remote file.
        """
        self._sftp.put(localpath, remotepath)
        return

    def remove(self, path: str):
        """
            Removes a remote file.
        """
        self._sftp.remove(path)
        return

    def rename(self, oldpath: str, newpath: str):
        """
            Renames a remote file or directory.
        """
        self._sftp.rename(oldpath, newpath)
        return

    def rmdir(self, path: str):
        """
            Removes an empty remote directory.
        """
        self._sftp.rmdir(path)
        return

    def stat(self, path: str) -> ISshSftpAttributes:
        """
            :returns: The attributes of a remote path.
        """
        rtnval = self._sftp.stat(path)
        return rtnval

    def __repr__(self) -> str:
        rtnval = "<NativeSshSftpClient>"
        return rtnval

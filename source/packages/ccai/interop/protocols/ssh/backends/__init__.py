"""
    .. module:: __init__
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: The SSH backends of interop (W12 P2): ``paramikobackend`` (paramiko, the default) and
               ``nativebackend`` (codecraftai-protocol-ssh).

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>

    The modules are imported on demand by :func:`ccai.interop.protocols.ssh.sshbackend.get_ssh_backend`; nothing is
    imported here, so using one backend never imports the other backend's library.
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

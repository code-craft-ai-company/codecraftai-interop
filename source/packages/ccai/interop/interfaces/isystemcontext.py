"""
    .. module:: isystemcontext
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Module that re-exports the `ISystemContext` protocol object which is used for conduction
    basic operations with a system such as running commands and working with directories
    and files.

    The protocol moved to ``codecraftai-foundations`` 1.5.0 as :mod:`ccai.interfaces.isystemcontext`.
    This module re-exports the same class object under its original name.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


# Importing interop's aspects module installs the interop default logger factory; AspectsCmd stays a
# module attribute as before.
from ccai.interop.aspects import AspectsCmd  # noqa: F401

from ccai.interfaces.isystemcontext import ISystemContext  # noqa: F401  (re-export)

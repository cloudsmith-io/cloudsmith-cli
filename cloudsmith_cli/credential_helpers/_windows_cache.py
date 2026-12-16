# Copyright 2026 Cloudsmith Ltd
"""Windows ownership and access checks for credential helper caches."""

import logging
from pathlib import Path

import ntsecuritycon as rights
import pywintypes
import win32api
import win32security

logger = logging.getLogger(__name__)


def _trusted_owners():
    """Only the current user and privileged local accounts can control the cache."""
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), rights.TOKEN_QUERY
    )
    try:
        user, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    return (
        user,
        win32security.CreateWellKnownSid(win32security.WinLocalSystemSid),
        win32security.CreateWellKnownSid(win32security.WinBuiltinAdministratorsSid),
        win32security.LookupAccountName(None, r"NT SERVICE\TrustedInstaller")[0],
    )


def is_safe(path: Path, *, ancestor: bool = False) -> bool:
    """Reject owners and access grants that allow other users to replace an entry."""
    try:
        trusted = _trusted_owners()
        security = win32security.GetFileSecurity(
            str(path),
            win32security.OWNER_SECURITY_INFORMATION
            | win32security.DACL_SECURITY_INFORMATION,
        )
        acl = security.GetSecurityDescriptorDacl()
        if acl is None or security.GetSecurityDescriptorOwner() not in trusted:
            return False

        unsafe = (
            rights.DELETE
            | rights.WRITE_DAC
            | rights.WRITE_OWNER
            | rights.FILE_DELETE_CHILD
            | rights.FILE_WRITE_ATTRIBUTES
            | rights.FILE_WRITE_EA
            | rights.GENERIC_WRITE
            | rights.GENERIC_ALL
        )
        # Drive roots commonly permit creating unrelated subdirectories.
        # Check each existing child separately for deletion or replacement.
        if not ancestor:
            unsafe |= rights.FILE_WRITE_DATA | rights.FILE_APPEND_DATA
        for index in range(acl.GetAceCount()):
            ace = acl.GetAce(index)
            kind, flags = ace[0]
            if flags & rights.INHERIT_ONLY_ACE or kind == rights.ACCESS_DENIED_ACE_TYPE:
                continue
            if kind != rights.ACCESS_ALLOWED_ACE_TYPE:
                return False
            if ace[1] & unsafe and ace[2] not in trusted:
                return False
        return True
    except (pywintypes.error, OSError, ValueError, NotImplementedError) as exc:
        logger.debug("Cannot check permissions on %s: %s", path, exc)
        return False

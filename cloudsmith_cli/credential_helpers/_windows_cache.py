# Copyright 2026 Cloudsmith Ltd
"""Windows ownership and access checks for credential helper caches."""

import logging
import sys
from pathlib import Path

if sys.platform == "win32":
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
        # TrustedInstaller owns the system drive. Use the service SID so
        # validation requires no account name resolution or domain access.
        win32security.ConvertStringSidToSid(
            "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
        ),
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
            logger.debug("Missing DACL or unexpected owner on %s", path)
            return False

        # Python creates private directories with an OWNER RIGHTS grant.
        # It refers to the actual owner, which we have already checked above.
        trusted += (win32security.ConvertStringSidToSid("S-1-3-4"),)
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
                logger.debug("Unsupported access control entry %s on %s", kind, path)
                return False
            if ace[1] & unsafe and ace[2] not in trusted:
                logger.debug("Untrusted access mask %#x on %s", ace[1] & unsafe, path)
                return False
        return True
    except (pywintypes.error, OSError, ValueError, NotImplementedError) as exc:
        logger.debug("Cannot check permissions on %s: %s", path, exc)
        return False

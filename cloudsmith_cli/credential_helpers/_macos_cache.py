# Copyright 2026 Cloudsmith Ltd
"""Check macOS extended access controls that are absent from POSIX mode bits."""

import ctypes
import errno
import os
from functools import cache
from pathlib import Path

# Darwin <sys/acl.h>. Allow read, execute, read attributes, read extended
# attributes, read security and synchronize. Reject unknown grant bits.
_READ_ONLY = (1 << 1) | (1 << 3) | (1 << 7) | (1 << 9) | (1 << 11) | (1 << 20)
_ACL_TYPE_EXTENDED = 0x100
_ALLOW, _DENY = 1, 2
_FIRST, _NEXT = 0, -1


@cache
def _libc():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.acl_get_file.restype = ctypes.c_void_p
    return libc


def is_safe(path: Path) -> bool:
    """Reject ACLs that can allow changes to the object or its children."""
    try:
        libc = _libc()
        ctypes.set_errno(0)
        acl = ctypes.c_void_p(libc.acl_get_file(os.fsencode(path), _ACL_TYPE_EXTENDED))
        if not acl:
            # Darwin returns ENOENT for a file with no extended ACL.
            return ctypes.get_errno() == errno.ENOENT and path.exists()
        try:
            entry = ctypes.c_void_p()
            tag = ctypes.c_int()
            mask = ctypes.c_uint64()
            cursor = _FIRST
            while True:
                ctypes.set_errno(0)
                if libc.acl_get_entry(acl, cursor, ctypes.byref(entry)) != 0:
                    # Darwin uses EINVAL at the end of the entry list.
                    return ctypes.get_errno() == errno.EINVAL
                cursor = _NEXT
                if libc.acl_get_tag_type(entry, ctypes.byref(tag)) != 0:
                    return False
                if tag.value == _DENY:
                    continue
                if (
                    tag.value != _ALLOW
                    or libc.acl_get_permset_mask_np(entry, ctypes.byref(mask)) != 0
                ):
                    return False
                if mask.value & ~_READ_ONLY:
                    return False
        finally:
            libc.acl_free(acl)
    except (AttributeError, OSError):
        return False

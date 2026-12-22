"""本地凭据安全存储层（与 SQLite 严格隔离，遵守 ADR-004）。

后端优先级：
1. 若安装了 ``keyring`` 包，优先使用系统凭据库；
2. 否则在 Windows 上通过纯标准库 ``ctypes`` 调用 ``advapi32.dll``
   的 ``CredWriteW`` / ``CredReadW`` / ``CredDeleteW``
   （目标名格式：``AIOS-Mail:<account_id>:<kind>``）；
3. 若两者不可用或处于仅会话模式（``session_only=True``），
   则回退至进程内存 dict。

安全红线：严禁将明文凭据写入任何普通文件、SQLite、日志或异常信息。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Dict, Optional, Tuple

SERVICE_NAME = "AIOS-Mail"

# 仅会话模式 / 无系统凭据库时的进程内存回退存储
_MEMORY_STORE: Dict[Tuple[str, str], str] = {}

# Windows Credential Manager 常量
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


def _target_name(account_id: str, kind: str) -> str:
    if not account_id or not kind:
        raise ValueError("account_id 和 kind 均不能为空")
    return f"{SERVICE_NAME}:{account_id}:{kind}"


def _try_import_keyring():
    try:
        import keyring  # type: ignore[import-not-found]
    except Exception:
        return None
    return keyring


def _is_windows() -> bool:
    return sys.platform == "win32"


if _is_windows():
    class _FILETIME(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", wintypes.DWORD),
            ("dwHighDateTime", wintypes.DWORD),
        ]

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", _FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    _PCREDENTIALW = ctypes.POINTER(_CREDENTIALW)

    def _load_advapi32():
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.CredWriteW.argtypes = [_PCREDENTIALW, wintypes.DWORD]
        advapi32.CredWriteW.restype = wintypes.BOOL
        advapi32.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(_PCREDENTIALW),
        ]
        advapi32.CredReadW.restype = wintypes.BOOL
        advapi32.CredDeleteW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        advapi32.CredDeleteW.restype = wintypes.BOOL
        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        advapi32.CredFree.restype = None
        return advapi32

    def _win_cred_available() -> bool:
        try:
            _load_advapi32()
            return True
        except Exception:
            return False

    def _win_set_secret(target: str, secret: str) -> None:
        advapi32 = _load_advapi32()
        encoded = secret.encode("utf-16-le")
        blob = (ctypes.c_byte * len(encoded)).from_buffer_copy(encoded)
        cred = _CREDENTIALW()
        cred.Flags = 0
        cred.Type = _CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.Comment = None
        cred.CredentialBlobSize = len(encoded)
        cred.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_byte))
        cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
        cred.AttributeCount = 0
        cred.Attributes = None
        cred.TargetAlias = None
        cred.UserName = target
        if not advapi32.CredWriteW(ctypes.byref(cred), 0):
            err = ctypes.get_last_error()
            raise RuntimeError(f"Windows 凭据库写入失败（目标={target}, 错误码={err}）")

    def _win_get_secret(target: str) -> Optional[str]:
        advapi32 = _load_advapi32()
        pcred = _PCREDENTIALW()
        if not advapi32.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return None
            raise RuntimeError(f"Windows 凭据库读取失败（目标={target}, 错误码={err}）")
        try:
            cred = pcred.contents
            size = cred.CredentialBlobSize
            if size == 0 or not cred.CredentialBlob:
                return ""
            raw = ctypes.string_at(cred.CredentialBlob, size)
            return raw.decode("utf-16-le")
        finally:
            advapi32.CredFree(pcred)

    def _win_delete_secret(target: str) -> bool:
        advapi32 = _load_advapi32()
        if not advapi32.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return False
            raise RuntimeError(f"Windows 凭据库删除失败（目标={target}, 错误码={err}）")
        return True
else:
    def _win_cred_available() -> bool:
        return False

    def _win_set_secret(target: str, secret: str) -> None:
        raise RuntimeError("当前平台不支持 Windows Credential Manager")

    def _win_get_secret(target: str) -> Optional[str]:
        raise RuntimeError("当前平台不支持 Windows Credential Manager")

    def _win_delete_secret(target: str) -> bool:
        raise RuntimeError("当前平台不支持 Windows Credential Manager")


def storage_backend(*, session_only: bool = False) -> str:
    """返回当前生效的凭据存储后端名称。

    返回值：``"keyring"`` | ``"windows_cred"`` | ``"memory"``
    """
    if session_only:
        return "memory"
    if _try_import_keyring() is not None:
        return "keyring"
    if _win_cred_available():
        return "windows_cred"
    return "memory"


def set_secret(
    account_id: str,
    kind: str,
    secret: str,
    *,
    session_only: bool = False,
) -> str:
    """写入凭据并返回目标引用标识（不包含明文）。"""
    target = _target_name(account_id, kind)
    backend = storage_backend(session_only=session_only)
    if backend == "keyring":
        keyring = _try_import_keyring()
        assert keyring is not None
        keyring.set_password(SERVICE_NAME, target, secret)
    elif backend == "windows_cred":
        _win_set_secret(target, secret)
    else:
        _MEMORY_STORE[(account_id, kind)] = secret
    return f"{backend}://{target}"


def get_secret(
    account_id: str,
    kind: str,
    *,
    session_only: bool = False,
) -> Optional[str]:
    """读取凭据；若不存在返回 ``None``。"""
    target = _target_name(account_id, kind)
    backend = storage_backend(session_only=session_only)
    if backend == "keyring":
        keyring = _try_import_keyring()
        assert keyring is not None
        return keyring.get_password(SERVICE_NAME, target)
    if backend == "windows_cred":
        return _win_get_secret(target)
    return _MEMORY_STORE.get((account_id, kind))


def delete_secret(
    account_id: str,
    kind: str,
    *,
    session_only: bool = False,
) -> bool:
    """删除凭据；若存在并已删除返回 ``True``，否则返回 ``False``。"""
    target = _target_name(account_id, kind)
    backend = storage_backend(session_only=session_only)
    if backend == "keyring":
        keyring = _try_import_keyring()
        assert keyring is not None
        if keyring.get_password(SERVICE_NAME, target) is None:
            return False
        keyring.delete_password(SERVICE_NAME, target)
        return True
    if backend == "windows_cred":
        return _win_delete_secret(target)
    return _MEMORY_STORE.pop((account_id, kind), None) is not None

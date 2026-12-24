"""本地敏感信息保护：Windows DPAPI 加密，其他平台使用可识别的编码回退。"""
import base64
import sys

_DPAPI_PREFIX = "dpapi:"
_B64_PREFIX = "b64:"
_ENTROPY = b"WeMark.Secret.v1"


def is_protected(value: str) -> bool:
    return isinstance(value, str) and (
        value.startswith(_DPAPI_PREFIX) or value.startswith(_B64_PREFIX))


def _dpapi_crypt(data: bytes, encrypt: bool) -> bytes:
    import ctypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.c_uint32),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    def _blob(raw: bytes):
        buf = ctypes.create_string_buffer(raw, len(raw))
        return DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob, _in_buf = _blob(data)
    entropy_blob, _ent_buf = _blob(_ENTROPY)
    out_blob = DATA_BLOB()
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    fn.argtypes = [
        ctypes.POINTER(DATA_BLOB), ctypes.c_wchar_p,
        ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.POINTER(DATA_BLOB),
    ]
    fn.restype = ctypes.c_bool
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    ok = fn(ctypes.byref(in_blob), None, ctypes.byref(entropy_blob),
            None, None, 0x01, ctypes.byref(out_blob))
    if not ok:
        raise OSError("DPAPI operation failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def protect(text: str) -> str:
    """把明文敏感信息转换为可落盘字符串。"""
    if not text or is_protected(text):
        return text
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        try:
            enc = _dpapi_crypt(raw, True)
            return _DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")
        except Exception:
            pass
    return _B64_PREFIX + base64.b64encode(raw).decode("ascii")


def unprotect(value: str) -> str:
    """还原 protect() 产生的内容；非受保护文本原样返回。"""
    if not isinstance(value, str) or not is_protected(value):
        return value
    try:
        if value.startswith(_DPAPI_PREFIX):
            raw = base64.b64decode(value[len(_DPAPI_PREFIX):].encode("ascii"))
            return _dpapi_crypt(raw, False).decode("utf-8")
        if value.startswith(_B64_PREFIX):
            raw = base64.b64decode(value[len(_B64_PREFIX):].encode("ascii"))
            return raw.decode("utf-8")
    except Exception:
        return ""
    return ""

import logging
import re
import sys
from pathlib import Path
from logging.handlers import RotatingFileHandler

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)Bearer\s+[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)(api[_-]?key|authorization|x-api-key)(\s*[:=]\s*)[\"']?[^\"'\s,}]+"),
)


def redact_text(text: str) -> str:
    if not isinstance(text, str) or not text:
        return text
    out = text
    out = _SECRET_PATTERNS[0].sub("sk-***REDACTED***", out)
    out = _SECRET_PATTERNS[1].sub("Bearer ***REDACTED***", out)
    out = _SECRET_PATTERNS[2].sub(lambda m: f"{m.group(1)}{m.group(2)}***REDACTED***", out)
    return out


class RedactFilter(logging.Filter):
    def filter(self, record):
        try:
            record.msg = redact_text(str(record.getMessage()))
            record.args = ()
        except Exception:
            pass
        return True


def setup_logger(name="wemark", level=logging.INFO):
    logger = logging.getLogger(name)
    logger.setLevel(level)
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(RedactFilter())
    logger.addHandler(console_handler)

    try:
        log_dir = Path.home() / ".wemark2" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "wemark.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.addFilter(RedactFilter())
        logger.addHandler(file_handler)
    except Exception:
        pass

    return logger


def get_logger(name="wemark"):
    """返回挂在 wemark 根 logger 下的子 logger，使所有模块日志都能写入日志文件。"""
    if name == "wemark" or name.startswith("wemark."):
        return logging.getLogger(name)
    return logging.getLogger(f"wemark.{name}")


try:
    setup_logger()
except Exception:
    pass

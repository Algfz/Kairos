"""简单的屏幕 + 日志文件同步输出工具。"""

from datetime import datetime
from pathlib import Path

_log_file = None
_log_path = None


def init_log(log_dir: Path, prefix: str = 'sync') -> Path:
    """初始化日志文件，返回本次日志的路径。"""
    global _log_file, _log_path

    if _log_file is not None:
        _log_file.close()

    log_dir.mkdir(parents=True, exist_ok=True)
    _log_path = log_dir / f'{prefix}_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log'
    _log_file = open(_log_path, 'a', encoding='utf-8')
    return _log_path


def log(message: str) -> None:
    """在屏幕打印带时间戳的一行，并立即写入日志文件。"""
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    lines = str(message).splitlines() or ['']

    for line in lines:
        text = f'[{ts}] {line}'
        print(text, flush=True)
        if _log_file is not None:
            _log_file.write(text + '\n')
            _log_file.flush()


def close_log() -> None:
    """关闭当前日志文件。"""
    global _log_file, _log_path

    if _log_file is not None:
        _log_file.close()
        _log_file = None
    _log_path = None

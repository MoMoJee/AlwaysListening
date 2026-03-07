import logging
import logging.handlers
import os
import sys
import traceback
from pathlib import Path


class ProjectLogger:
    """项目日志器 - 单例模式，支持文件+控制台双输出"""

    _instance = None
    _initialized = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if not self._initialized:
            self._setup_logger()
            ProjectLogger._initialized = True

    def _setup_logger(self):
        self.project_root = self._get_project_root()
        self.logs_dir = self.project_root / "logs"
        self.logs_dir.mkdir(exist_ok=True)
        self.log_file = self.logs_dir / "application.log"

        self.logger = logging.getLogger("VoiceIntentSystem")
        self.logger.setLevel(logging.DEBUG)

        if not self.logger.handlers:
            self._add_handlers()
            self._setup_formatter()

    @staticmethod
    def _get_project_root() -> Path:
        current_path = Path(os.getcwd())
        for path in [current_path] + list(current_path.parents):
            if any((path / marker).exists() for marker in
                   ['.git', 'requirements.txt', 'pyproject.toml', 'setup.py']):
                return path
        return current_path

    def _add_handlers(self):
        file_handler = logging.handlers.RotatingFileHandler(
            filename=str(self.log_file),
            maxBytes=1 * 1024 * 1024,
            backupCount=10,
            encoding='utf-8'
        )
        file_handler.setLevel(logging.DEBUG)

        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)

        self.logger.addHandler(file_handler)
        self.logger.addHandler(console_handler)
        self.file_handler = file_handler
        self.console_handler = console_handler

    def _setup_formatter(self):
        file_formatter = logging.Formatter(
            fmt='%(asctime)s | %(levelname)-8s | %(source_path)s | %(funcName)s:%(lineno)d | %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        console_formatter = logging.Formatter(
            fmt='%(asctime)s | %(levelname)-8s | %(source_path)s | %(message)s',
            datefmt='%H:%M:%S'
        )
        self.file_handler.setFormatter(file_formatter)
        self.console_handler.setFormatter(console_formatter)

    def _get_caller_path(self) -> str:
        frame = sys._getframe(3)
        caller_file = frame.f_code.co_filename
        try:
            return str(Path(caller_file).relative_to(self.project_root))
        except ValueError:
            return Path(caller_file).name

    def _log(self, level: int, message: str, *args, **kwargs):
        source_path = self._get_caller_path()
        frame = sys._getframe(2)

        record = self.logger.makeRecord(
            name=self.logger.name,
            level=level,
            fn=frame.f_code.co_filename,
            lno=frame.f_lineno,
            msg=message,
            args=args,
            exc_info=kwargs.get('exc_info'),
            func=frame.f_code.co_name,
            extra={'source_path': source_path},
        )
        self.logger.handle(record)

    def debug(self, message: str, *args, **kwargs):
        self._log(logging.DEBUG, message, *args, **kwargs)

    def info(self, message: str, *args, **kwargs):
        self._log(logging.INFO, message, *args, **kwargs)

    def warning(self, message: str, *args, **kwargs):
        self._log(logging.WARNING, message, *args, **kwargs)

    def error(self, message: str, *args, **kwargs):
        self._log(logging.ERROR, message, *args, **kwargs)

    def critical(self, message: str, *args, **kwargs):
        self._log(logging.CRITICAL, message, *args, **kwargs)

    def exception(self, message: str, *args, **kwargs):
        kwargs['exc_info'] = True
        self._log(logging.ERROR, message, *args, **kwargs)


logger = ProjectLogger()

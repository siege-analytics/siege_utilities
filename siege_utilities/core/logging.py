"""
Modern logging system for siege_utilities.
Provides structured logging with proper configuration management.
"""

import logging
import logging.handlers
from pathlib import Path
from typing import Optional, Dict, Union, Generator
from dataclasses import dataclass, field
from contextlib import contextmanager
import sys
from datetime import datetime

# Type aliases for better readability
LogLevel = Union[str, int]
LoggerName = str

# Meta-logger for the logging module itself, so that configuration and
# lifecycle events are observable per writing-code:11. Uses the stdlib
# root chain directly to avoid recursion through LoggerManager.
_meta_logger = logging.getLogger("siege_utilities.logging")

@dataclass
class LoggingConfig:
    """Configuration for logging system."""
    
    # File settings
    log_to_file: bool = False
    log_dir: Path = field(default_factory=lambda: Path("logs"))
    max_bytes: int = 5_000_000  # 5MB
    backup_count: int = 5
    
    # Console settings
    log_to_console: bool = True
    console_level: LogLevel = "INFO"
    
    # File settings
    file_level: LogLevel = "DEBUG"
    
    # Shared logging
    shared_log_file: Optional[Path] = None
    shared_level: LogLevel = "INFO"

class LoggerManager:
    """Manages multiple loggers with consistent configuration."""
    
    def __init__(self):
        """Initialize the logger manager."""
        self._loggers: Dict[LoggerName, logging.Logger] = {}
        self._default_name = "siege_utilities"
        self._shared_config: Optional[LoggingConfig] = None
    
    def configure_shared_logging(self,
                                log_file_path: Optional[Union[str, Path]] = None,
                                level: LogLevel = "INFO",
                                max_bytes: int = 5_000_000,
                                backup_count: int = 5) -> None:
        """
        Configure shared logging for all loggers.

        Args:
            log_file_path: Path to shared log file. If None, configures console-only logging.
            level: Log level for shared file (or console if no file)
            max_bytes: Max file size before rotation
            backup_count: Number of backup files to keep
        """
        if log_file_path is not None:
            log_file = Path(log_file_path)
            from siege_utilities.files.validation import reject_unsafe_new_file_path
            reject_unsafe_new_file_path(log_file)  # #1763: caller-supplied log path + new parents
            log_file.parent.mkdir(parents=True, exist_ok=True)

            self._shared_config = LoggingConfig(
                log_to_file=True,
                log_dir=log_file.parent,
                max_bytes=max_bytes,
                backup_count=backup_count,
                shared_log_file=log_file,
                shared_level=level
            )
        else:
            # Console-only logging
            self._shared_config = LoggingConfig(
                log_to_file=False,
                log_to_console=True,
                console_level=level
            )
        
        # Update existing loggers
        for logger in self._loggers.values():
            self._configure_logger(logger, self._shared_config)

        # Observable signal per writing-code:11: shared-logging configuration
        # is a global side-effect that affects every logger in the process;
        # silent success here is what made misconfiguration debugging hard.
        target = str(self._shared_config.shared_log_file) if self._shared_config.log_to_file else "console"
        _meta_logger.info(
            "configure_shared_logging: target=%s level=%s updated_loggers=%d",
            target, level, len(self._loggers),
        )
    
    def get_logger(self, name: Optional[LoggerName] = None) -> logging.Logger:
        """
        Get or create a logger with the specified name.
        
        Args:
            name: Logger name, uses default if None
            
        Returns:
            Configured logger instance
        """
        if name is None:
            name = self._default_name
        
        if name not in self._loggers:
            self._loggers[name] = self._create_logger(name)
        
        return self._loggers[name]
    
    @staticmethod
    def _remove_siege_handlers(logger: logging.Logger) -> int:
        """Remove only the handlers siege attached (tagged ``_siege_managed``).

        Host-attached handlers on the same stdlib logger are left untouched,
        so configuring a siege logger never destroys a JSON/other handler the
        application added to e.g. ``logging.getLogger("siege_utilities")`` (#1548).
        """
        removed = 0
        for handler in logger.handlers[:]:
            if getattr(handler, "_siege_managed", False):
                handler.close()
                logger.removeHandler(handler)
                removed += 1
        return removed

    def _create_logger(self, name: LoggerName) -> logging.Logger:
        """Get-or-create a logger, configured as a well-behaved library.

        When no shared config is set, the logger only gets a ``NullHandler``
        (stdlib library guidance) and keeps ``propagate=True`` — so it does not
        print on its own (no duplicate output under a host that configured the
        root logger), does not force a DEBUG level onto the host, and does not
        touch handlers the host attached (#1548).
        """
        logger = logging.getLogger(name)

        if self._shared_config is not None:
            self._configure_logger(logger, self._shared_config)
        else:
            has_host_handler = any(
                not getattr(h, "_siege_managed", False) for h in logger.handlers
            )
            has_siege_handler = any(
                getattr(h, "_siege_managed", False) for h in logger.handlers
            )
            if not has_siege_handler:
                null = logging.NullHandler()
                null._siege_managed = True
                logger.addHandler(null)
                # Establish the library default the first time siege takes over
                # this logger: a NullHandler and propagation to the host root
                # (stdlib library guidance). The LEVEL is deliberately left
                # untouched — a freshly created logger is already ``NOTSET``
                # (defers to the root), so we never need to force it, and
                # forcing ``setLevel(NOTSET)`` here clobbered a level the host
                # (or a test via ``caplog.set_level``) had set *before* the
                # logger was first materialised: under a host root raised above
                # WARNING (e.g. a test suite's CRITICAL root) that silenced the
                # library's WARNING records before emission, so ``caplog``
                # captured nothing (#2059/#1548/#2055 regression). A leaked
                # non-default level/propagate from a cleared shared config is
                # restored by ``temporary_logging_config`` on exit, not here. A
                # host that attached its own handler keeps full control.
                if not has_host_handler:
                    logger.propagate = True

        return logger

    def _configure_logger(self, logger: logging.Logger, config: LoggingConfig) -> None:
        """Configure a logger with explicit siege-managed handlers.

        Only siege-managed handlers are replaced; host handlers are preserved.
        When siege attaches its own console/file handler, ``propagate`` is set
        to False so records are not ALSO emitted through the host's root
        handlers (the duplicate-output bug). With nothing to attach, the logger
        keeps a NullHandler and ``propagate=True`` (#1548).
        """
        removed = self._remove_siege_handlers(logger)
        if removed:
            _meta_logger.info(
                "_configure_logger: reconfiguring %r (replaced %d siege handlers, console=%s file=%s)",
                logger.name, removed, config.log_to_console, config.log_to_file,
            )

        attaching = config.log_to_console or config.log_to_file

        # Console handler
        if config.log_to_console:
            console_handler = logging.StreamHandler(sys.stdout)
            console_handler.setLevel(self._parse_log_level(config.console_level))
            console_formatter = logging.Formatter(
                f'[{logger.name}] %(asctime)s %(levelname)s: %(message)s'
            )
            console_handler.setFormatter(console_formatter)
            console_handler._siege_managed = True
            logger.addHandler(console_handler)

        # File handler (individual or shared)
        if config.log_to_file:
            if config.shared_log_file:
                file_handler = self._create_rotating_file_handler(
                    config.shared_log_file,
                    config.max_bytes,
                    config.backup_count,
                    self._parse_log_level(config.shared_level)
                )
            else:
                # Individual file handler
                log_file = config.log_dir / f"{logger.name}_{datetime.now():%Y%m%d_%H%M%S}.log"
                from siege_utilities.files.validation import reject_unsafe_new_directory_names
                reject_unsafe_new_directory_names(config.log_dir)  # #1763: config-supplied log_dir
                config.log_dir.mkdir(parents=True, exist_ok=True)
                
                file_handler = self._create_rotating_file_handler(
                    log_file,
                    config.max_bytes,
                    config.backup_count,
                    self._parse_log_level(config.file_level)
                )

            file_handler._siege_managed = True
            logger.addHandler(file_handler)

        if attaching:
            # The logger level follows the console level when file logging is
            # off (so a WARNING console does not silently run the logger at
            # DEBUG); with file logging it is the min of the enabled sinks so
            # both can emit (#1548 defect 2).
            levels = []
            if config.log_to_console:
                levels.append(self._parse_log_level(config.console_level))
            if config.log_to_file:
                file_level = (config.shared_level if config.shared_log_file
                              else config.file_level)
                levels.append(self._parse_log_level(file_level))
            logger.setLevel(min(levels))
            # propagate is deliberately LEFT at its default (True). The
            # duplicate-output bug (#1548 defect 1) is fixed by the default path
            # attaching only a NullHandler — siege no longer adds a console
            # handler implicitly. Forcing propagate=False here would instead
            # block CHILD loggers (e.g. ``siege_utilities.geo.*``) from reaching
            # the host root and, critically, break every caplog-based test that
            # captures a siege child logger. Keeping propagate=True preserves
            # caplog across the suite regardless of test order.
        else:
            # Nothing to attach: stay a well-behaved library logger.
            if not any(getattr(h, "_siege_managed", False) for h in logger.handlers):
                null = logging.NullHandler()
                null._siege_managed = True
                logger.addHandler(null)

    def _create_rotating_file_handler(self,
                                    log_file: Path,
                                    max_bytes: int,
                                    backup_count: int,
                                    level: int) -> logging.Handler:
        """Create a rotating file handler.

        Raises OSError (or subclass: PermissionError, FileNotFoundError,
        etc.) when the log file cannot be created at *log_file*. An
        earlier version silently substituted a NullHandler on any
        Exception, which made the LOGGING module fail silently for the
        operator who most needs observability -- the misconfiguration
        case. The factory raises; the caller decides how to recover.
        """
        from siege_utilities.files.validation import reject_unsafe_new_file_path
        reject_unsafe_new_file_path(log_file)  # #1763: caller/config-supplied log path
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                log_file,
                maxBytes=max_bytes,
                backupCount=backup_count,
            )
        except OSError as exc:
            raise OSError(
                f"Failed to create rotating file handler for {log_file}. "
                f"Check that {log_file.parent} exists and is writable."
            ) from exc
        handler.setLevel(level)
        handler.setFormatter(logging.Formatter(
            '[%(name)s] %(asctime)s %(levelname)s: %(message)s'
        ))
        return handler
    
    @staticmethod
    def _parse_log_level(level: LogLevel) -> int:
        """Parse a log level name or integer into a logging level constant.

        Validates string names against the real level names
        (``DEBUG``/``INFO``/``WARNING``/``WARN``/``ERROR``/``FATAL``/
        ``CRITICAL``/``NOTSET``). Unknown names (e.g. ``"BASIC_FORMAT"`` or a
        typo like ``"debg"``) raise ``ValueError`` instead of the old silent
        fall-through to INFO, which masked misconfiguration (#1548).
        """
        # bool is an int subclass; reject it so True/False do not become levels.
        if isinstance(level, bool):
            raise ValueError(f"invalid log level: {level!r} (bool is not a level)")
        if isinstance(level, int):
            return level
        if isinstance(level, str):
            name = level.strip().upper()
            mapping = logging.getLevelNamesMapping()
            if name in mapping:
                return mapping[name]
        valid = sorted(n for n in logging.getLevelNamesMapping())
        raise ValueError(
            f"invalid log level {level!r}; expected an int or one of {valid}"
        )
    
    def cleanup_logger(self, name: LoggerName) -> bool:
        """Remove and cleanup a logger."""
        if name in self._loggers:
            logger = self._loggers[name]
            
            # Close all handlers
            for handler in logger.handlers[:]:
                handler.close()
                logger.removeHandler(handler)
            
            del self._loggers[name]
            return True
        
        return False
    
    def cleanup_all_loggers(self) -> None:
        """Cleanup all loggers."""
        names = list(self._loggers.keys())
        for name in names:
            self.cleanup_logger(name)
        # Observable signal per writing-code:11: bulk teardown is otherwise
        # invisible at the process-monitoring layer.
        _meta_logger.info("cleanup_all_loggers: cleaned up %d loggers", len(names))
    
    def set_default_logger_name(self, name: LoggerName) -> None:
        """Set the default logger name."""
        self._default_name = name

# Global logger manager instance
_logger_manager = LoggerManager()

# Convenience functions that use the global manager
def configure_shared_logging(log_file_path: Optional[Union[str, Path]] = None,
                            level: LogLevel = "INFO",
                            max_bytes: int = 5_000_000,
                            backup_count: int = 5) -> None:
    """
    Configure shared logging for all loggers.

    Args:
        log_file_path: Path to shared log file. If None, configures console-only logging.
        level: Log level for logging
        max_bytes: Max file size before rotation (only used with file logging)
        backup_count: Number of backup files to keep (only used with file logging)
    """
    _logger_manager.configure_shared_logging(log_file_path, level, max_bytes, backup_count)

def get_logger(name: Optional[LoggerName] = None) -> logging.Logger:
    """Get a logger instance."""
    return _logger_manager.get_logger(name)

def init_logger(name: LoggerName,
                log_to_file: bool = False,
                log_dir: Union[str, Path] = "logs",
                level: LogLevel = "INFO",
                max_bytes: int = 5_000_000,
                backup_count: int = 5,
                shared_log_file: Optional[Union[str, Path]] = None) -> logging.Logger:
    """
    Initialize a logger with specific configuration.

    .. deprecated::
        The name suggests this function does first-time setup distinct
        from :func:`get_logger`, but both are get-or-create with shared
        config. Prefer :func:`configure_shared_logging` to set the
        shared config and :func:`get_logger` to retrieve loggers; the
        ``init_logger`` shape will be removed in a future release.

    Args:
        name: Logger name
        log_to_file: Whether to log to file
        log_dir: Directory for log files
        level: Log level
        max_bytes: Max file size before rotation
        backup_count: Number of backup files
        shared_log_file: Path to shared log file

    Returns:
        Configured logger instance
    """
    if log_to_file and not shared_log_file:
        import warnings
        warnings.warn(
            "init_logger(log_to_file=True) without shared_log_file has no "
            "effect. Use configure_shared_logging() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
    # For backward compatibility, configure shared logging if specified
    if shared_log_file:
        _logger_manager.configure_shared_logging(
            shared_log_file, level, max_bytes, backup_count
        )
        return _logger_manager.get_logger(name)

    # Honour the requested level for this single logger even without a shared
    # file (#1548 defect 4): attach a siege-managed console handler at `level`
    # and set the logger to it. Previously `level` was ignored unless a shared
    # file was given, so init_logger(name, level="DEBUG") stayed at INFO.
    logger = _logger_manager.get_logger(name)
    _logger_manager._configure_logger(
        logger, LoggingConfig(log_to_console=True, console_level=level, log_to_file=False)
    )
    return logger

def cleanup_logger(name: LoggerName) -> bool:
    """Cleanup a specific logger."""
    return _logger_manager.cleanup_logger(name)

def cleanup_all_loggers() -> None:
    """Cleanup all loggers."""
    _logger_manager.cleanup_all_loggers()

def set_default_logger_name(name: LoggerName) -> None:
    """Set the default logger name."""
    _logger_manager.set_default_logger_name(name)

# Convenience logging functions
def log_debug(message: str, logger_name: Optional[LoggerName] = None) -> None:
    """Log a debug message."""
    get_logger(logger_name).debug(message)

def log_info(message: str, logger_name: Optional[LoggerName] = None) -> None:
    """Log an info message."""
    get_logger(logger_name).info(message)

def log_warning(message: str, logger_name: Optional[LoggerName] = None) -> None:
    """Log a warning message."""
    get_logger(logger_name).warning(message)

def log_error(message: str, logger_name: Optional[LoggerName] = None) -> None:
    """Log an error message."""
    get_logger(logger_name).error(message)

def log_critical(message: str, logger_name: Optional[LoggerName] = None) -> None:
    """Log a critical message."""
    get_logger(logger_name).critical(message)


def parse_log_level(level: LogLevel) -> int:
    """
    Convert a string or numeric level into a logging level constant.

    Args:
        level: String ('DEBUG', 'INFO', etc.) or int (10, 20, etc.)

    Returns:
        Logging level constant
    """
    return LoggerManager._parse_log_level(level)


# Context manager for temporary logging configuration
@contextmanager
def temporary_logging_config(config: LoggingConfig) -> Generator[None, None, None]:
    """Temporarily apply ``config`` to all managed loggers, then restore them.

    Previously this only swapped the manager's ``_shared_config``, so loggers
    that already existed never saw the temporary config and loggers created
    inside the block kept it permanently after exit. Now every managed logger
    is reconfigured on enter and its prior level/propagate/handlers are
    restored on exit; loggers created inside the block are reset to the
    original shared config (#1548 defect 5).
    """
    mgr = _logger_manager
    original_config = mgr._shared_config
    # Snapshot the live state of every currently-managed logger.
    snapshots = {
        name: (lg.level, lg.propagate, lg.handlers[:])
        for name, lg in mgr._loggers.items()
    }
    try:
        mgr._shared_config = config
        for lg in list(mgr._loggers.values()):
            mgr._configure_logger(lg, config)
        yield
    finally:
        mgr._shared_config = original_config
        for name, lg in mgr._loggers.items():
            snap = snapshots.get(name)
            if snap is not None:
                level, propagate, handlers = snap
                # Drop any handlers the temporary config attached, then restore
                # the exact prior handler list / level / propagate.
                mgr._remove_siege_handlers(lg)
                lg.handlers[:] = handlers
                lg.setLevel(level)
                lg.propagate = propagate
            else:
                # Created inside the block: reset to the restored shared config
                # (or the library-default NullHandler state when unconfigured).
                mgr._remove_siege_handlers(lg)
                if original_config is not None:
                    mgr._configure_logger(lg, original_config)
                else:
                    lg.propagate = True
                    if not any(getattr(h, "_siege_managed", False) for h in lg.handlers):
                        null = logging.NullHandler()
                        null._siege_managed = True
                        lg.addHandler(null)

__all__ = [
    'LogLevel',
    'LoggerManager',
    'LoggerName',
    'LoggingConfig',
    'cleanup_all_loggers',
    'cleanup_logger',
    'configure_shared_logging',
    'get_logger',
    'init_logger',
    'log_critical',
    'log_debug',
    'log_error',
    'log_info',
    'log_warning',
    'parse_log_level',
    'set_default_logger_name',
    'temporary_logging_config',
]
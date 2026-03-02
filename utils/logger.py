"""
Logging Configuration
"""
import io
import logging
import os
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
import colorlog

from config import settings

# ---------- Windows UTF-8 fix ----------
# Default console encoding on Windows is cp1252, which cannot encode
# Unicode arrows / emoji used in log messages.  Force UTF-8.
if sys.platform == "win32":
    for _std in ("stdout", "stderr"):
        _stream = getattr(sys, _std, None)
        if _stream and hasattr(_stream, "buffer"):
            try:
                _wrapped = io.TextIOWrapper(
                    _stream.buffer, encoding="utf-8", errors="replace",
                    line_buffering=True,
                )
                setattr(sys, _std, _wrapped)
            except Exception:
                pass  # Already wrapped or non-standard stream


def get_logger(name: str) -> logging.Logger:
    """Get a configured logger instance"""
    
    logger = logging.getLogger(name)
    
    # Only configure if not already configured
    if not logger.handlers:
        logger.setLevel(getattr(logging, settings.LOG_LEVEL, logging.INFO))
        
        # Console handler with colors (UTF-8 safe via sys.stderr fix above)
        console_handler = colorlog.StreamHandler(stream=sys.stderr)
        console_handler.setLevel(logging.INFO)
        
        console_format = colorlog.ColoredFormatter(
            "%(log_color)s%(asctime)s | %(levelname)-8s | %(name)s | %(message)s%(reset)s",
            datefmt="%H:%M:%S",
            log_colors={
                'DEBUG': 'cyan',
                'INFO': 'green',
                'WARNING': 'yellow',
                'ERROR': 'red',
                'CRITICAL': 'red,bg_white',
            }
        )
        console_handler.setFormatter(console_format)
        logger.addHandler(console_handler)
        
        # File handler
        if settings.LOG_TO_FILE:
            log_dir = os.path.dirname(settings.LOG_FILE_PATH)
            if log_dir:
                os.makedirs(log_dir, exist_ok=True)
            
            file_handler = RotatingFileHandler(
                settings.LOG_FILE_PATH,
                maxBytes=10 * 1024 * 1024,  # 10 MB
                backupCount=5,
                encoding="utf-8",
            )
            file_handler.setLevel(logging.DEBUG)
            
            file_format = logging.Formatter(
                "%(asctime)s | %(levelname)-8s | %(name)s | %(funcName)s:%(lineno)d | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S"
            )
            file_handler.setFormatter(file_format)
            logger.addHandler(file_handler)
    
    return logger


class TradeLogger:
    """Specialized logger for trade records"""
    
    def __init__(self):
        self.logger = get_logger("trades")
        self.trade_file = "logs/trades.log"
        
        # Ensure trade log directory exists
        os.makedirs(os.path.dirname(self.trade_file), exist_ok=True)
    
    def log_trade(
        self,
        symbol: str,
        action: str,
        side: str,
        quantity: float,
        price: float,
        pnl: float = None,
        reason: str = ""
    ):
        """Log a trade action"""
        timestamp = datetime.now().isoformat()
        
        message = f"{action} | {symbol} | {side} | Qty: {quantity} | Price: {price}"
        if pnl is not None:
            message += f" | PnL: ${pnl:.2f}"
        if reason:
            message += f" | Reason: {reason}"
        
        self.logger.info(message)
        
        # Also write to dedicated trade log
        with open(self.trade_file, 'a') as f:
            f.write(f"{timestamp} | {message}\n")
    
    def log_signal(self, symbol: str, signal_type: str, strength: float, reasons: list):
        """Log a trading signal"""
        self.logger.info(
            f"SIGNAL | {symbol} | {signal_type} | Strength: {strength:.2f} | "
            f"Reasons: {', '.join(reasons[:3])}"
        )

"""
Logging Configuration
"""
import logging
import os
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
import colorlog

from config import settings


class SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that handles Windows file-lock errors gracefully.

    On Windows, if another process (e.g. the dashboard) has the log file open,
    os.rename() during rotation raises PermissionError.  This subclass catches
    that error and simply continues writing to the current file instead of
    crashing or spamming tracebacks.
    """

    def doRollover(self):
        try:
            super().doRollover()
        except PermissionError:
            # Another process holds the file – skip rotation this time.
            # The next write that exceeds maxBytes will retry.
            pass


def get_logger(name: str) -> logging.Logger:
    """Get a configured logger instance"""
    
    logger = logging.getLogger(name)
    
    # Only configure if not already configured
    if not logger.handlers:
        logger.setLevel(getattr(logging, settings.LOG_LEVEL, logging.INFO))
        
        # Console handler with colors
        console_handler = colorlog.StreamHandler()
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
        
        # File handler (Windows-safe rotation)
        if settings.LOG_TO_FILE:
            log_dir = os.path.dirname(settings.LOG_FILE_PATH)
            if log_dir:
                os.makedirs(log_dir, exist_ok=True)
            
            file_handler = SafeRotatingFileHandler(
                settings.LOG_FILE_PATH,
                maxBytes=10 * 1024 * 1024,  # 10 MB
                backupCount=5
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

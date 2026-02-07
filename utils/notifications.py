"""
Telegram Notification Module
"""
import asyncio
from typing import Optional
from telegram import Bot
from telegram.error import TelegramError

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


class TelegramNotifier:
    """Send notifications via Telegram"""
    
    def __init__(self):
        self.enabled = settings.TELEGRAM_ENABLED
        self.bot_token = settings.TELEGRAM_BOT_TOKEN
        self.chat_id = settings.TELEGRAM_CHAT_ID
        self.bot: Optional[Bot] = None
        
        if self.enabled and self.bot_token:
            self.bot = Bot(token=self.bot_token)
            logger.info("Telegram notifications enabled")
        else:
            logger.info("Telegram notifications disabled")
    
    async def _send_message_async(self, message: str, parse_mode: str = "HTML"):
        """Send message asynchronously"""
        if not self.bot or not self.chat_id:
            return
        
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=message,
                parse_mode=parse_mode
            )
        except TelegramError as e:
            logger.error(f"Failed to send Telegram message: {e}")
    
    def send_message(self, message: str, parse_mode: str = "HTML"):
        """Send a message (sync wrapper)"""
        if not self.enabled:
            return
        
        try:
            asyncio.run(self._send_message_async(message, parse_mode))
        except Exception as e:
            logger.error(f"Error sending Telegram message: {e}")
    
    def send_trade_opened(
        self,
        symbol: str,
        side: str,
        quantity: float,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        leverage: int
    ):
        """Send notification for opened trade"""
        emoji = "🟢" if side == "LONG" else "🔴"
        
        message = f"""
{emoji} <b>NEW TRADE OPENED</b>

📊 <b>Symbol:</b> {symbol}
📈 <b>Side:</b> {side}
💰 <b>Quantity:</b> {quantity}
💵 <b>Entry Price:</b> ${entry_price:,.2f}
🛑 <b>Stop Loss:</b> ${stop_loss:,.2f}
🎯 <b>Take Profit:</b> ${take_profit:,.2f}
⚡ <b>Leverage:</b> {leverage}x
"""
        self.send_message(message)
    
    def send_trade_closed(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        exit_price: float,
        pnl: float,
        pnl_pct: float,
        reason: str
    ):
        """Send notification for closed trade"""
        emoji = "✅" if pnl > 0 else "❌"
        
        message = f"""
{emoji} <b>TRADE CLOSED</b>

📊 <b>Symbol:</b> {symbol}
📈 <b>Side:</b> {side}
💵 <b>Entry:</b> ${entry_price:,.2f}
💵 <b>Exit:</b> ${exit_price:,.2f}
💰 <b>PnL:</b> ${pnl:,.2f} ({pnl_pct:+.2f}%)
📝 <b>Reason:</b> {reason}
"""
        self.send_message(message)
    
    def send_daily_report(self, report: dict):
        """Send daily performance report"""
        pnl = report.get('pnl', 0)
        emoji = "📈" if pnl >= 0 else "📉"
        
        message = f"""
{emoji} <b>DAILY REPORT</b>

📅 <b>Date:</b> {report.get('date', 'N/A')}
💵 <b>Starting Balance:</b> ${report.get('starting_balance', 0):,.2f}
💰 <b>Current Balance:</b> ${report.get('current_balance', 0):,.2f}
📊 <b>PnL:</b> ${pnl:,.2f} ({report.get('pnl_pct', 0):+.2f}%)

📈 <b>Trades:</b> {report.get('trades', 0)}
✅ <b>Wins:</b> {report.get('wins', 0)}
❌ <b>Losses:</b> {report.get('losses', 0)}
🎯 <b>Win Rate:</b> {report.get('win_rate', 0):.1f}%
📉 <b>Max Drawdown:</b> {report.get('max_drawdown', 0):.2f}%
"""
        self.send_message(message)
    
    def send_error(self, error_message: str):
        """Send error notification"""
        message = f"""
⚠️ <b>ERROR</b>

{error_message}
"""
        self.send_message(message)
    
    def send_warning(self, warning_message: str):
        """Send warning notification"""
        message = f"""
🟡 <b>WARNING</b>

{warning_message}
"""
        self.send_message(message)
    
    def send_bot_started(self, capital: float, pairs: list):
        """Send notification when bot starts"""
        message = f"""
🤖 <b>TRADING BOT STARTED</b>

💰 <b>Capital:</b> ${capital:,.2f}
📊 <b>Trading Pairs:</b> {', '.join(pairs)}
⚙️ <b>Leverage:</b> {settings.LEVERAGE}x
🎯 <b>Risk/Trade:</b> {settings.RISK_PER_TRADE}%
"""
        self.send_message(message)
    
    def send_regime_change(self, old_regime: str, new_regime: str, btc_price: float,
                            allow_longs: bool, allow_shorts: bool, size_pct: float):
        """Send notification when market regime changes"""
        emoji_map = {
            'BEAR': '🐻', 'BULL': '🐂', 'SIDEWAYS': '↔️', 'VOLATILE': '🌪️', 'UNKNOWN': '❓'
        }
        emoji = emoji_map.get(new_regime, '❓')
        
        message = f"""
{emoji} <b>REGIME CHANGE</b>

🔄 <b>{old_regime} → {new_regime}</b>
💲 <b>BTC:</b> ${btc_price:,.0f}
📈 <b>Longs:</b> {'✅ Allowed' if allow_longs else '❌ Blocked'}
📉 <b>Shorts:</b> {'✅ Allowed' if allow_shorts else '❌ Blocked'}
📏 <b>Position Size:</b> {size_pct:.0%}
"""
        self.send_message(message)
    
    def send_bot_stopped(self, reason: str = "Manual"):
        """Send notification when bot stops"""
        message = f"""
🛑 <b>TRADING BOT STOPPED</b>

📝 <b>Reason:</b> {reason}
"""
        self.send_message(message)

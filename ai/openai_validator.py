"""
OpenAI GPT Signal Validator
Uses GPT to double-check trading signals before execution
"""
import json
from typing import Optional, Dict
try:
    from openai import OpenAI
    HAS_OPENAI = True
except ImportError:
    HAS_OPENAI = False
    OpenAI = None

from config import settings
from strategies import TradingSignal, SignalType
from utils.logger import get_logger

logger = get_logger(__name__)


class AISignalValidator:
    """
    Uses OpenAI GPT to validate and confirm trading signals.
    Acts as a second opinion before executing trades.
    """
    
    def __init__(self):
        self.enabled = bool(settings.OPENAI_API_KEY) and HAS_OPENAI
        self.client = None
        self.model = settings.OPENAI_MODEL
        
        if self.enabled:
            self.client = OpenAI(api_key=settings.OPENAI_API_KEY)
            logger.info(f"AI Validator initialized with model: {self.model}")
        elif not HAS_OPENAI:
            logger.warning("AI Validator disabled - openai package not installed")
        else:
            logger.warning("AI Validator disabled - no OpenAI API key")
    
    def validate_signal(
        self,
        signal: TradingSignal,
        market_data: Dict,
        funding_rate: float = None,
        recent_trades: list = None
    ) -> Dict:
        """
        Validate a trading signal using GPT
        
        Args:
            signal: The trading signal to validate
            market_data: Current market indicators
            funding_rate: Current funding rate
            recent_trades: Recent trade history for context
        
        Returns:
            Dict with 'approved', 'confidence', 'reasoning', 'suggestions'
        """
        if not self.enabled:
            return {
                'approved': True,
                'confidence': 1.0,
                'reasoning': 'AI validation disabled',
                'suggestions': [],
                'risk_assessment': 'N/A'
            }
        
        try:
            # Build the prompt
            prompt = self._build_validation_prompt(
                signal, market_data, funding_rate, recent_trades
            )
            
            # Call GPT
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": self._get_system_prompt()
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                temperature=0.3,  # Lower temperature for more consistent analysis
                max_tokens=1000,
                response_format={"type": "json_object"}
            )
            
            # Parse response
            result = json.loads(response.choices[0].message.content)
            
            logger.info(
                f"AI Validation for {signal.symbol}: "
                f"{'APPROVED' if result.get('approved') else 'REJECTED'} "
                f"(confidence: {result.get('confidence', 0):.0%})"
            )
            
            if result.get('reasoning'):
                logger.info(f"AI Reasoning: {result['reasoning'][:200]}")
            
            return result
            
        except Exception as e:
            logger.error(f"AI validation error: {e}")
            # On error, default to approving (don't block trades due to AI issues)
            return {
                'approved': True,
                'confidence': 0.5,
                'reasoning': f'AI validation failed: {str(e)}',
                'suggestions': [],
                'risk_assessment': 'Unknown'
            }
    
    def _get_system_prompt(self) -> str:
        """Get the system prompt for GPT"""
        return """You are an expert cryptocurrency futures trader and risk analyst. 
Your job is to validate trading signals before execution.

You must analyze the provided signal and market data, then decide whether to APPROVE or REJECT the trade.

Consider:
1. Technical indicator alignment
2. Risk/reward ratio
3. Market conditions and volatility
4. Funding rate (for perpetual futures)
5. Recent trade performance
6. Potential risks and red flags

Be conservative - only approve high-confidence setups. It's better to miss a trade than take a bad one.

ALWAYS respond in JSON format with this structure:
{
    "approved": true/false,
    "confidence": 0.0-1.0,
    "reasoning": "Your detailed analysis",
    "suggestions": ["suggestion1", "suggestion2"],
    "risk_assessment": "LOW/MEDIUM/HIGH/VERY HIGH",
    "adjusted_stop_loss": null or price,
    "adjusted_take_profit": null or price,
    "position_size_adjustment": 1.0 (multiplier, e.g., 0.5 for half size)
}"""
    
    def _build_validation_prompt(
        self,
        signal: TradingSignal,
        market_data: Dict,
        funding_rate: float,
        recent_trades: list
    ) -> str:
        """Build the validation prompt with all context"""
        
        # Format recent trades
        trades_summary = "No recent trades"
        if recent_trades:
            wins = sum(1 for t in recent_trades if t.get('pnl', 0) > 0)
            losses = len(recent_trades) - wins
            total_pnl = sum(t.get('pnl', 0) for t in recent_trades)
            trades_summary = f"{len(recent_trades)} trades, {wins}W/{losses}L, Total PnL: ${total_pnl:.2f}"
        
        prompt = f"""
## TRADING SIGNAL TO VALIDATE

**Symbol:** {signal.symbol}
**Signal Type:** {signal.signal_type.name}
**Signal Strength:** {signal.strength:.2%}
**Entry Price:** ${signal.entry_price:,.2f}
**Stop Loss:** ${signal.stop_loss:,.2f}
**Take Profit:** ${signal.take_profit:,.2f}

### Signal Reasons:
{chr(10).join(f"- {r}" for r in signal.reasons)}

## CURRENT MARKET DATA

**Price:** ${market_data.get('close', 0):,.2f}
**RSI:** {market_data.get('rsi', 0):.1f}
**MACD Histogram:** {market_data.get('macd_hist', 0):.4f}
**Bollinger Position:** {market_data.get('bb_position', 0):.2%} (0=lower band, 1=upper band)
**ATR %:** {market_data.get('atr_pct', 0):.2f}%
**Volume Ratio:** {market_data.get('volume_ratio', 0):.2f}x average
**ADX (Trend Strength):** {market_data.get('adx', 0):.1f}
**Trend:** {market_data.get('trend', 0)} (1=up, -1=down, 0=neutral)

**Funding Rate:** {funding_rate:.4%} (positive = longs pay shorts)

## RECENT PERFORMANCE
{trades_summary}

## RISK PARAMETERS
- Max Risk Per Trade: {settings.RISK_PER_TRADE}%
- Leverage: {settings.LEVERAGE}x
- Stop Loss Distance: {abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 100:.2f}%
- Risk/Reward Ratio: {abs(signal.take_profit - signal.entry_price) / abs(signal.stop_loss - signal.entry_price):.2f}

## YOUR TASK
Analyze this signal and decide whether to APPROVE or REJECT it.
If the setup looks weak, has conflicting signals, or the risk is too high, REJECT it.
Only APPROVE high-confidence setups with good risk/reward.

Respond in JSON format as specified.
"""
        return prompt
    
    def get_market_analysis(self, symbol: str, market_data: Dict) -> str:
        """
        Get a general market analysis from GPT
        
        Returns:
            String with market analysis and outlook
        """
        if not self.enabled:
            return "AI analysis disabled"
        
        try:
            prompt = f"""
Provide a brief market analysis for {symbol} based on these indicators:

- Price: ${market_data.get('close', 0):,.2f}
- RSI: {market_data.get('rsi', 0):.1f}
- MACD: {market_data.get('macd_hist', 0):.4f}
- BB Position: {market_data.get('bb_position', 0):.2%}
- ADX: {market_data.get('adx', 0):.1f}
- Trend: {market_data.get('trend', 0)}

Give a 2-3 sentence analysis of the current market condition and short-term outlook.
"""
            
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "You are a crypto market analyst. Be concise."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.5,
                max_tokens=200
            )
            
            return response.choices[0].message.content
            
        except Exception as e:
            logger.error(f"Market analysis error: {e}")
            return f"Analysis unavailable: {e}"
    
    def assess_risk_level(self, positions: list, daily_pnl: float) -> Dict:
        """
        Get AI assessment of current risk exposure
        
        Args:
            positions: List of open positions
            daily_pnl: Current daily P&L
        
        Returns:
            Risk assessment dict
        """
        if not self.enabled or not positions:
            return {'risk_level': 'LOW', 'advice': 'No open positions'}
        
        try:
            positions_text = "\n".join([
                f"- {p['symbol']}: {p['side']} @ ${p['entry_price']:,.2f}, "
                f"PnL: ${p.get('unrealized_pnl', 0):.2f}"
                for p in positions
            ])
            
            prompt = f"""
Assess the risk level of this trading portfolio:

Open Positions:
{positions_text}

Daily P&L: ${daily_pnl:.2f}
Daily Loss Limit: {settings.DAILY_LOSS_LIMIT_PCT}%

Respond in JSON:
{{"risk_level": "LOW/MEDIUM/HIGH/CRITICAL", "advice": "brief advice"}}
"""
            
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": "You are a risk manager. Be concise. Respond in JSON."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.3,
                max_tokens=150,
                response_format={"type": "json_object"}
            )
            
            return json.loads(response.choices[0].message.content)
            
        except Exception as e:
            logger.error(f"Risk assessment error: {e}")
            return {'risk_level': 'UNKNOWN', 'advice': str(e)}

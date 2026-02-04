"""
NEWS FILTER - Fundamental Analysis Module
================================================================================
Fetches economic calendar and filters high-impact news events to pause 
trading during volatile periods. Uses hardcoded fallback when API fails.
================================================================================
"""

import requests
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
import logging

logger = logging.getLogger(__name__)


class NewsImpact(Enum):
    HIGH = 3
    MEDIUM = 2
    LOW = 1
    NONE = 0


@dataclass
class NewsEvent:
    timestamp: datetime
    currency: str
    event: str
    impact: NewsImpact
    forecast: Optional[str] = None
    previous: Optional[str] = None
    actual: Optional[str] = None
    
    def is_crypto_relevant(self) -> bool:
        crypto_relevant = ['USD', 'EUR', 'CNY', 'JPY', 'GBP']
        return self.currency in crypto_relevant


@dataclass 
class TradingWindow:
    can_trade: bool
    reason: str
    resume_time: Optional[datetime] = None
    events_blocking: List[NewsEvent] = field(default_factory=list)


HIGH_IMPACT_KEYWORDS = [
    'fomc', 'fed rate', 'interest rate', 'federal reserve',
    'ecb rate', 'boe rate', 'rate decision', 'monetary policy',
    'cpi', 'inflation', 'consumer price', 'ppi', 'producer price',
    'nfp', 'non-farm', 'employment change', 'unemployment rate',
    'gdp', 'retail sales', 'ism manufacturing', 'ism services',
    'powell', 'lagarde', 'bailey', 'speaks', 'testimony'
]


class NewsFilter:
    """Filters trading based on economic calendar and news events."""
    
    def __init__(self, 
                 pause_before_high: int = 30,
                 pause_after_high: int = 15,
                 pause_before_medium: int = 10,
                 pause_after_medium: int = 5):
        
        self.pause_before_high = timedelta(minutes=pause_before_high)
        self.pause_after_high = timedelta(minutes=pause_after_high)
        self.pause_before_medium = timedelta(minutes=pause_before_medium)
        self.pause_after_medium = timedelta(minutes=pause_after_medium)
        
        self.events: List[NewsEvent] = []
        self.last_fetch: Optional[datetime] = None
        self.cache_duration = timedelta(hours=6)
        
        # Load hardcoded events immediately
        self._load_hardcoded_events()
        
    def _load_hardcoded_events(self):
        """Load hardcoded high-impact events for 2026"""
        hardcoded = [
            # February 2026
            ("2026-02-05 12:00", "BOE Rate Decision", "GBP", NewsImpact.HIGH),
            ("2026-02-05 13:15", "ECB Rate Decision", "EUR", NewsImpact.HIGH),
            ("2026-02-05 13:45", "ECB Press Conference", "EUR", NewsImpact.HIGH),
            ("2026-02-06 08:30", "US Non-Farm Payrolls", "USD", NewsImpact.HIGH),
            ("2026-02-06 08:30", "US Unemployment Rate", "USD", NewsImpact.HIGH),
            ("2026-02-12 08:30", "US CPI (Inflation)", "USD", NewsImpact.HIGH),
            ("2026-02-13 08:30", "US PPI", "USD", NewsImpact.MEDIUM),
            ("2026-02-19 14:00", "FOMC Minutes", "USD", NewsImpact.HIGH),
            # March 2026
            ("2026-03-06 08:30", "US Non-Farm Payrolls", "USD", NewsImpact.HIGH),
            ("2026-03-11 08:30", "US CPI (Inflation)", "USD", NewsImpact.HIGH),
            ("2026-03-18 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
            ("2026-03-18 14:30", "Fed Chair Powell Speaks", "USD", NewsImpact.HIGH),
            # FOMC Meetings 2026
            ("2026-01-28 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
            ("2026-05-06 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
            ("2026-06-17 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
            ("2026-07-29 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
            ("2026-09-16 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
            ("2026-11-04 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
            ("2026-12-16 14:00", "FOMC Rate Decision", "USD", NewsImpact.HIGH),
        ]
        
        for dt_str, title, currency, impact in hardcoded:
            try:
                timestamp = datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
                self.events.append(NewsEvent(
                    timestamp=timestamp,
                    currency=currency,
                    event=title,
                    impact=impact
                ))
            except Exception as e:
                logger.warning(f"Failed to parse hardcoded event: {e}")
        
        logger.info(f"Loaded {len(self.events)} hardcoded events")
        
    def fetch_calendar(self) -> bool:
        """Fetch economic calendar from ForexFactory API"""
        try:
            url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
            response = requests.get(url, timeout=10, headers={
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'
            })
            
            if response.status_code == 200:
                content_type = response.headers.get('Content-Type', '')
                if 'application/json' in content_type:
                    data = response.json()
                    if isinstance(data, list) and len(data) > 0:
                        parsed = self._parse_ff_calendar(data)
                        self.events.extend(parsed)
                        self.last_fetch = datetime.now()
                        logger.info(f"Fetched {len(parsed)} events from API")
                        return True
                else:
                    logger.warning("API returned non-JSON (rate limited?)")
                
        except Exception as e:
            logger.warning(f"API fetch failed: {e}")
        
        self.last_fetch = datetime.now()
        return len(self.events) > 0

    def _parse_ff_calendar(self, data: List[Dict]) -> List[NewsEvent]:
        """Parse ForexFactory JSON format"""
        events = []
        
        for item in data:
            try:
                date_str = item.get('date', '')
                if not date_str:
                    continue
                
                # Parse ISO 8601 format
                if 'T' in date_str:
                    timestamp = datetime.fromisoformat(date_str).replace(tzinfo=None)
                else:
                    timestamp = datetime.strptime(date_str, "%Y-%m-%d")
                
                impact = self._classify_impact(
                    item.get('impact', 'Low'), 
                    item.get('title', '')
                )
                
                event = NewsEvent(
                    timestamp=timestamp,
                    currency=item.get('country', 'USD'),
                    event=item.get('title', ''),
                    impact=impact,
                    forecast=item.get('forecast'),
                    previous=item.get('previous')
                )
                events.append(event)
                
            except Exception:
                continue
                
        return events
    
    def _classify_impact(self, impact_str: str, event_title: str) -> NewsImpact:
        event_lower = event_title.lower()
        
        if any(kw in event_lower for kw in HIGH_IMPACT_KEYWORDS):
            return NewsImpact.HIGH
        
        impact_str = impact_str.lower()
        if 'high' in impact_str:
            return NewsImpact.HIGH
        elif 'medium' in impact_str:
            return NewsImpact.MEDIUM
            
        return NewsImpact.LOW
    
    def refresh_if_needed(self):
        if self.last_fetch is None:
            self.fetch_calendar()
        elif datetime.now() - self.last_fetch > self.cache_duration:
            self.fetch_calendar()
    
    def can_trade(self, check_time: datetime = None) -> TradingWindow:
        self.refresh_if_needed()
        
        now = check_time or datetime.now()
        blocking_events = []
        earliest_resume = None
        
        for event in self.events:
            if not event.is_crypto_relevant():
                continue
                
            if event.impact == NewsImpact.HIGH:
                pause_before = self.pause_before_high
                pause_after = self.pause_after_high
            elif event.impact == NewsImpact.MEDIUM:
                pause_before = self.pause_before_medium
                pause_after = self.pause_after_medium
            else:
                continue
            
            event_start = event.timestamp - pause_before
            event_end = event.timestamp + pause_after
            
            if event_start <= now <= event_end:
                blocking_events.append(event)
                if earliest_resume is None or event_end > earliest_resume:
                    earliest_resume = event_end
        
        if blocking_events:
            blocking_events.sort(key=lambda x: x.impact.value, reverse=True)
            main_event = blocking_events[0]
            
            return TradingWindow(
                can_trade=False,
                reason=f"HIGH IMPACT: {main_event.event} ({main_event.currency})",
                resume_time=earliest_resume,
                events_blocking=blocking_events
            )
        
        return TradingWindow(
            can_trade=True,
            reason="Clear to trade",
            events_blocking=[]
        )
    
    def get_upcoming_events(self, hours_ahead: int = 24) -> List[NewsEvent]:
        self.refresh_if_needed()
        
        now = datetime.now()
        cutoff = now + timedelta(hours=hours_ahead)
        
        upcoming = [
            e for e in self.events
            if now <= e.timestamp <= cutoff
            and e.impact in [NewsImpact.HIGH, NewsImpact.MEDIUM]
            and e.is_crypto_relevant()
        ]
        
        upcoming.sort(key=lambda x: x.timestamp)
        return upcoming
    
    def get_todays_schedule(self) -> str:
        self.refresh_if_needed()
        
        today = datetime.now().date()
        todays_events = [
            e for e in self.events
            if e.timestamp.date() == today
            and e.is_crypto_relevant()
        ]
        
        if not todays_events:
            return "No major events today - Clear to trade!"
        
        todays_events.sort(key=lambda x: x.timestamp)
        
        lines = ["TODAY'S ECONOMIC CALENDAR:", "=" * 50]
        for event in todays_events:
            impact = "[HIGH]" if event.impact == NewsImpact.HIGH else "[MED]" if event.impact == NewsImpact.MEDIUM else "[LOW]"
            time_str = event.timestamp.strftime("%H:%M")
            lines.append(f"{impact} {time_str} | {event.currency} | {event.event}")
        
        return "\n".join(lines)


def is_safe_to_trade() -> Tuple[bool, str]:
    """Quick check if it's safe to trade right now"""
    nf = NewsFilter()
    window = nf.can_trade()
    return window.can_trade, window.reason

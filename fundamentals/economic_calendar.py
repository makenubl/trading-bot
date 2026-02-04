"""
ECONOMIC CALENDAR - Hardcoded Major Events
================================================================================
Backup calendar when API fails. Contains known events for 2026.
================================================================================
"""

from datetime import datetime, timedelta
from typing import List, Dict, Tuple
from enum import Enum


class EventImpact(Enum):
    HIGH = 3
    MEDIUM = 2
    LOW = 1


# FOMC 2026 Meeting Schedule (2pm ET = 19:00 UTC)
FOMC_2026_DATES = [
    datetime(2026, 1, 28, 19, 0),
    datetime(2026, 3, 18, 19, 0),
    datetime(2026, 5, 6, 19, 0),
    datetime(2026, 6, 17, 19, 0),
    datetime(2026, 7, 29, 19, 0),
    datetime(2026, 9, 16, 19, 0),
    datetime(2026, 11, 4, 19, 0),
    datetime(2026, 12, 16, 19, 0),
]


class EconomicCalendar:
    """Hardcoded economic calendar as fallback."""
    
    def __init__(self):
        self.special_events: List[Dict] = []
        self._add_fomc_meetings()
        self._add_special_events_2026()
    
    def _add_fomc_meetings(self):
        """Add FOMC meetings to special events"""
        for date in FOMC_2026_DATES:
            self.special_events.append({
                'timestamp': date,
                'name': 'FOMC Rate Decision',
                'currency': 'USD',
                'impact': EventImpact.HIGH,
                'pause_before': 60,
                'pause_after': 30
            })
    
    def _add_special_events_2026(self):
        """Add known special events for 2026"""
        special = [
            # February 2026
            {'timestamp': datetime(2026, 2, 4, 18, 15), 'name': 'US ADP Employment', 'currency': 'USD', 'impact': EventImpact.MEDIUM},
            {'timestamp': datetime(2026, 2, 4, 20, 0), 'name': 'US ISM Services PMI', 'currency': 'USD', 'impact': EventImpact.HIGH},
            {'timestamp': datetime(2026, 2, 5, 17, 0), 'name': 'BOE Rate Decision', 'currency': 'GBP', 'impact': EventImpact.HIGH},
            {'timestamp': datetime(2026, 2, 5, 18, 15), 'name': 'ECB Rate Decision', 'currency': 'EUR', 'impact': EventImpact.HIGH},
            {'timestamp': datetime(2026, 2, 6, 13, 30), 'name': 'US Non-Farm Payrolls', 'currency': 'USD', 'impact': EventImpact.HIGH},
        ]
        
        for event in special:
            if 'pause_before' not in event:
                event['pause_before'] = 30 if event['impact'] == EventImpact.HIGH else 10
            if 'pause_after' not in event:
                event['pause_after'] = 15 if event['impact'] == EventImpact.HIGH else 5
            self.special_events.append(event)
    
    def is_blackout_period(self) -> Tuple[bool, str, datetime, datetime]:
        """Check if we're currently in a blackout period"""
        now = datetime.now()
        
        for event in self.special_events:
            pause_before = timedelta(minutes=event.get('pause_before', 30))
            pause_after = timedelta(minutes=event.get('pause_after', 15))
            
            start = event['timestamp'] - pause_before
            end = event['timestamp'] + pause_after
            
            if start <= now <= end:
                return (True, event['name'], event['timestamp'], end)
        
        return (False, None, None, None)
    
    def get_next_event(self) -> Dict:
        """Get the next upcoming event"""
        now = datetime.now()
        future_events = [e for e in self.special_events if e['timestamp'] > now]
        
        if not future_events:
            return None
        
        return min(future_events, key=lambda x: x['timestamp'])
    
    def get_todays_events(self) -> List[Dict]:
        """Get all events for today"""
        today = datetime.now().date()
        return [e for e in self.special_events if e['timestamp'].date() == today]

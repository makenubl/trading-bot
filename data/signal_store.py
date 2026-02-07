"""
Async Signal Store - Kafka-like queue for non-blocking datapoint storage
Uses a background thread to write signals to SQLite without impacting trading performance
"""
import sqlite3
import json
import queue
import threading
import os
from datetime import datetime
from typing import Dict, Optional, Any
from contextlib import contextmanager

DB_PATH = os.path.join(os.path.dirname(__file__), 'trading_bot.db')

# Thread-safe queue for signal datapoints
_signal_queue = queue.Queue(maxsize=10000)
_worker_thread = None
_shutdown_event = threading.Event()


def init_signal_tables():
    """Create signal analysis tables if they don't exist"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    # Signal datapoints - captures every signal evaluation
    cursor.execute('''CREATE TABLE IF NOT EXISTS signal_datapoints (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        symbol TEXT NOT NULL,
        price REAL,
        rsi REAL,
        macd_hist REAL,
        trend INTEGER,
        adx REAL,
        bb_position REAL,
        volume_ratio REAL,
        price_change_1h REAL,
        long_score REAL,
        short_score REAL,
        is_bear_market INTEGER,
        is_volatile INTEGER,
        signal_type TEXT,
        signal_strength REAL,
        htf_trend INTEGER,
        htf_rsi REAL,
        was_taken INTEGER DEFAULT 0,
        rejection_reason TEXT
    )''')
    
    # HTF rejections - for analyzing filter effectiveness
    cursor.execute('''CREATE TABLE IF NOT EXISTS htf_rejections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        symbol TEXT NOT NULL,
        signal_type TEXT,
        signal_strength REAL,
        htf_trend INTEGER,
        htf_rsi REAL,
        htf_rsi_prev REAL,
        rejection_reason TEXT,
        price_at_rejection REAL,
        price_after_1h REAL,  -- Filled later for analysis
        would_have_won INTEGER  -- Filled later for analysis
    )''')
    
    # Create indexes for fast queries
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_signals_symbol ON signal_datapoints(symbol)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_signals_time ON signal_datapoints(timestamp)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_rejections_time ON htf_rejections(timestamp)')
    
    conn.commit()
    conn.close()
    print("✅ Signal analysis tables initialized")


def _worker():
    """Background worker that processes the queue and writes to DB"""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    batch = []
    batch_size = 50  # Write in batches for efficiency
    
    while not _shutdown_event.is_set():
        try:
            # Wait for items with timeout to allow shutdown check
            item = _signal_queue.get(timeout=1.0)
            batch.append(item)
            
            # Also grab any other pending items
            while len(batch) < batch_size:
                try:
                    item = _signal_queue.get_nowait()
                    batch.append(item)
                except queue.Empty:
                    break
            
            # Write batch to database
            if batch:
                _write_batch(conn, batch)
                batch = []
                
        except queue.Empty:
            # Write any pending items on timeout
            if batch:
                _write_batch(conn, batch)
                batch = []
        except Exception as e:
            print(f"Signal store worker error: {e}")
    
    # Flush remaining items on shutdown
    if batch:
        _write_batch(conn, batch)
    
    # Drain queue on shutdown
    while not _signal_queue.empty():
        try:
            item = _signal_queue.get_nowait()
            batch.append(item)
            if len(batch) >= batch_size:
                _write_batch(conn, batch)
                batch = []
        except queue.Empty:
            break
    
    if batch:
        _write_batch(conn, batch)
    
    conn.close()


def _write_batch(conn, batch):
    """Write a batch of signals to the database"""
    cursor = conn.cursor()
    
    for item in batch:
        item_type = item.get('type')
        
        if item_type == 'datapoint':
            cursor.execute('''INSERT INTO signal_datapoints 
                (timestamp, symbol, price, rsi, macd_hist, trend, adx, bb_position,
                 volume_ratio, price_change_1h, long_score, short_score, is_bear_market,
                 is_volatile, signal_type, signal_strength, htf_trend, htf_rsi,
                 was_taken, rejection_reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (item.get('timestamp'), item.get('symbol'), item.get('price'),
                 item.get('rsi'), item.get('macd_hist'), item.get('trend'),
                 item.get('adx'), item.get('bb_position'), item.get('volume_ratio'),
                 item.get('price_change_1h'), item.get('long_score'), item.get('short_score'),
                 1 if item.get('is_bear_market') else 0, 1 if item.get('is_volatile') else 0,
                 item.get('signal_type'), item.get('signal_strength'),
                 item.get('htf_trend'), item.get('htf_rsi'),
                 1 if item.get('was_taken') else 0, item.get('rejection_reason')))
        
        elif item_type == 'htf_rejection':
            cursor.execute('''INSERT INTO htf_rejections
                (timestamp, symbol, signal_type, signal_strength, htf_trend,
                 htf_rsi, htf_rsi_prev, rejection_reason, price_at_rejection)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (item.get('timestamp'), item.get('symbol'), item.get('signal_type'),
                 item.get('signal_strength'), item.get('htf_trend'), item.get('htf_rsi'),
                 item.get('htf_rsi_prev'), item.get('rejection_reason'), item.get('price')))
    
    conn.commit()


def start_signal_store():
    """Start the background worker thread"""
    global _worker_thread
    
    init_signal_tables()
    
    if _worker_thread is None or not _worker_thread.is_alive():
        _shutdown_event.clear()
        _worker_thread = threading.Thread(target=_worker, daemon=True, name="SignalStoreWorker")
        _worker_thread.start()
        print("✅ Signal store worker started")


def stop_signal_store():
    """Stop the background worker and flush remaining items"""
    global _worker_thread
    
    _shutdown_event.set()
    if _worker_thread and _worker_thread.is_alive():
        _worker_thread.join(timeout=5.0)
    print("✅ Signal store worker stopped")


def log_signal_datapoint(
    symbol: str,
    price: float,
    rsi: float,
    macd_hist: float,
    trend: int,
    adx: float,
    bb_position: float,
    volume_ratio: float,
    price_change_1h: float,
    long_score: float,
    short_score: float,
    is_bear_market: bool,
    is_volatile: bool,
    signal_type: str,
    signal_strength: float,
    htf_trend: Optional[int] = None,
    htf_rsi: Optional[float] = None,
    was_taken: bool = False,
    rejection_reason: Optional[str] = None
):
    """Queue a signal datapoint for async storage (non-blocking)"""
    try:
        _signal_queue.put_nowait({
            'type': 'datapoint',
            'timestamp': datetime.now().isoformat(),
            'symbol': symbol,
            'price': price,
            'rsi': rsi,
            'macd_hist': macd_hist,
            'trend': trend,
            'adx': adx,
            'bb_position': bb_position,
            'volume_ratio': volume_ratio,
            'price_change_1h': price_change_1h,
            'long_score': long_score,
            'short_score': short_score,
            'is_bear_market': is_bear_market,
            'is_volatile': is_volatile,
            'signal_type': signal_type,
            'signal_strength': signal_strength,
            'htf_trend': htf_trend,
            'htf_rsi': htf_rsi,
            'was_taken': was_taken,
            'rejection_reason': rejection_reason
        })
    except queue.Full:
        pass  # Drop if queue is full - don't block trading


def log_htf_rejection(
    symbol: str,
    signal_type: str,
    signal_strength: float,
    htf_trend: int,
    htf_rsi: float,
    htf_rsi_prev: float,
    rejection_reason: str,
    price: float
):
    """Queue an HTF rejection for async storage (non-blocking)"""
    try:
        _signal_queue.put_nowait({
            'type': 'htf_rejection',
            'timestamp': datetime.now().isoformat(),
            'symbol': symbol,
            'signal_type': signal_type,
            'signal_strength': signal_strength,
            'htf_trend': htf_trend,
            'htf_rsi': htf_rsi,
            'htf_rsi_prev': htf_rsi_prev,
            'rejection_reason': rejection_reason,
            'price': price
        })
    except queue.Full:
        pass  # Drop if queue is full - don't block trading


# ============================================================================
# ANALYSIS QUERIES - Run these to evaluate signal quality
# ============================================================================

def get_missed_opportunities(hours: int = 24) -> list:
    """Find HTF rejections that would have been profitable"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT * FROM htf_rejections 
        WHERE timestamp > datetime('now', ?)
        AND would_have_won = 1
        ORDER BY timestamp DESC
    ''', (f'-{hours} hours',))
    
    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return results


def get_signal_stats(symbol: Optional[str] = None, hours: int = 24) -> dict:
    """Get signal generation statistics"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    where = "WHERE timestamp > datetime('now', ?)"
    params = [f'-{hours} hours']
    
    if symbol:
        where += " AND symbol = ?"
        params.append(symbol)
    
    cursor.execute(f'''
        SELECT 
            COUNT(*) as total_signals,
            SUM(CASE WHEN signal_type = 'LONG' THEN 1 ELSE 0 END) as long_signals,
            SUM(CASE WHEN signal_type = 'SHORT' THEN 1 ELSE 0 END) as short_signals,
            SUM(CASE WHEN was_taken = 1 THEN 1 ELSE 0 END) as taken,
            SUM(CASE WHEN rejection_reason IS NOT NULL THEN 1 ELSE 0 END) as rejected,
            AVG(signal_strength) as avg_strength,
            AVG(CASE WHEN signal_type = 'LONG' THEN long_score ELSE short_score END) as avg_winning_score
        FROM signal_datapoints
        {where}
    ''', params)
    
    row = cursor.fetchone()
    conn.close()
    
    return dict(row) if row else {}


def get_htf_filter_effectiveness(hours: int = 24) -> dict:
    """Analyze how effective the HTF filter is"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT 
            COUNT(*) as total_rejections,
            SUM(CASE WHEN would_have_won = 1 THEN 1 ELSE 0 END) as false_rejections,
            SUM(CASE WHEN would_have_won = 0 THEN 1 ELSE 0 END) as correct_rejections,
            rejection_reason,
            COUNT(*) as count
        FROM htf_rejections
        WHERE timestamp > datetime('now', ?)
        GROUP BY rejection_reason
    ''', (f'-{hours} hours',))
    
    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return results


def cleanup_old_data(days: int = 7):
    """Remove signal data older than specified days"""
    conn = sqlite3.connect(DB_PATH, isolation_level=None)  # Autocommit mode for VACUUM
    cursor = conn.cursor()
    
    cursor.execute('''DELETE FROM signal_datapoints 
                      WHERE timestamp < datetime('now', ?)''', (f'-{days} days',))
    deleted_signals = cursor.rowcount
    
    cursor.execute('''DELETE FROM htf_rejections 
                      WHERE timestamp < datetime('now', ?)''', (f'-{days} days',))
    deleted_rejections = cursor.rowcount
    
    # Vacuum to reclaim space (requires autocommit mode)
    try:
        cursor.execute('VACUUM')
    except Exception:
        pass  # Skip vacuum if it fails
    
    conn.close()
    
    return {'deleted_signals': deleted_signals, 'deleted_rejections': deleted_rejections}


if __name__ == '__main__':
    # Test the signal store
    print("Testing Signal Store...")
    start_signal_store()
    
    # Log a test signal
    log_signal_datapoint(
        symbol='BTCUSDT',
        price=50000.0,
        rsi=45.0,
        macd_hist=0.001,
        trend=1,
        adx=25.0,
        bb_position=0.5,
        volume_ratio=1.2,
        price_change_1h=1.5,
        long_score=0.65,
        short_score=0.35,
        is_bear_market=False,
        is_volatile=False,
        signal_type='LONG',
        signal_strength=0.65
    )
    
    import time
    time.sleep(2)  # Let worker process
    
    stats = get_signal_stats()
    print(f"Signal stats: {stats}")
    
    stop_signal_store()
    print("Test complete!")

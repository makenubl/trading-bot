#!/usr/bin/env python3
"""
Signal Analysis Tool - Analyze stored signal datapoints
Run this to evaluate missed opportunities and filter effectiveness
"""
import sqlite3
import os
from datetime import datetime, timedelta
from typing import Optional

DB_PATH = os.path.join(os.path.dirname(__file__), 'data', 'trading_bot.db')


def init_tables():
    """Create tables if they don't exist"""
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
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
        price_after_1h REAL,
        would_have_won INTEGER
    )''')
    
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_signals_symbol ON signal_datapoints(symbol)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_signals_time ON signal_datapoints(timestamp)')
    
    conn.commit()
    conn.close()


def analyze_signals(hours: int = 24, symbol: Optional[str] = None):
    """Comprehensive signal analysis"""
    init_tables()  # Ensure tables exist
    
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    time_filter = f"-{hours} hours"
    
    print("=" * 60)
    print(f"SIGNAL ANALYSIS - Last {hours} hours")
    print("=" * 60)
    
    # 1. Overall signal stats
    where = "WHERE timestamp > datetime('now', ?)"
    params = [time_filter]
    if symbol:
        where += " AND symbol = ?"
        params.append(symbol)
    
    cursor.execute(f'''
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN signal_type = 'LONG' THEN 1 ELSE 0 END) as longs,
            SUM(CASE WHEN signal_type = 'SHORT' THEN 1 ELSE 0 END) as shorts,
            SUM(CASE WHEN signal_type = 'NEUTRAL' THEN 1 ELSE 0 END) as neutral,
            SUM(CASE WHEN was_taken = 1 THEN 1 ELSE 0 END) as taken,
            AVG(signal_strength) as avg_strength
        FROM signal_datapoints
        {where}
    ''', params)
    
    row = cursor.fetchone()
    if row and row['total']:
        print(f"\n📊 Signal Generation:")
        print(f"   Total signals: {row['total']}")
        print(f"   LONGs: {row['longs']} | SHORTs: {row['shorts']} | Neutral: {row['neutral']}")
        print(f"   Taken: {row['taken']} ({row['taken']/row['total']*100:.1f}%)")
        print(f"   Avg strength: {row['avg_strength']:.2f}")
    
    # 2. HTF Filter Analysis
    cursor.execute('''
        SELECT 
            rejection_reason,
            COUNT(*) as count,
            AVG(signal_strength) as avg_strength
        FROM htf_rejections
        WHERE timestamp > datetime('now', ?)
        GROUP BY rejection_reason
        ORDER BY count DESC
    ''', [time_filter])
    
    rejections = cursor.fetchall()
    if rejections:
        print(f"\n🚫 HTF Filter Rejections:")
        total_rejected = sum(r['count'] for r in rejections)
        for r in rejections:
            print(f"   {r['rejection_reason']}: {r['count']} (avg strength: {r['avg_strength']:.2f})")
        print(f"   Total rejected: {total_rejected}")
    
    # 3. Top symbols by signal count
    cursor.execute(f'''
        SELECT 
            symbol,
            COUNT(*) as signals,
            SUM(CASE WHEN signal_type != 'NEUTRAL' THEN 1 ELSE 0 END) as valid_signals,
            AVG(CASE WHEN signal_type = 'LONG' THEN long_score 
                     WHEN signal_type = 'SHORT' THEN short_score 
                     ELSE 0 END) as avg_score
        FROM signal_datapoints
        {where}
        GROUP BY symbol
        ORDER BY valid_signals DESC
        LIMIT 10
    ''', params)
    
    symbols = cursor.fetchall()
    if symbols:
        print(f"\n📈 Top Symbols by Signals:")
        for s in symbols:
            print(f"   {s['symbol']}: {s['valid_signals']} valid signals (avg score: {s['avg_score']:.2f})")
    
    # 4. Near-misses (high strength but rejected or not taken)
    cursor.execute(f'''
        SELECT 
            symbol,
            signal_type,
            signal_strength,
            price,
            rsi,
            timestamp,
            rejection_reason
        FROM signal_datapoints
        WHERE timestamp > datetime('now', ?)
            AND signal_strength >= 0.5
            AND was_taken = 0
            AND signal_type != 'NEUTRAL'
        ORDER BY signal_strength DESC
        LIMIT 15
    ''', [time_filter])
    
    near_misses = cursor.fetchall()
    if near_misses:
        print(f"\n⚠️  Strong Signals NOT Taken (potential missed opportunities):")
        for nm in near_misses:
            reason = nm['rejection_reason'] or 'Unknown'
            print(f"   {nm['symbol']} {nm['signal_type']} @ {nm['price']:.4f}")
            print(f"      Strength: {nm['signal_strength']:.2f} | RSI: {nm['rsi']:.1f} | Reason: {reason}")
    
    # 5. Bear market detection
    cursor.execute(f'''
        SELECT 
            SUM(CASE WHEN is_bear_market = 1 THEN 1 ELSE 0 END) as bear_count,
            COUNT(*) as total
        FROM signal_datapoints
        {where}
    ''', params)
    
    bear = cursor.fetchone()
    if bear and bear['total']:
        bear_pct = bear['bear_count'] / bear['total'] * 100
        print(f"\n🐻 Bear Market Detection:")
        print(f"   {bear['bear_count']}/{bear['total']} scans in bear mode ({bear_pct:.1f}%)")
    
    # 6. Database size
    cursor.execute("SELECT COUNT(*) as signals FROM signal_datapoints")
    total_signals = cursor.fetchone()['signals']
    cursor.execute("SELECT COUNT(*) as rejections FROM htf_rejections")
    total_rejections = cursor.fetchone()['rejections']
    
    db_size = os.path.getsize(DB_PATH) / 1024 / 1024  # MB
    
    print(f"\n💾 Database Stats:")
    print(f"   Total signals stored: {total_signals}")
    print(f"   Total rejections stored: {total_rejections}")
    print(f"   Database size: {db_size:.2f} MB")
    
    conn.close()
    print("\n" + "=" * 60)


def cleanup(days: int = 7):
    """Remove old data"""
    init_tables()  # Ensure tables exist
    
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    
    cursor.execute('''DELETE FROM signal_datapoints 
                      WHERE timestamp < datetime('now', ?)''', (f'-{days} days',))
    deleted_signals = cursor.rowcount
    
    cursor.execute('''DELETE FROM htf_rejections 
                      WHERE timestamp < datetime('now', ?)''', (f'-{days} days',))
    deleted_rejections = cursor.rowcount
    
    cursor.execute('VACUUM')
    conn.commit()
    conn.close()
    
    print(f"🗑️  Cleaned up: {deleted_signals} signals, {deleted_rejections} rejections (older than {days} days)")


if __name__ == '__main__':
    import sys
    
    if len(sys.argv) > 1:
        if sys.argv[1] == 'cleanup':
            days = int(sys.argv[2]) if len(sys.argv) > 2 else 7
            cleanup(days)
        elif sys.argv[1] == 'symbol':
            symbol = sys.argv[2] if len(sys.argv) > 2 else None
            hours = int(sys.argv[3]) if len(sys.argv) > 3 else 24
            analyze_signals(hours, symbol)
        else:
            hours = int(sys.argv[1])
            analyze_signals(hours)
    else:
        analyze_signals(24)

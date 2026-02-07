"""Database Module - SQLite storage for trades, learning, and AI models"""
import sqlite3
import json
import os
from datetime import datetime, date
from typing import Optional, List, Dict
from contextlib import contextmanager

DB_PATH = os.path.join(os.path.dirname(__file__), 'trading_bot.db')

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

@contextmanager
def db_session():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def init_database():
    with db_session() as conn:
        cursor = conn.cursor()
        
        cursor.execute('''CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            status TEXT NOT NULL,
            entry_price REAL, exit_price REAL, quantity REAL, leverage INTEGER,
            entry_time TIMESTAMP, exit_time TIMESTAMP,
            pnl REAL DEFAULT 0, pnl_pct REAL DEFAULT 0, fees REAL DEFAULT 0,
            strategy TEXT, signal_strength REAL, signal_reason TEXT,
            ai_approved INTEGER, ai_confidence REAL, ai_reasoning TEXT,
            stop_loss REAL, take_profit REAL, risk_amount REAL,
            outcome TEXT, lesson_learned TEXT, market_conditions TEXT,
            what_went_well TEXT, what_went_wrong TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        
        cursor.execute('''CREATE TABLE IF NOT EXISTS ai_models (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, provider TEXT NOT NULL, model_id TEXT NOT NULL,
            api_key TEXT, api_endpoint TEXT,
            is_active INTEGER DEFAULT 1, is_primary INTEGER DEFAULT 0,
            settings TEXT, performance_score REAL DEFAULT 0,
            total_validations INTEGER DEFAULT 0, successful_validations INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        
        cursor.execute('''CREATE TABLE IF NOT EXISTS learned_patterns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pattern_type TEXT, symbol TEXT, market_condition TEXT, action TEXT,
            success_count INTEGER DEFAULT 0, failure_count INTEGER DEFAULT 0,
            avg_pnl_pct REAL DEFAULT 0, confidence REAL DEFAULT 0, notes TEXT,
            last_used TIMESTAMP, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        
        cursor.execute('''CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )''')
        
        cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('starting_balance', '5.85')")
        print("✅ Database initialized")

def get_trade_stats():
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT COUNT(*) as total_trades,
            SUM(CASE WHEN outcome = 'WIN' THEN 1 ELSE 0 END) as wins,
            SUM(CASE WHEN outcome = 'LOSS' THEN 1 ELSE 0 END) as losses,
            COALESCE(SUM(pnl), 0) as total_pnl,
            COALESCE(AVG(pnl_pct), 0) as avg_pnl_pct
            FROM trades WHERE status = 'CLOSED' ''')
        row = cursor.fetchone()
        total = row['total_trades'] or 0
        wins = row['wins'] or 0
        return {
            'total_trades': total, 'wins': wins, 'losses': row['losses'] or 0,
            'win_rate': (wins / total * 100) if total > 0 else 0,
            'total_pnl': row['total_pnl'] or 0, 'avg_pnl_pct': row['avg_pnl_pct'] or 0
        }

def get_open_trades():
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM trades WHERE status = "OPEN" ORDER BY entry_time DESC')
        return [dict(row) for row in cursor.fetchall()]

def get_closed_trades(limit=50):
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM trades WHERE status = "CLOSED" ORDER BY exit_time DESC LIMIT ?', (limit,))
        return [dict(row) for row in cursor.fetchall()]

def get_ai_models():
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM ai_models ORDER BY is_primary DESC, name')
        return [dict(row) for row in cursor.fetchall()]

def add_ai_model(name, provider, model_id, api_key, api_endpoint=None, is_primary=False):
    with db_session() as conn:
        cursor = conn.cursor()
        if is_primary:
            cursor.execute('UPDATE ai_models SET is_primary = 0')
        cursor.execute('''INSERT INTO ai_models (name, provider, model_id, api_key, api_endpoint, is_primary)
            VALUES (?, ?, ?, ?, ?, ?)''', (name, provider, model_id, api_key, api_endpoint, 1 if is_primary else 0))
        return cursor.lastrowid

def delete_ai_model(model_id):
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('DELETE FROM ai_models WHERE id = ?', (model_id,))

def get_learned_insights():
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('''SELECT * FROM learned_patterns
            WHERE (success_count + failure_count) >= 1
            ORDER BY confidence DESC, avg_pnl_pct DESC LIMIT 20''')
        return [dict(row) for row in cursor.fetchall()]

def get_setting(key, default=None):
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT value FROM settings WHERE key = ?', (key,))
        row = cursor.fetchone()
        return row['value'] if row else default

def set_setting(key, value):
    with db_session() as conn:
        cursor = conn.cursor()
        cursor.execute('INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)',
            (key, json.dumps(value) if not isinstance(value, str) else value, datetime.now()))

init_database()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PostgreSQL Database Initialization Script for CamCheck
Creates database tables if they don't exist
"""

import os

import psycopg2

POSTGRES_DSN = os.environ.get(
    'POSTGRES_DSN',
    'postgresql://postgres:123456@localhost:5432/postgres'
)

def create_database():
    """Create PostgreSQL database tables"""

    conn = None
    try:
        conn = psycopg2.connect(POSTGRES_DSN)
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS employees (
                employee_code TEXT PRIMARY KEY,
                full_name TEXT NOT NULL,
                section TEXT NOT NULL,
                face_encoding TEXT NOT NULL,
                photo_data BYTEA,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS scan_logs (
                id SERIAL PRIMARY KEY,
                employee_code TEXT NOT NULL REFERENCES employees (employee_code) ON DELETE CASCADE,
                full_name TEXT NOT NULL,
                section TEXT NOT NULL,
                scan_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                ketqua_test TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS app_users (
                id SERIAL PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'admin',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS app_audit_logs (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NULL,
                username TEXT NULL,
                role TEXT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                details TEXT NULL,
                request_path TEXT NULL,
                request_method TEXT NULL,
                client_ip TEXT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_scan_logs_employee_code 
            ON scan_logs (employee_code)
        ''')
        
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_scan_logs_scan_time 
            ON scan_logs (scan_time)
        ''')
        
        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_employees_section 
            ON employees (section)
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at 
            ON app_audit_logs (created_at DESC)
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_audit_logs_action 
            ON app_audit_logs (action)
        ''')

        cursor.execute('''
            CREATE INDEX IF NOT EXISTS idx_audit_logs_username 
            ON app_audit_logs (username)
        ''')

        conn.commit()
        
        print("✅ PostgreSQL database schema created successfully!")
        print(f"📁 DSN: {POSTGRES_DSN}")
        print("📋 Tables created: employees, scan_logs, app_users, app_audit_logs")
        print("🔍 Indexes created for performance")
        
    except Exception as e:
        print(f"❌ Error creating database: {e}")
        raise
    finally:
        if conn is not None:
            conn.close()

def test_connection():
    """Test database connection and basic operations"""
    try:
        conn = psycopg2.connect(POSTGRES_DSN)
        cursor = conn.cursor()
        
        cursor.execute("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = current_schema() ORDER BY tablename")
        tables = cursor.fetchall()
        
        print(f"📊 Database contains {len(tables)} tables:")
        for table in tables:
            print(f"   - {table[0]}")
        
        conn.close()
        return True
        
    except Exception as e:
        print(f"❌ Database connection test failed: {e}")
        return False

if __name__ == "__main__":
    print("🚀 Initializing CamCheck PostgreSQL Database...")
    print("=" * 50)
    
    create_database()
    
    if test_connection():
        print("\n✅ Database is ready to use!")
        print("🎯 You can now run the application with PostgreSQL backend.")
    else:
        print("\n❌ Database setup failed!")
    
    print("=" * 50)

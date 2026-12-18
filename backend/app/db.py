import os

import psycopg


def database_is_ready() -> bool:
    """Probe the local Compose database without persisting any data."""
    password = os.environ.get("WEALTHLENS_DB_PASSWORD")
    if not password:
        return False

    try:
        with psycopg.connect(
            hostaddr="127.0.0.1",
            port=os.environ.get("WEALTHLENS_DB_PORT") or "54320",
            dbname="wealthlens_dev",
            user="wealthlens_dev",
            password=password,
            connect_timeout=2,
            options="-c statement_timeout=2000",
            autocommit=True,
        ) as connection:
            connection.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True

"""
ghost.py — privacy state.

Ghost mode is a state, not a shutdown: the process keeps running, but
detection stops, no memory writes happen, and the stream serves black
frames. State lives in SQLite so every component (vision loop, stream
server, commands) sees the same value and it survives restarts.
"""

import memory


def is_active(conn):
    row = conn.execute("SELECT active FROM ghost_state WHERE id = 1").fetchone()
    return bool(row["active"]) if row else False


def set_active(conn, active):
    conn.execute("UPDATE ghost_state SET active = ? WHERE id = 1", (int(bool(active)),))
    conn.commit()


def toggle(conn):
    new_state = not is_active(conn)
    set_active(conn, new_state)
    return new_state

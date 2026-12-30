"""Freeze the authenticated author's label; never infer historical names."""
from unicodedata import category


def validate(value):
    if type(value) is not str or not value.strip() or len(value)>160 or any(category(c).startswith("C") for c in value):
        raise ValueError("Invalid issuer literal")
    return value


def capture(conn, ctx):
    row=conn.execute("SELECT display_name,username FROM server_users WHERE id=%s AND enabled",(ctx.user_id,)).fetchone()
    if not row:
        raise ValueError("Authenticated issuer unavailable")
    return validate(row["display_name"].strip() or row["username"].strip())


def preserve(saved, rebuilt):
    """Keep legacy snapshots unmodified; never fill a missing historical name."""
    if "issuer" in saved:
        rebuilt["issuer"]=validate(saved["issuer"])
    return rebuilt

"""Pure native EUR cash-float template validation; never a cash balance."""
import unicodedata

# Exactly the existing pos.dialoge.STUECKELUNG labels, integer cents.
DENOMINATIONS=(("500 \u20ac",50000),("200 \u20ac",20000),("100 \u20ac",10000),("50 \u20ac",5000),("20 \u20ac",2000),("10 \u20ac",1000),("5 \u20ac",500),("2 \u20ac",200),("1 \u20ac",100),("50 ct",50),("20 ct",20),("10 ct",10),("5 ct",5),("2 ct",2),("1 ct",1))
VALUES=dict(DENOMINATIONS)
MAX_COUNT=100000
MAX_NAME=120


def name_key(name):
    if (type(name) is not str or not 1<=len(name)<=MAX_NAME or name.strip()!=name or len(name.encode("utf-8"))>480
        or any(unicodedata.category(c).startswith("C") or unicodedata.category(c) in ("Zl","Zp") for c in name)):
        raise ValueError("Invalid cash float profile name")
    return unicodedata.normalize("NFC",name.casefold())


def checked_profile(data):
    if type(data) is not dict or set(data)!={"name","currency","status","counts"} or data["currency"]!="EUR" or data["status"] not in ("active","archived"):
        raise ValueError("Invalid cash float profile")
    name_key(data["name"])
    counts=data["counts"]
    if type(counts) is not dict or any(type(label) is not str or label not in VALUES or type(count) is not int or not 1<=count<=MAX_COUNT for label,count in counts.items()):
        raise ValueError("Invalid cash float denomination count; omit zeroes")
    # Native ProfilePanel persists sparse positive integer counts, not balances.
    return {"name":data["name"],"currency":"EUR","status":data["status"],"counts":dict(counts)}


def total_cents(data):
    return sum(VALUES[k]*v for k,v in checked_profile(data)["counts"].items())

"""Read-only access to LaneSure's claims database.

Two ways in:
- typed helpers (claim, policy, items, ...) used by the rules engine and by every customer question;
- run_checked_sql for staff aggregate questions: the SQL a model drafts is parsed with sqlglot and must be a
  single SELECT over allowed tables. Customers never reach it.
Access rules are applied before a query runs (see scope_claim), never by filtering a result afterwards.
"""
import sqlite3
import threading

import sqlglot
from sqlglot import exp

from config import DB_PATH

_local = threading.local()

ALLOWED_TABLES = {"customers", "policies", "claims", "claim_items", "surveys", "payments", "garages", "staff", "grievances"}
MANAGER_ONLY_COLUMNS = {"fraud_flag"}  # claims_executive and customer never see these


def conn():
    """One read-only connection per thread. mode=ro means even a bad query cannot write."""
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
        c.row_factory = sqlite3.Row
        _local.conn = c
    return c


def one(sql, *args):
    row = conn().execute(sql, args).fetchone()
    return dict(row) if row else None


def many(sql, *args):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


# ---- typed helpers -------------------------------------------------------------------------------------------

def claim(claim_no):
    return one("SELECT * FROM claims WHERE claim_no = ?", claim_no)


def policy(policy_no):
    return one("SELECT * FROM policies WHERE policy_no = ?", policy_no)


def items(claim_no):
    return many("SELECT * FROM claim_items WHERE claim_no = ? ORDER BY item_id", claim_no)


def policy_claims(policy_no):
    """Every claim on the policy in order of intimation (clause N3 counts in this order)."""
    return many("SELECT * FROM claims WHERE policy_no = ? ORDER BY intimation_date, claim_no", policy_no)


def customer(customer_id):
    return one("SELECT * FROM customers WHERE customer_id = ?", customer_id)


def staff(staff_id):
    return one("SELECT * FROM staff WHERE staff_id = ?", staff_id)


def claims_of_customer(customer_id):
    return many(
        "SELECT c.* FROM claims c JOIN policies p ON p.policy_no = c.policy_no WHERE p.customer_id = ? ORDER BY c.intimation_date",
        customer_id,
    )


def owner_of_claim(claim_no):
    row = one("SELECT p.customer_id FROM claims c JOIN policies p ON p.policy_no = c.policy_no WHERE c.claim_no = ?", claim_no)
    return row["customer_id"] if row else None


def owner_of_policy(policy_no):
    row = policy(policy_no)
    return row["customer_id"] if row else None


def scope_claim(user, claim_no):
    """Return 'ok', 'not_found' or 'forbidden' for this user and claim, before any claim data is read."""
    owner = owner_of_claim(claim_no)
    if owner is None:
        return "not_found"
    if user["role"] == "customer" and owner != user["id"]:
        return "forbidden"  # written authorisations (E3) are checked by the caller against the scanned letter
    return "ok"


# ---- checked SQL for staff aggregates ------------------------------------------------------------------------

class UnsafeSQL(ValueError):
    pass


def check_sql(sql, role):
    """Accept only one SELECT over allowed tables; refuse manager-only columns for other roles."""
    statements = sqlglot.parse(sql, read="sqlite")
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        raise UnsafeSQL("only a single SELECT is allowed")
    tree = statements[0]
    tables = {t.name.lower() for t in tree.find_all(exp.Table)}
    if not tables <= ALLOWED_TABLES:
        raise UnsafeSQL(f"table not allowed: {sorted(tables - ALLOWED_TABLES)}")
    columns = {c.name.lower() for c in tree.find_all(exp.Column)}
    if role != "claims_manager" and columns & MANAGER_ONLY_COLUMNS:
        raise UnsafeSQL("column not allowed for this role")
    if role == "customer":
        raise UnsafeSQL("customers do not get free-form SQL")
    return tree.sql(dialect="sqlite"), sorted(tables)


def run_checked_sql(sql, role, limit=200):
    safe, tables = check_sql(sql, role)
    rows = [dict(r) for r in conn().execute(safe).fetchmany(limit)]
    return rows, tables

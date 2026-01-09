

from fastmcp import FastMCP
import os
import sqlite3
import sys
import csv
import re
from datetime import datetime, timedelta
from typing import Optional, List, Dict

# ======================================================
# Paths
# ======================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "expenses.db")
CATEGORIES_PATH = os.path.join(BASE_DIR, "categories.json")
EXPORT_PATH = os.path.join(BASE_DIR, "exports")

os.makedirs(EXPORT_PATH, exist_ok=True)

# ======================================================
# MCP Server
# ======================================================
mcp = FastMCP(name="ExpenseTracker")

# ======================================================
# Safe stderr logging
# ======================================================
def log(msg: str):
    print(f"[ExpenseTracker] {msg}", file=sys.stderr, flush=True)

# ======================================================
# Database setup
# ======================================================
def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            amount REAL NOT NULL CHECK(amount >= 0),
            category TEXT NOT NULL,
            subcategory TEXT DEFAULT '',
            note TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS budgets (
            category TEXT PRIMARY KEY,
            monthly_limit REAL NOT NULL CHECK(monthly_limit >= 0)
        );
        """)
    log("Database initialized")

init_db()

# ======================================================
# Helpers
# ======================================================
def today():
    return datetime.today().strftime("%Y-%m-%d")

def parse_date_phrase(text: str) -> str:
    text = text.lower()
    if text == "today":
        return today()
    if text == "yesterday":
        return (datetime.today() - timedelta(days=1)).strftime("%Y-%m-%d")
    return text

def parse_natural_expense(text: str) -> Dict:
    """
    Example:
    'spent 120 on coffee yesterday'
    """
    amount = float(re.search(r"\d+(\.\d+)?", text).group())
    date = "today"
    if "yesterday" in text:
        date = "yesterday"

    category = "Misc"
    if "food" in text or "coffee" in text:
        category = "Food"
    if "travel" in text or "uber" in text:
        category = "Travel"

    return {
        "date": parse_date_phrase(date),
        "amount": amount,
        "category": category,
        "note": text
    }

# ======================================================
# CRUD TOOLS
# ======================================================

@mcp.tool(description="Add a new expense")
def add_expense(
    date: str,
    amount: float,
    category: str,
    subcategory: str = "",
    note: str = ""
) -> Dict:
    date = parse_date_phrase(date)
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            "INSERT INTO expenses VALUES (NULL,?,?,?,?,?)",
            (date, amount, category, subcategory, note)
        )
    return {"status": "ok", "id": cur.lastrowid}

@mcp.tool(description="Add expense using natural language")
def add_expense_nl(text: str) -> Dict:
    data = parse_natural_expense(text)
    return add_expense(**data)

@mcp.tool(description="Update an expense")
def update_expense(
    id: int,
    date: Optional[str] = None,
    amount: Optional[float] = None,
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    note: Optional[str] = None
) -> Dict:
    fields, values = [], []
    for k, v in locals().items():
        if k != "id" and v is not None:
            fields.append(f"{k}=?")
            values.append(v)
    if not fields:
        return {"status": "no changes"}
    values.append(id)

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            f"UPDATE expenses SET {','.join(fields)} WHERE id=?",
            values
        )
    return {"status": "updated"}

@mcp.tool(description="Delete an expense")
def delete_expense(id: int) -> Dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM expenses WHERE id=?", (id,))
    return {"status": "deleted"}

@mcp.tool(description="List expenses in date range")
def list_expenses(start_date: str, end_date: str) -> List[Dict]:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("""
            SELECT * FROM expenses
            WHERE date BETWEEN ? AND ?
            ORDER BY date ASC
        """, (start_date, end_date))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

# ======================================================
# SUMMARIES & INSIGHTS
# ======================================================

@mcp.tool(description="Summarize expenses by category")
def summarize(start_date: str, end_date: str) -> List[Dict]:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("""
            SELECT category, SUM(amount) total
            FROM expenses
            WHERE date BETWEEN ? AND ?
            GROUP BY category
        """, (start_date, end_date))
        return [{"category": c, "total": t} for c, t in cur.fetchall()]

@mcp.tool(description="Spending insights for a period")
def spending_insights(period: str = "month") -> Dict:
    today_dt = datetime.today()
    if period == "month":
        start = today_dt.replace(day=1).strftime("%Y-%m-%d")
    else:
        start = "1970-01-01"

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("""
            SELECT category, SUM(amount)
            FROM expenses
            WHERE date >= ?
            GROUP BY category
            ORDER BY SUM(amount) DESC
        """, (start,))
        rows = cur.fetchall()

    total = sum(r[1] for r in rows)
    top = rows[0] if rows else None

    return {
        "total_spent": total,
        "top_category": top[0] if top else None,
        "top_category_amount": top[1] if top else 0,
        "categories": [
            {"category": r[0], "amount": r[1]} for r in rows
        ]
    }

# ======================================================
# BUDGETS
# ======================================================

@mcp.tool(description="Set monthly budget for a category")
def set_budget(category: str, monthly_limit: float) -> Dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "REPLACE INTO budgets VALUES (?,?)",
            (category, monthly_limit)
        )
    return {"status": "budget set"}

@mcp.tool(description="Check budget usage")
def check_budgets() -> List[Dict]:
    month_start = datetime.today().replace(day=1).strftime("%Y-%m-%d")
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("""
            SELECT b.category, b.monthly_limit,
                   IFNULL(SUM(e.amount),0)
            FROM budgets b
            LEFT JOIN expenses e
            ON b.category=e.category AND e.date>=?
            GROUP BY b.category
        """, (month_start,))
        return [
            {
                "category": c,
                "limit": l,
                "spent": s,
                "percent_used": round((s/l)*100, 2) if l else 0
            }
            for c, l, s in cur.fetchall()
        ]

# ======================================================
# EXPORT
# ======================================================

@mcp.tool(description="Export expenses to CSV")
def export_csv(start_date: str, end_date: str) -> Dict:
    filename = f"expenses_{start_date}_to_{end_date}.csv"
    path = os.path.join(EXPORT_PATH, filename)

    rows = list_expenses(start_date, end_date)
    if not rows:
        return {"status": "no data"}

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    return {"status": "exported", "file": path}

# ======================================================
# RESOURCE
# ======================================================

@mcp.resource(uri="expense://categories", mime_type="application/json")
def categories():
    if not os.path.exists(CATEGORIES_PATH):
        return "{}"
    return open(CATEGORIES_PATH, encoding="utf-8").read()

# ======================================================
# Entry point
# ======================================================
if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=8081)


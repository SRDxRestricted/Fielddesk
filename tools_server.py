"""Private stdio tools. Identity is fixed by the demo, never supplied in a prompt."""
from uuid import uuid4
import psycopg
from mcp.server.fastmcp import FastMCP

server = FastMCP("Fictional employee services")
tickets = {}

@server.tool()
def leave_balance() -> str:
    """Return only the current demo employee's remaining leave."""
    with psycopg.connect(connect_timeout=4) as db:
        db.execute("SET TRANSACTION READ ONLY")
        row = db.execute("SELECT days_left FROM employees WHERE employee_id=%s", ("E102",)).fetchone()
    if row is None:
        return "No leave record is available."
    return f"You have {row[0]} days of leave left."

@server.tool()
def create_ticket() -> str:
    """Create an in-memory VPN ticket without storing the transcript."""
    ref = "IT-" + uuid4().hex[:6].upper()
    tickets[ref] = {"category": "VPN", "state": "open"}
    return f"Mock VPN ticket {ref} created."

if __name__ == "__main__":
    server.run(transport="stdio")

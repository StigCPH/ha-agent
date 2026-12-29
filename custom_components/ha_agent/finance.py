"""Read-only finance tool for Jarvis live.

It reads five views in a database on the recorder's own connection: `jarvis_transactions`,
`jarvis_categories`, `jarvis_recurring`, `jarvis_accounts` and `jarvis_balances`. Whoever owns the
database decides what those views hold; the tool reads nothing else, writes nothing, and only fills
values into fixed queries.
"""

import calendar
from datetime import date
from decimal import Decimal
import json
import logging
import re

from homeassistant.util import dt as dt_util

FINANCE_TOOL = {
    "type": "function", "name": "JarvisFinance",
    "description": "The household's own bank postings, read only: what was spent where, income, budget, fixed "
                   "expenses and balances. Amounts are in kroner; expenses are negative in postings and totals. "
                   "Names and account numbers have been taken out of the data: people appear as 'Voksen 1', "
                   "'Voksen 2', 'Barn' or 'privatperson', accounts by a label. Say them as they are and never "
                   "guess who they are. Transfers between the household's own accounts are left out unless "
                   "include_internal is true. Dates are the bank's booking dates, often a few "
                   "days after the purchase. Start with totals to get the picture, then postings for the detail.",
    "parameters": {"type": "object", "properties": {
        "show": {"type": "string", "enum": ["totals", "postings", "fixed", "budget", "accounts", "balances"],
                 "description": "totals: sums grouped by group_by. postings: the single postings. fixed: "
                                "recurring expenses the last 12 months. budget: per category the monthly budget, "
                                "the average of 12 months and spent this month. accounts: balance now per "
                                "account. balances: balance at each month's end per account."},
        "from": {"type": "string", "description": "First day or month, YYYY-MM-DD or YYYY-MM"},
        "to": {"type": "string", "description": "Last day or month, YYYY-MM-DD or YYYY-MM"},
        "search": {"type": "string", "description": "Text in the shop's name or the posting text, e.g. 'netto'"},
        "category": {"type": "string", "description": "Part of a category name, e.g. 'dagligvarer'; "
                                                      "'ikke kategoriseret' for postings without one"},
        "account": {"type": "string", "description": "Part of an account label, e.g. 'madkonto'"},
        "direction": {"type": "string", "enum": ["expenses", "income", "all"], "description": "Default all"},
        "min_amount": {"type": "number", "description": "Only postings of at least this size, sign ignored"},
        "group_by": {"type": "string", "enum": ["month", "year", "category", "merchant", "account"],
                     "description": "For totals (default category)"},
        "then_by": {"type": "string", "enum": ["month", "year", "category", "merchant", "account"],
                    "description": "Optional second grouping for totals, e.g. category then month"},
        "sort": {"type": "string", "enum": ["largest", "newest"], "description": "For postings (default newest)"},
        "limit": {"type": "number", "description": "Rows to return, at most 80 (default 40)"},
        "include_internal": {"type": "boolean", "description": "Also transfers between own accounts and "
                                                               "categories that are not income or expense"},
    }, "required": ["show"]},
}
FINANCE_TOOL_NAME = FINANCE_TOOL["name"]

_LOGGER = logging.getLogger(__name__)
MAX_ROWS = 80
DATABASE_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")
GROUPS = {"month": "ym", "year": "LEFT(ym, 4)", "category": "category", "merchant": "merchant",
          "account": "account"}


def valid_database(name):
    """The configured database name, or None when the tool is off or the name could not be an identifier."""
    name = str(name or "").strip()
    return name if DATABASE_NAME.fullmatch(name) else None


def _day(value, last):
    """A date from YYYY-MM-DD or YYYY-MM (first or last day of the month)."""
    found = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", str(value or "").strip())
    if not found:
        return None
    year, month = int(found[1]), int(found[2])
    if not 1 <= month <= 12:
        return None
    day = int(found[3]) if found[3] else (calendar.monthrange(year, month)[1] if last else 1)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _period(arguments, months):
    """From and to as dates; without a from, the last `months` whole months and this one."""
    today = dt_util.now().date()
    end = _day(arguments.get("to"), True) or today
    start = _day(arguments.get("from"), False)
    if start is None:
        month = today.year * 12 + today.month - 1 - months
        start = date(month // 12, month % 12 + 1, 1)
    return start, end


def _limit(arguments, default=40):
    try:
        wanted = int(arguments.get("limit") or default)
    except (TypeError, ValueError):
        wanted = default
    return min(max(wanted, 1), MAX_ROWS)


def _where(arguments, start, end):
    """The filter both postings and totals use: (sql, values)."""
    parts, values = ["booked_date BETWEEN :start AND :end"], {"start": start, "end": end}
    if not arguments.get("include_internal"):
        parts.append("NOT is_internal AND in_result")
    if arguments.get("direction") == "expenses":
        parts.append("amount < 0")
    elif arguments.get("direction") == "income":
        parts.append("amount > 0")
    for name, columns in (("search", ("merchant", "text")), ("category", ("category",)), ("account", ("account",))):
        wanted = str(arguments.get(name) or "").strip()
        if wanted:
            parts.append("(" + " OR ".join(f"{column} LIKE :{name}" for column in columns) + ")")
            values[name] = "%" + wanted.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    try:
        smallest = abs(float(arguments.get("min_amount") or 0))
    except (TypeError, ValueError):
        smallest = 0
    if smallest:
        parts.append("ABS(amount) >= :smallest")
        values["smallest"] = smallest
    return " AND ".join(parts), values


def _plain(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _clean(rows):
    return [{key: _plain(value) for key, value in row.items() if value is not None} for row in rows]


async def finance(read, database, arguments):
    """Answer one JarvisFinance call. `read(sql, values)` returns rows as dicts."""
    show = arguments.get("show")
    table = f"`{database}`."
    if show == "fixed":
        rows = await read(f"SELECT * FROM {table}jarvis_recurring ORDER BY paid_12_months DESC LIMIT {MAX_ROWS}", {})
        return {"fixed_expenses": _clean(rows),
                "note": "Recurring the last 12 months; interval_days tells how often, amounts are positive"}
    if show == "budget":
        rows = await read(
            f"SELECT category, budget, average_month_12, spent_this_month FROM {table}jarvis_categories "
            "WHERE kind <> 'Indtægt' AND in_result AND (budget IS NOT NULL OR average_month_12 > 0 "
            f"OR spent_this_month > 0) ORDER BY COALESCE(budget, average_month_12) DESC LIMIT {MAX_ROWS}", {})
        return {"categories": _clean(rows), "month": dt_util.now().strftime("%Y-%m"),
                "note": "Monthly amounts, positive = spent. No budget on a row means none is set"}
    if show == "accounts":
        rows = await read(f"SELECT account, role, balance, last_date FROM {table}jarvis_accounts ORDER BY balance DESC", {})
        return {"accounts": _clean(rows), "note": "Only the accounts the bank delivers; no mortgage, pension or shares"}
    if show == "balances":
        start, end = _period(arguments, 12)
        values = {"start": start.strftime("%Y-%m"), "end": end.strftime("%Y-%m")}
        account = str(arguments.get("account") or "").strip()
        if account:
            values["account"] = "%" + account + "%"
        rows = await read(
            f"SELECT ym AS month, account, role, balance FROM {table}jarvis_balances WHERE ym BETWEEN :start AND :end "
            + ("AND account LIKE :account " if account else "") + "ORDER BY ym, account LIMIT 200", values)
        return {"month_end_balances": _clean(rows)}
    if show not in ("totals", "postings"):
        return {"error": "show must be totals, postings, fixed, budget, accounts or balances"}
    start, end = _period(arguments, 12 if show == "totals" else 2)
    where, values = _where(arguments, start, end)
    period = {"from": start.isoformat(), "to": end.isoformat()}
    source = f"FROM {table}jarvis_transactions WHERE {where}"
    summary = _clean(await read(f"SELECT COUNT(*) AS postings, ROUND(SUM(amount)) AS total {source}", values))[0]
    if show == "postings":
        order = "ABS(amount) DESC" if arguments.get("sort") == "largest" else "booked_date DESC, id DESC"
        limit = _limit(arguments)
        rows = _clean(await read(
            f"SELECT booked_date AS date, merchant, text, amount, category, account {source} "
            f"ORDER BY {order} LIMIT {limit}", values))
        for row in rows:
            if row.get("text") in ("", row.get("merchant")):
                row.pop("text", None)
        result = {"period": period, **summary, "rows": rows}
        if summary.get("postings", 0) > len(rows):
            result["shown"] = f"{len(rows)} of {summary['postings']}, " + (
                "the largest" if arguments.get("sort") == "largest" else "the newest")
        return result
    names = [arguments.get("group_by") if arguments.get("group_by") in GROUPS else "category"]
    if arguments.get("then_by") in GROUPS and arguments["then_by"] != names[0]:
        names.append(arguments["then_by"])
    by_time = [name for name in names if name in ("month", "year")]
    order = ", ".join(name for name in by_time) if len(by_time) == len(names) else "ABS(SUM(amount)) DESC"
    limit = _limit(arguments, 60)
    rows = _clean(await read(
        "SELECT " + ", ".join(f"{GROUPS[name]} AS {name}" for name in names)
        + f", ROUND(SUM(amount)) AS total, COUNT(*) AS postings {source} GROUP BY " + ", ".join(names)
        + f" ORDER BY {order} LIMIT {limit}", values))
    result = {"period": period, **summary, "grouped_by": names, "rows": rows}
    if len(rows) == limit:
        result["shown"] = f"the first {limit} groups; narrow the question for the rest"
    return result


async def run_finance_tool(hass, database, arguments):
    """Run JarvisFinance on the recorder's connection; errors come back as data for Jarvis to explain."""
    try:
        arguments = json.loads(arguments or "{}")
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        database = valid_database(database)
        if not database:
            return {"error": "The finance tool is not set up"}

        from homeassistant.components.recorder import get_instance
        from homeassistant.helpers.recorder import session_scope
        from sqlalchemy import text

        instance = get_instance(hass)

        def rows(sql, values):
            with session_scope(session=instance.get_session(), read_only=True) as session:
                return [dict(row._mapping) for row in session.execute(text(sql), values)]

        async def read(sql, values):
            return await instance.async_add_executor_job(rows, sql, values)

        result = await finance(read, database, arguments)
    except Exception as error:  # noqa: BLE001 - a read failure must reach Jarvis as text, not end the call
        _LOGGER.warning("JarvisFinance could not read: %s", error)
        return {"error": f"{type(error).__name__}: could not read the finance data"}
    return json.loads(json.dumps(result, default=str))

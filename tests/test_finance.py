"""Tests for Jarvis' read-only finance tool."""

from datetime import date
from decimal import Decimal
import json

import pytest

from custom_components.ha_agent import finance


class Reader:
    """Stands in for the database: remembers what was asked, answers from a list."""

    def __init__(self, *answers):
        self.asked = []
        self.answers = list(answers)

    async def __call__(self, sql, values):
        self.asked.append((sql, values))
        return self.answers.pop(0) if self.answers else []


def test_only_a_plain_name_is_a_database():
    assert finance.valid_database(" personal_finance ") == "personal_finance"
    for bad in ("", None, "a b", "x`; DROP TABLE y", "a.b", "x" * 65):
        assert finance.valid_database(bad) is None


@pytest.mark.asyncio
async def test_postings_read_only_the_jarvis_view_and_fill_values_in():
    read = Reader([{"postings": 3, "total": Decimal("-250.00")}],
                  [{"date": date(2026, 11, 3), "merchant": "Netto", "text": "Netto", "amount": Decimal("-99.50"),
                    "category": "Dagligvarer", "account": "Madkonto"}])
    result = await finance.finance(read, "money", {
        "show": "postings", "from": "2026-11", "to": "2026-11", "search": "net%to'; --", "direction": "expenses",
        "min_amount": -50, "sort": "largest", "limit": 500})
    assert result["period"] == {"from": "2026-11-01", "to": "2026-11-30"}
    assert result["postings"] == 3 and result["total"] == -250 and result["shown"] == "1 of 3, the largest"
    assert result["rows"] == [{"date": "2026-11-03", "merchant": "Netto", "amount": -99.5,
                               "category": "Dagligvarer", "account": "Madkonto"}]
    for sql, values in read.asked:
        assert "FROM `money`.jarvis_transactions WHERE" in sql and "net" not in sql and "DROP" not in sql
        assert "NOT is_internal AND in_result" in sql and "amount < 0" in sql
        assert values["search"] == "%net\\%to'; --%" and values["smallest"] == 50
    assert read.asked[1][0].endswith("ORDER BY ABS(amount) DESC LIMIT 80")
    json.dumps(result)


@pytest.mark.asyncio
async def test_totals_group_by_what_was_asked():
    read = Reader([{"postings": 2, "total": Decimal("-300")}],
                  [{"month": "2026-10", "total": Decimal("-100"), "postings": 1},
                   {"month": "2026-11", "total": Decimal("-200"), "postings": 1}])
    result = await finance.finance(read, "money", {"show": "totals", "group_by": "month", "then_by": "drop",
                                                   "include_internal": True, "category": "mad"})
    sql, values = read.asked[1]
    assert "ym AS month" in sql and "GROUP BY month ORDER BY month" in sql
    assert "is_internal" not in sql and values["category"] == "%mad%"
    assert [row["total"] for row in result["rows"]] == [-100, -200] and result["grouped_by"] == ["month"]
    read = Reader([{"postings": 0, "total": None}], [])
    result = await finance.finance(read, "money", {"show": "totals", "group_by": "category", "then_by": "month"})
    assert "GROUP BY category, month ORDER BY ABS(SUM(amount)) DESC" in read.asked[1][0]
    assert result["postings"] == 0 and "total" not in result


@pytest.mark.asyncio
async def test_the_other_views_and_an_unknown_one():
    for show, view in (("fixed", "jarvis_recurring"), ("budget", "jarvis_categories"),
                       ("accounts", "jarvis_accounts"), ("balances", "jarvis_balances")):
        read = Reader([])
        await finance.finance(read, "money", {"show": show, "account": "mad"})
        assert len(read.asked) == 1 and f"`money`.{view}" in read.asked[0][0]
    read = Reader()
    assert "error" in await finance.finance(read, "money", {"show": "everything"}) and not read.asked


@pytest.mark.asyncio
async def test_bad_arguments_and_a_missing_database_come_back_as_errors():
    assert "error" in await finance.run_finance_tool(None, "money", "not json")
    assert (await finance.run_finance_tool(None, "", "{}"))["error"] == "The finance tool is not set up"
    assert (await finance.run_finance_tool(None, "a b", '{"show": "accounts"}'))["error"] == "The finance tool is not set up"

"""The accountant reads the salon's books, and never writes to them.

Whole turns with a scripted model, as in `test_turns.py`, whose helpers this uses.
"""

from datetime import date

from fastapi import FastAPI
from httpx import AsyncClient

from tests.modules.ai_agents.test_turns import (  # noqa: F401  (salon is a fixture)
    FINAL,
    Script,
    chat,
    salon,
    subscribe_to_studio,
    use_model,
)


async def test_without_books_the_tools_say_so(app: FastAPI, client: AsyncClient, salon):  # noqa: F811
    await subscribe_to_studio(client, salon)
    script = Script(
        ("get_profit_and_loss", {}),
        (FINAL, {"reply": "Set up Accounting to see your profit."}),
    )
    use_model(app, script)

    response = await chat(client, salon, "accountant_agent", message="What was my profit?")

    assert response.status_code == 200, response.text
    assert script.tool_returns[0]["books"] == "not_set_up"


async def test_profit_and_cash_come_from_the_ledger(app: FastAPI, client: AsyncClient, salon):  # noqa: F811
    await subscribe_to_studio(client, salon)
    tenant, business = salon["tenant"], salon["business"]
    books = f"/api/v1/tenants/{tenant.id}/accounting/businesses/{business.id}"
    assert (
        await client.post(f"{books}/setup", json={"books_start_date": "2026-01-01"})
    ).status_code == 201
    accounts = {
        a["system_key"]: a["id"]
        for a in (await client.get(f"{books}/accounts")).json()["items"]
        if a["system_key"]
    }
    today = date.today().isoformat()
    await client.post(
        f"{books}/journal-entries",
        json={
            "posting_date": today,
            "memo": "Takings",
            "lines": [
                {"account_id": accounts["bank"], "debit": "900.00"},
                {"account_id": accounts["service_revenue"], "credit": "900.00"},
            ],
        },
    )
    script = Script(
        ("get_profit_and_loss", {}),
        ("get_cash_position", {}),
        (
            FINAL,
            {
                "reply": "Net profit for the last 30 days: 900.00 SAR, all in the bank.",
                "metrics_used": ["net_profit", "cash_position"],
            },
        ),
    )
    use_model(app, script)

    response = await chat(client, salon, "accountant_agent", message="How much profit did I make?")

    assert response.status_code == 200, response.text
    profit, cash = script.tool_returns
    assert profit["net_profit"] == "900.00"
    assert cash["bank"] == "900.00"
    body = response.json()
    assert body["requires_human_handoff"] is False
    assert "900.00" in body["reply"]

"""Schema selection: which tables go into the prompt for a question.

The first tests use a small made-up shop schema (no database), to show the rules work
on any domain; the last ones run on the seeded school database.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
import sqlglot
import yaml
from langchain_core.messages import AIMessage
from sqlglot import exp

from app.agent.schema_select import SchemaIndex
from app.agent.tools import SchemaCatalog
from app.config import get_settings
from app.db import Database

SHOP_TABLES = {
    "customers": "Customers (khách hàng, người mua).",
    "orders": "Orders (đơn hàng) placed by a customer.",
    "order_items": "Lines of an order: which product, how many (số lượng).",
    "products": "Products (sản phẩm, mặt hàng). Prices are in price_history.",
    "price_history": "Price of a product over time (giá bán).",
    "warehouses": "Warehouses (kho hàng).",
}
SHOP_COLUMNS = {
    "customers": [["id", "bigint", False, ""], ["full_name", "text", False, "tên khách"]],
    "orders": [["id", "bigint", False, ""], ["customer_id", "bigint", False, ""]],
    "order_items": [
        ["order_id", "bigint", False, ""],
        ["product_id", "bigint", False, ""],
        ["quantity", "integer", False, "số lượng"],
    ],
    "products": [["id", "bigint", False, ""], ["name", "text", False, "tên sản phẩm"]],
    "price_history": [["product_id", "bigint", False, ""], ["price", "numeric", False, ""]],
    "warehouses": [["id", "bigint", False, ""], ["city", "text", False, "thành phố"]],
}
SHOP_CONSTRAINTS = {
    "orders": ["FOREIGN KEY (customer_id) REFERENCES customers(id)"],
    "order_items": [
        "FOREIGN KEY (order_id) REFERENCES orders(id)",
        "FOREIGN KEY (product_id) REFERENCES products(id)",
    ],
    "price_history": ["FOREIGN KEY (product_id) REFERENCES products(id)"],
}


@pytest.fixture
def shop() -> SchemaIndex:
    values = {"warehouses": ["Hà Nội", "Đà Nẵng"]}
    return SchemaIndex.build(SHOP_TABLES, SHOP_COLUMNS, SHOP_CONSTRAINTS, values)


def test_tables_between_matched_ones_are_added_for_joins(shop: SchemaIndex) -> None:
    selection = shop.select("Khách hàng nào mua nhiều sản phẩm nhất?")

    assert {"customers", "products"} <= set(selection.matched)
    assert {"orders", "order_items"} <= set(selection.added_for_joins)
    assert "warehouses" not in selection.tables
    assert "order_items oi JOIN orders or ON or.id = oi.order_id" not in selection.joins
    assert "order_items oi JOIN orders ord ON ord.id = oi.order_id" in selection.joins


def test_a_table_named_in_a_comment_comes_along(shop: SchemaIndex) -> None:
    selection = shop.select("Có bao nhiêu sản phẩm?")

    assert "price_history" in selection.referenced  # products comment names it


def test_values_of_lookup_tables_are_searchable(shop: SchemaIndex) -> None:
    assert "warehouses" in shop.select("Hàng ở Đà Nẵng").matched


def test_follow_up_keeps_the_tables_of_the_previous_query(shop: SchemaIndex) -> None:
    selection = shop.select(
        "Còn tháng trước thì sao?",
        previous_question="Có bao nhiêu đơn hàng?",
        previous_sql="SELECT COUNT(*) FROM orders",
    )
    assert "orders" in selection.tables


def test_nothing_matched_keeps_every_table(shop: SchemaIndex) -> None:
    selection = shop.select("xyz")

    assert selection.fallback and selection.tables == list(SHOP_TABLES)


# -- school database ---------------------------------------------------------------------

USERS = {"admin": ("admin", 1), "gv01": ("teacher", 2), "hs001": ("student", 32)}
EVAL = Path(__file__).parent / "eval_questions.yaml"


@pytest.fixture(scope="module")
def catalog() -> Iterator[SchemaCatalog]:
    try:
        db = Database(get_settings())
        db.run_readonly("admin", 1, "SELECT 1")
    except (psycopg.Error, ValueError) as exc:
        pytest.skip(f"database not available: {exc}")
    yield SchemaCatalog(db)
    db.close()


def _tables(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    return {t.name for t in tree.find_all(exp.Table)} - ctes


def test_every_table_of_the_reference_sql_is_selected(catalog: SchemaCatalog) -> None:
    """Schema recall on the evaluation set: a missed table means a wrong answer."""
    missed = []
    previous_question, previous_sql = "", None
    for item in yaml.safe_load(EVAL.read_text(encoding="utf-8")):
        reference = (item.get("expect") or {}).get("reference_sql")
        if not reference:
            continue
        role, user_id = USERS[item["user"]]
        follow_up = item.get("group") == "follow_up"
        selection = catalog.index(role, user_id).select(
            item["question"],
            previous_question if follow_up else "",
            previous_sql if follow_up else None,
        )
        gap = _tables(reference) - set(selection.tables)
        if gap:
            missed.append((item["id"], sorted(gap)))
        previous_question, previous_sql = item["question"], reference
    assert missed == []


def _count_teachers() -> list[AIMessage]:
    from tests.test_graph import sql_call

    return [sql_call("SELECT COUNT(*) FROM teachers"), AIMessage("30")]


def test_retrieve_mode_puts_only_the_chosen_tables_in_the_prompt(
    catalog: SchemaCatalog,
) -> None:
    from app.agent.graph import Agent
    from tests.test_graph import ScriptedModel

    settings = get_settings().model_copy(update={"schema_mode": "retrieve"})
    agent = Agent(
        settings=settings,
        db=catalog.db,
        llm=ScriptedModel(messages=iter(_count_teachers())),
    )

    trace = agent.ask("Trường có bao nhiêu giáo viên?", 1, "admin").trace

    assert trace is not None and trace.system_prompt is not None
    prompt = trace.system_prompt
    assert "Các bảng liên quan đến câu hỏi" in prompt
    assert "- teachers(" in prompt
    assert "- scores(" not in prompt  # not needed for this question: name only
    assert "- scores:" in prompt
    step = next(s for s in trace.steps if s.kind == "node" and s.name == "select_schema")
    assert "teachers" in step.detail["output"]["schema"]["matched"]


def test_full_mode_keeps_the_whole_schema(catalog: SchemaCatalog) -> None:
    from app.agent.graph import Agent
    from tests.test_graph import ScriptedModel

    settings = get_settings().model_copy(update={"schema_mode": "full"})
    agent = Agent(
        settings=settings,
        db=catalog.db,
        llm=ScriptedModel(messages=iter(_count_teachers())),
    )

    trace = agent.ask("Trường có bao nhiêu giáo viên?", 1, "admin").trace

    assert trace is not None and "- scores(" in (trace.system_prompt or "")

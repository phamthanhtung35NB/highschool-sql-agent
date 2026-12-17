"""How schema selection holds up as the database grows (no LLM call).

Adds synthetic tables from other school domains (library, canteen, admissions, clubs,
HR...) to the real catalog. Their comments reuse words of the real tables on purpose
("mượn sách của học sinh", "điểm thi tuyển sinh", "giáo viên phụ trách") so they
compete with the right tables. For each size it reports, over the evaluation set:
schema recall (every table of the reference SQL selected), tables selected, and the
size of the schema part of the prompt in full and retrieve mode.

Usage: uv run python scripts/schema_scale.py [--sizes 0,100,200,500]
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
from pathlib import Path

import sqlglot
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent.prompts import full_schema_block, retrieved_schema_block  # noqa: E402
from app.agent.schema_select import SchemaIndex  # noqa: E402
from app.agent.tools import SchemaCatalog  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import Database  # noqa: E402

USERS = {"admin": ("admin", 1), "gv01": ("teacher", 2), "hs001": ("student", 32)}

# (domain, Vietnamese name, entities) — each entity: (table suffix, comment, columns)
DOMAINS = [
    ("library", "thư viện", [
        ("books", "Sách trong thư viện (đầu sách, tác giả, thể loại).", ["title", "author"]),
        ("loans", "Lượt mượn sách của học sinh và giáo viên, ngày mượn, ngày trả.",
         ["borrowed_on", "returned_on"]),
        ("fines", "Tiền phạt trả sách muộn của học sinh.", ["amount"]),
    ]),
    ("canteen", "căn tin", [
        ("menus", "Thực đơn căn tin theo ngày.", ["day", "dish"]),
        ("meals", "Suất ăn bán trú của học sinh theo lớp.", ["served_on", "price"]),
        ("payments", "Tiền ăn bán trú học sinh đã nộp.", ["amount", "paid_on"]),
    ]),
    ("admission", "tuyển sinh", [
        ("candidates", "Thí sinh đăng ký tuyển sinh lớp 10.", ["full_name", "birth_date"]),
        ("exam_scores", "Điểm thi tuyển sinh vào lớp 10 theo môn Toán, Ngữ văn, Tiếng Anh.",
         ["subject", "score"]),
        ("rooms", "Phòng thi tuyển sinh và giám thị (giáo viên coi thi).", ["room", "proctor"]),
    ]),
    ("club", "câu lạc bộ", [
        ("clubs", "Câu lạc bộ của trường, giáo viên phụ trách.", ["name"]),
        ("members", "Học sinh tham gia câu lạc bộ theo năm học.", ["joined_on"]),
        ("events", "Sự kiện, buổi sinh hoạt câu lạc bộ trong học kỳ.", ["held_on"]),
    ]),
    ("hr", "nhân sự", [
        ("contracts", "Hợp đồng lao động của giáo viên và nhân viên.", ["start_date"]),
        ("salaries", "Bảng lương hằng tháng của giáo viên.", ["month", "amount"]),
        ("leaves", "Đơn nghỉ phép của giáo viên, số buổi nghỉ.", ["days"]),
    ]),
    ("asset", "tài sản", [
        ("equipment", "Thiết bị dạy học, máy chiếu theo phòng học, lớp học.", ["name"]),
        ("inventory", "Kiểm kê thiết bị theo học kỳ.", ["checked_on"]),
        ("repairs", "Phiếu sửa chữa thiết bị, chi phí sửa.", ["cost"]),
    ]),
    ("health", "y tế", [
        ("checkups", "Khám sức khỏe định kỳ của học sinh theo năm học.", ["height", "weight"]),
        ("visits", "Lượt học sinh đến phòng y tế, lý do.", ["reason"]),
    ]),
    ("transport", "xe đưa đón", [
        ("routes", "Tuyến xe đưa đón học sinh.", ["name"]),
        ("riders", "Học sinh đăng ký xe đưa đón, phí xe theo học kỳ.", ["fee"]),
    ]),
    ("discipline", "nề nếp", [
        ("violations", "Vi phạm nề nếp của học sinh: đi muộn cổng trường, đồng phục.",
         ["kind", "noted_on"]),
        ("rewards", "Khen thưởng học sinh giỏi, học sinh tiêu biểu theo học kỳ.", ["title"]),
    ]),
    ("dorm", "ký túc xá", [
        ("rooms", "Phòng ký túc xá và số giường.", ["beds"]),
        ("residents", "Học sinh ở ký túc xá theo năm học, tiền phòng.", ["fee"]),
    ]),
]


def synthetic(count: int, seed: int = 7) -> tuple[dict, dict, dict]:
    """`count` tables cycling through the domains; each links to the real students or
    teachers table and to the first table of its domain."""
    rng = random.Random(seed)
    tables, columns, constraints = {}, {}, {}
    made = 0
    copy = 0
    while made < count:
        for domain, _label, entities in DOMAINS:
            root = None
            for suffix, comment, cols in entities:
                if made >= count:
                    break
                name = f"{domain}_{suffix}" + (f"_v{chr(97 + copy)}" if copy else "")
                tables[name] = comment
                columns[name] = [["id", "bigint", False, ""]] + [
                    [c, "text", True, ""] for c in cols
                ]
                keys = []
                person = rng.choice(["students", "teachers"])
                keys.append(f"FOREIGN KEY ({person[:-1]}_id) REFERENCES {person}(id)")
                if root:
                    keys.append(f"FOREIGN KEY ({root}_id) REFERENCES {root}(id)")
                constraints[name] = keys
                root = root or name
                made += 1
        copy += 1
    return tables, columns, constraints


def reference_tables(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {cte.alias_or_name for cte in tree.find_all(sqlglot.exp.CTE)}
    return {t.name for t in tree.find_all(sqlglot.exp.Table)} - ctes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", default="0,100,200,500")
    args = parser.parse_args()
    catalog = SchemaCatalog(Database(get_settings()))
    items = yaml.safe_load((ROOT / "tests/eval_questions.yaml").read_text(encoding="utf-8"))
    items = [i for i in items if (i.get("expect") or {}).get("reference_sql")]

    print("| Bảng (thật + giả) | Schema recall | Bảng chọn TB | Schema `full` (ký tự) "
          "| Schema `retrieve` TB (ký tự) |")
    print("| --- | --- | --- | --- | --- |")
    for extra in (int(s) for s in args.sizes.split(",")):
        hits, chosen, full_sizes, retrieved_sizes = 0, [], [], []
        previous_question, previous_sql = "", None
        for item in items:
            role, user_id = USERS[item["user"]]
            real_tables = catalog.tables(role, user_id)
            names = list(real_tables)
            real_columns = catalog._columns(role, user_id, names)
            real_constraints = catalog._constraints(role, user_id, names)
            values = catalog._lookup_values(role, user_id, real_columns)
            fake_tables, fake_columns, fake_constraints = synthetic(extra)
            index = SchemaIndex.build(
                {**real_tables, **fake_tables},
                {**real_columns, **fake_columns},
                {**real_constraints, **fake_constraints},
                values,
            )
            follow_up = item.get("group") == "follow_up"
            selection = index.select(
                item["question"],
                previous_question if follow_up else "",
                previous_sql if follow_up else None,
            )
            hits += reference_tables(item["expect"]["reference_sql"]) <= set(selection.tables)
            chosen.append(len(selection.tables))
            lines = dict(catalog.table_lines(role, user_id))
            lines.update(
                {t: f"- {t}({', '.join(c[0] for c in cols)})" for t, cols in fake_columns.items()}
            )
            comments = {**real_tables, **fake_tables}
            full_sizes.append(len(full_schema_block("\n".join(lines.values()))))
            retrieved_sizes.append(
                len(
                    retrieved_schema_block(
                        lines, comments, selection.tables, selection.joins, index.sql_aliases
                    )
                )
            )
            previous_question, previous_sql = item["question"], item["expect"]["reference_sql"]
        total = len(catalog.tables("admin", 1)) + extra
        print(
            f"| {total} | {hits} / {len(items)} | {statistics.mean(chosen):.1f} "
            f"| {statistics.mean(full_sizes):,.0f} | {statistics.mean(retrieved_sizes):,.0f} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

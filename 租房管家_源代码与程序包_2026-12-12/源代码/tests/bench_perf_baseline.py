"""性能基线：启动/导入、峰值内存、典型查询与出账耗时。

阶段 A 只测量、写报告，不改业务行为。输出 Markdown 到 stdout；
也可由调用方重定向到 Context 的 internal/perf-baseline.md。

运行（在「源代码」目录）::

    python tests/bench_perf_baseline.py
    python tests/bench_perf_baseline.py --rooms 3000 --bills-per-room 3
"""

from __future__ import annotations

import argparse
import datetime as dt
import gc
import os
import resource
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any, Callable

_SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(_SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SOURCE_ROOT))


def _rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux: KB；macOS: bytes。云端为 Linux。
    if sys.platform == "darwin":
        return usage / (1024 * 1024)
    return usage / 1024.0


def _timed(label: str, fn: Callable[[], Any], repeat: int = 1) -> dict[str, Any]:
    samples: list[float] = []
    result = None
    for _ in range(repeat):
        started = time.perf_counter()
        result = fn()
        samples.append(time.perf_counter() - started)
    return {
        "label": label,
        "seconds_mean": statistics.mean(samples),
        "seconds_min": min(samples),
        "seconds_max": max(samples),
        "repeat": repeat,
        "result": result,
    }


def _measure_import(module_name: str) -> dict[str, Any]:
    code = (
        "import time, importlib\n"
        f"t=time.perf_counter(); importlib.import_module({module_name!r}); "
        "print(f'{time.perf_counter()-t:.6f}')\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(_SOURCE_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    started = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(_SOURCE_ROOT),
        env=env,
        check=False,
    )
    wall = time.perf_counter() - started
    import_s = None
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            import_s = float(proc.stdout.strip().splitlines()[-1])
        except ValueError:
            import_s = None
    return {
        "module": module_name,
        "import_seconds": import_s,
        "subprocess_wall_seconds": wall,
        "returncode": proc.returncode,
        "stderr_tail": (proc.stderr or "")[-400:],
    }


def _seed_large_db(db: Any, rooms: int, bills_per_room: int) -> dict[str, int]:
    """灌库：同一连接批量写入，避免每条记录开关库（B6 连接复用）。"""
    bill_count = 0
    reading_count = 0
    with db.get_connection() as conn:
        for index in range(rooms):
            room_no = f"P-{index:05d}"
            # 交错状态与交租日，贴近真实筛选。
            status = db.ROOM_STATUS_RENTED if index % 5 else db.ROOM_STATUS_VACANT
            day = 1 + (index % 28)
            room_id = db.add_room(
                room_no,
                tenant_name=f"租客{index}",
                monthly_rent=1000 + (index % 50) * 10,
                water_price=3.5,
                electric_price=1.2,
                hot_water_price=8,
                fixed_fee=30,
                next_pay_date=f"2026-12-{day:02d}" if status == db.ROOM_STATUS_RENTED else "",
                end_date=f"2027-{(1 + index % 12):02d}-{day:02d}"
                if status == db.ROOM_STATUS_RENTED
                else "",
                status=status,
                conn=conn,
            )
            if status != db.ROOM_STATUS_RENTED:
                continue
            db.add_meter_reading(
                room_id,
                "2026-11-01",
                water_reading=100 + index,
                electric_reading=200 + index,
                hot_water_reading=30 + (index % 10),
                conn=conn,
            )
            reading_count += 1
            for offset in range(bills_per_room):
                month_index = 1 + offset
                bill_month = f"2026-{month_index:02d}"
                start, end = db.default_rent_period_for_pay_day(bill_month, day)
                due = start
                status_bill = (
                    db.BILL_STATUS_PAID
                    if offset < bills_per_room - 1
                    else db.BILL_STATUS_UNPAID
                )
                kwargs: dict[str, Any] = {
                    "rent_amount": 1000 + (index % 50) * 10,
                    "water_fee": 10,
                    "electric_fee": 20,
                    "hot_water_fee": 5,
                    "other_fee": 30,
                    "due_date": due,
                    "rent_start_date": start,
                    "rent_end_date": end,
                    "status": status_bill,
                    "conn": conn,
                }
                if status_bill == db.BILL_STATUS_PAID:
                    kwargs["paid_date"] = due
                db.add_bill(room_id, bill_month, **kwargs)
                bill_count += 1
    return {
        "rooms": rooms,
        "bills": bill_count,
        "readings": reading_count,
    }


def run_baseline(rooms: int, bills_per_room: int) -> dict[str, Any]:
    import_stats = [
        _measure_import("database"),
        _measure_import("notifier"),
        _measure_import("exporter"),
    ]
    # main 依赖 tkinter；无 DISPLAY 时可能失败，单独记录。
    main_import = _measure_import("main")

    import database as db

    tmp = tempfile.TemporaryDirectory(prefix="rent_perf_")
    original = db.DB_PATH
    db.DB_PATH = os.path.join(tmp.name, db.DB_FILENAME)

    tracemalloc.start()
    gc.collect()
    rss_before = _rss_mb()

    init_cold = _timed("init_db_cold", lambda: db.init_db())
    init_hot = _timed("init_db_hot", lambda: db.init_db(), repeat=5)

    seed = _timed(
        "seed_large_db",
        lambda: _seed_large_db(db, rooms, bills_per_room),
    )
    counts = seed.pop("result") or {}

    list_rooms = _timed("list_rooms", lambda: len(db.list_rooms()), repeat=5)
    list_bills_all = _timed(
        "list_bills_all",
        lambda: len(db.list_bills()),
        repeat=3,
    )
    list_bills_month = _timed(
        "list_bills_month_2026_01",
        lambda: len(db.list_bills(bill_month="2026-01")),
        repeat=5,
    )
    overdue = _timed(
        "get_overdue_bills",
        lambda: len(db.get_overdue_bills(today="2026-12-12")),
        repeat=5,
    )
    due_soon = _timed(
        "get_due_soon_bills",
        lambda: len(db.get_due_soon_bills(days=7, today="2026-12-12")),
        repeat=5,
    )
    warnings = _timed(
        "get_startup_warnings",
        lambda: db.get_startup_warnings(today="2026-12-12"),
        repeat=3,
    )
    warn_obj = warnings.pop("result")
    warning_sizes = {
        "overdue": len(warn_obj["overdue_bills"]),
        "due_soon": len(warn_obj["due_soon_bills"]),
        "upcoming": len(warn_obj["upcoming_pay_rooms"]),
        "expiring": len(warn_obj["expiring_contracts"]),
    }

    # 典型出账：选一个在租房，算租金 + 水电 + create_bill
    def _one_billing() -> int:
        rented = [
            room
            for room in db.list_rooms()
            if room.get("status") == db.ROOM_STATUS_RENTED
        ]
        room = rented[0]
        room_id = int(room["id"])
        period = db.calculate_period_rent(
            room["monthly_rent"], "2027-06-01", "2027-06-30"
        )
        prev = db.get_latest_utility_readings(room_id)
        water_prev = float((prev.get("water") or {}).get("reading") or 0)
        elec_prev = float((prev.get("electric") or {}).get("reading") or 0)
        hot_prev = float((prev.get("hot_water") or {}).get("reading") or 0)
        water_fee = db.calc_utility_fee(5, room["water_price"])
        electric_fee = db.calc_utility_fee(20, room["electric_price"])
        hot_fee = db.calc_utility_fee(2, room["hot_water_price"])
        _reading_id, bill_id = db.create_bill_with_optional_reading(
            room_id=room_id,
            bill_month="2027-06",
            rent_amount=period["rent_amount"],
            water_usage=5,
            water_fee=water_fee,
            electric_usage=20,
            electric_fee=electric_fee,
            hot_water_usage=2,
            hot_water_fee=hot_fee,
            other_fee=float(room["fixed_fee"]),
            due_date="2027-06-01",
            # 抄表日不得晚于「今天」；固定 2026-12-12 在日历早一天的环境会失败。
            reading_date=dt.date.today().isoformat(),
            prev_water_reading=water_prev,
            prev_electric_reading=elec_prev,
            prev_hot_water_reading=hot_prev,
            current_water_reading=water_prev + 5,
            current_electric_reading=elec_prev + 20,
            current_hot_water_reading=hot_prev + 2,
            rent_start_date="2027-06-01",
            rent_end_date="2027-06-30",
            rent_calc_note=period["calc_note"],
            save_meter_reading=True,
        )
        return bill_id

    billing = _timed("create_bill_with_optional_reading", _one_billing)

    # N+1 对照：逐房 get_bill_by_month vs 一次 list_bills
    sample_rooms = [
        room
        for room in db.list_rooms()[:200]
        if room.get("status") == db.ROOM_STATUS_RENTED
    ]

    def _n_plus_one() -> int:
        total = 0
        for room in sample_rooms:
            row = db.get_bill_by_month(int(room["id"]), "2026-01")
            if row:
                total += 1
        return total

    n1 = _timed("n_plus_one_get_bill_by_month_x200", _n_plus_one)
    bulk = _timed(
        "list_bills_then_filter_month",
        lambda: len([b for b in db.list_bills() if b.get("bill_month") == "2026-01"]),
    )

    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_after = _rss_mb()

    db.DB_PATH = original
    tmp.cleanup()

    return {
        "meta": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "rooms_requested": rooms,
            "bills_per_room": bills_per_room,
            "counts": counts,
            "warning_sizes": warning_sizes,
        },
        "imports": import_stats,
        "main_import": main_import,
        "timings": [
            init_cold,
            init_hot,
            seed,
            list_rooms,
            list_bills_all,
            list_bills_month,
            overdue,
            due_soon,
            warnings,
            billing,
            n1,
            bulk,
        ],
        "memory": {
            "rss_before_mb": round(rss_before, 2),
            "rss_after_mb": round(rss_after, 2),
            "tracemalloc_current_mb": round(current / (1024 * 1024), 3),
            "tracemalloc_peak_mb": round(peak / (1024 * 1024), 3),
        },
    }


def render_markdown(data: dict[str, Any]) -> str:
    meta = data["meta"]
    lines = [
        "# 租房管家性能基线（阶段 A）",
        "",
        f"- 采集时间环境：Python {meta['python']} / platform `{meta['platform']}`",
        f"- 构造规模：请求 {meta['rooms_requested']} 房源，每在租房 "
        f"{meta['bills_per_room']} 张账单；实际写入 {meta['counts']}",
        f"- 预警集合大小（today=2026-12-12）：{meta['warning_sizes']}",
        "",
        "## 导入耗时（子进程冷导入）",
        "",
        "| 模块 | import 秒 | 子进程墙钟秒 | 退出码 |",
        "|------|-----------|--------------|--------|",
    ]
    for row in data["imports"] + [data["main_import"]]:
        lines.append(
            f"| `{row['module']}` | {row['import_seconds']!s} | "
            f"{row['subprocess_wall_seconds']:.4f} | {row['returncode']} |"
        )
    if data["main_import"]["returncode"] != 0:
        lines.append("")
        lines.append(
            f"> `main` 导入失败（常见于无 DISPLAY/tk）："
            f"`{data['main_import']['stderr_tail'][:200]}`"
        )

    lines.extend(
        [
            "",
            "## 操作耗时",
            "",
            "| 操作 | 平均秒 | 最小 | 最大 | 重复 |",
            "|------|--------|------|------|------|",
        ]
    )
    for timing in data["timings"]:
        lines.append(
            f"| `{timing['label']}` | {timing['seconds_mean']:.4f} | "
            f"{timing['seconds_min']:.4f} | {timing['seconds_max']:.4f} | "
            f"{timing['repeat']} |"
        )

    mem = data["memory"]
    lines.extend(
        [
            "",
            "## 内存",
            "",
            f"- RSS（seed 前）: **{mem['rss_before_mb']} MB**",
            f"- RSS（操作后峰值统计）: **{mem['rss_after_mb']} MB**",
            f"- tracemalloc current / peak: "
            f"**{mem['tracemalloc_current_mb']} / {mem['tracemalloc_peak_mb']} MB**",
            "",
            "## 观察到的热点（代码审阅，阶段 A 不改行为）",
            "",
            "1. **短连接风暴**：`get_connection` 在几乎每个 API 开/关 sqlite；"
            "首页 `get_startup_warnings` 内部多次独立查询 → 多次建连。"
            "大库下列表/刷新会被连接开销放大。",
            "2. **类 N+1 风险**：UI 若对每行再查 `get_bill` / `get_room` / "
            "`get_latest_utility_readings`（出账页选房、账单列表辅助信息），"
            "会放大为 O(n) 次短连接。基线中 "
            "`n_plus_one_get_bill_by_month_x200` 可与一次 `list_bills` 对照。",
            "3. **索引现状**：已有 "
            "`idx_rooms_status_pay/end`、`idx_meter_room_date`、"
            "`idx_bills_status_due`；缺少例如 "
            "`bills(room_id, bill_month)` 显式查询索引"
            "（虽有 UNIQUE 约束，迁移后需确认 sqlite 自动索引仍在）、"
            "以及按 `bill_month` 全局筛选的辅助索引。",
            "4. **界面全量重建**：`refresh_home` / `refresh_rooms` / "
            "`refresh_bill_list` 倾向清空后重建 Treeview/行；"
            "数据变多时主线程卡顿会先于 SQL 成为体感瓶颈。",
            "5. **出账路径**：`create_bill_with_optional_reading` 单次可接受；"
            "批量补历史账时若循环调用，短连接 + 重叠校验全表扫描会变慢。",
            "6. **导入成本**：`database`/`notifier`/`exporter` 轻；"
            "`main` 含大量 tk 类定义，冷启动主要在 GUI 构建而非 SQL。",
            "",
            "## 优化计划（仅在金标准快照绿、行为不变时执行；索引必须迁移）",
            "",
            "| 优先级 | 项 | 做法 | 风险控制 |",
            "|--------|----|------|----------|",
            "| P0 | 警告/首页一次连接 | `get_startup_warnings` 共用一个 `conn` |"
            " 快照对比 reminders JSON |",
            "| P0 | UI 避免 N+1 | 列表接口返回 join 所需列，禁止行内再查 |"
            " 界面测试 + 快照 |",
            "| P1 | 读写连接策略 | 只读查询可复用线程内连接；写入保持短事务 |"
            " #4 锁与 IMMEDIATE 语义 |",
            "| P1 | 账单列表索引 | 若 EXPLAIN 显示扫描，经 `user_version` 加索引 + `.bak` |"
            " 迁移演练 + 金额指纹 |",
            "| P2 | Treeview 增量刷新 | 按 id 差分更新，避免全量 delete/insert |"
            " 截图/点击流测试 |",
            "| P2 | 启动惰性加载 | 非当前 Tab 延迟 build |"
            " 启动时间基线对比 |",
            "",
            "## 重跑命令",
            "",
            "```bash",
            "cd 租房管家_源代码与程序包_2026-12-12/源代码",
            "python tests/bench_perf_baseline.py --rooms 3000 --bills-per-room 3",
            "```",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="租房管家性能基线")
    parser.add_argument("--rooms", type=int, default=3000)
    parser.add_argument("--bills-per-room", type=int, default=3)
    args = parser.parse_args(argv)
    data = run_baseline(rooms=args.rooms, bills_per_room=args.bills_per_room)
    sys.stdout.write(render_markdown(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

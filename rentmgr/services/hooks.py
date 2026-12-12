"""测试用崩溃注入点；生产默认无开销。"""

from __future__ import annotations


def _crash_point(name: str) -> None:
    """读取 ``database`` 门面上的 ``_CRASH_HOOK``（测试可 patch）。"""
    import database as db_facade

    hook = db_facade._CRASH_HOOK
    if hook is not None:
        hook(name)
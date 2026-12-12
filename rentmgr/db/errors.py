"""数据库连接 / schema 相关异常。"""

from __future__ import annotations


class SchemaTooNewError(RuntimeError):
    """数据库 user_version 高于当前程序支持版本；拒绝打开，绝不降级改写。"""


class DatabaseIntegrityError(RuntimeError):
    """PRAGMA quick_check 失败；提示备份，不自动覆盖原库。"""


class InstanceLockError(RuntimeError):
    """无法获取单实例锁（另一进程正在使用同一目录下的库）。"""


class DataHomeConflictError(RuntimeError):
    """旧位置与文档目录各有一份 rent.db 且内容不一致；禁止自动合并或覆盖。"""


class UpgradeBackupError(RuntimeError):
    """结构升级前备份失败；拒绝继续迁移，以免升级后无法恢复。"""

"""单实例文件锁。"""

from __future__ import annotations

import os
from typing import Any

from rentmgr.db.errors import InstanceLockError
from rentmgr.db.connection_paths import LOCK_FILENAME, _lock_path_for_db


class InstanceLock:
    """进程级单实例锁（OS 文件锁）。

    崩溃后操作系统会释放锁，因此锁文件残留不会永久挡启动；
    新进程仍可抢到锁。仅当另一存活实例持有锁时才拒绝启动。
    """

    def __init__(self, lock_path: str) -> None:
        self.lock_path = lock_path
        self._handle: Any = None

    @property
    def acquired(self) -> bool:
        return self._handle is not None

    def acquire(self) -> None:
        if self._handle is not None:
            return
        parent = os.path.dirname(self.lock_path)
        try:
            if parent:
                os.makedirs(parent, exist_ok=True)
            handle = open(self.lock_path, "a+b")
        except OSError as exc:
            # 目录不可写 / 路径被占用等 I/O 故障：与「已有实例在跑」是两回事，
            # 必须给出可操作的提示，而不是把裸 PermissionError 抛给用户。
            raise InstanceLockError(
                "无法创建单实例锁文件，无法确认是否已有「租房管家」在运行。\n"
                f"锁文件：{self.lock_path}\n"
                f"原因：{exc}\n"
                "请确认数据目录存在、且当前用户对它有写入权限"
                "（不要放在只读目录或受保护的系统目录下），然后重新打开。"
            ) from exc
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() < 1:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            try:
                handle.close()
            except OSError:
                pass
            raise InstanceLockError(
                "检测到已有「租房管家」正在使用同一目录下的数据。\n"
                "请先关闭另一个窗口，再重新打开，避免同时改同一份 rent.db。\n"
                "若确认没有其他窗口在运行（例如上次异常退出），"
                "直接再试一次即可；锁由系统在进程结束后自动释放，"
                f"一般无需手动删除 {LOCK_FILENAME}。"
            ) from exc

        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\n".encode("ascii", errors="replace"))
            handle.flush()
        except OSError:
            # PID 仅作提示；锁本身已拿到。
            pass
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            if os.name == "nt":
                import msvcrt

                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                handle.close()
            except OSError:
                pass
            if os.name == "nt":
                try:
                    os.remove(self.lock_path)
                except OSError:
                    # Windows 上偶发占用或残留；不影响下次启动（靠 OS 锁判定）。
                    pass

    def __enter__(self) -> "InstanceLock":
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def acquire_instance_lock(
    db_path: str | os.PathLike[str] | None = None,
) -> InstanceLock:
    """获取与数据库同目录的单实例锁；失败抛 InstanceLockError。"""
    lock = InstanceLock(_lock_path_for_db(db_path))
    lock.acquire()
    return lock


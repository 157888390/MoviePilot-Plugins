"""Persistent incomplete-NFO records, stored through MoviePilot's plugin data API."""
from __future__ import annotations

import copy
import os
import math
import threading
import time
from typing import Any, Callable, Dict, List, Optional


class PendingList:
    KEY = "pending_nfo_v1"

    def __init__(self, load: Callable, save: Callable, clock: Callable = time.time):
        self._save = save
        self._clock = clock
        self._lock = threading.RLock()
        data = load(self.KEY)
        if data is None:
            data = {}
        if not isinstance(data, dict) or data.get("version", 1) != 1:
            raise ValueError("待补全列表格式或版本不受支持")
        self._items: Dict[str, Dict[str, Any]] = {}
        if not isinstance(data.get("items", []), list):
            raise ValueError("待补全列表必须包含记录数组")
        for item in data.get("items", []):
            if not isinstance(item, dict) or not item.get("path"):
                raise ValueError("待补全列表存在无效记录")
            if (not isinstance(item["path"], str)
                    or not isinstance(item.get("missing"), list)
                    or not all(isinstance(field, str) for field in item["missing"])
                    or not isinstance(item.get("attempts"), int) or item["attempts"] < 0
                    or not isinstance(item.get("reason"), str)
                    or not all(isinstance(item.get(field), (int, float)) and math.isfinite(item[field])
                               for field in ("created_at", "updated_at", "next_retry"))):
                raise ValueError("待补全记录字段无效，保留原始数据")
            self._items[self.key(item["path"])] = copy.deepcopy(item)

    @staticmethod
    def key(path: Any) -> str:
        # Keep unavailable mounts addressable; resolving symlinks would change keys when offline.
        return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))

    def _commit(self, items: Dict[str, Dict[str, Any]]) -> None:
        # Persist before publishing the new state, serializing concurrent scheduler/worker changes.
        self._save(self.KEY, {"version": 1, "items": copy.deepcopy(list(items.values()))})
        self._items = items

    def get(self, path: Any) -> Optional[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._items.get(self.key(path)))

    def record(self, path: Any, missing: Optional[List[str]], interval: float,
               reason: str = "仍有缺失字段", attempted: bool = False) -> None:
        with self._lock:
            now = self._clock()
            key = self.key(path)
            item = copy.deepcopy(self._items.get(key) or {
                "path": key, "missing": [], "attempts": 0, "created_at": now,
                "last_attempt": None,
            })
            if missing is not None:
                item["missing"] = list(dict.fromkeys(missing))
            if attempted:
                item["attempts"] += 1
                item["last_attempt"] = now
            item.update(updated_at=now, next_retry=now + interval, reason=reason)
            items = dict(self._items)
            items[key] = item
            self._commit(items)

    def remove(self, path: Any) -> None:
        with self._lock:
            key = self.key(path)
            if key in self._items:
                items = dict(self._items)
                del items[key]
                self._commit(items)

    def reconcile(self, inspect: Callable[[str], Optional[List[str]]]) -> int:
        """Recheck persisted records locally, keeping unavailable files and retry times."""
        with self._lock:
            items = copy.deepcopy(self._items)
            removed = 0
            for key, item in list(items.items()):
                missing = inspect(item["path"])
                if missing is None:
                    continue
                if not missing:
                    del items[key]
                    removed += 1
                elif item["missing"] != missing:
                    item["missing"] = list(missing)
                    item["reason"] = "仍缺少有效简介"
            if items != self._items:
                self._commit(items)
            return removed

    def snapshot(self, due_only: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            now = self._clock()
            return copy.deepcopy(sorted(
                (item for item in self._items.values()
                 if not due_only or item["next_retry"] <= now),
                key=lambda item: (item["next_retry"], item["path"]),
            ))

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

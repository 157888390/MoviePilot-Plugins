"""Complete one NFO in StrmScraper's existing worker; own no watcher or thread."""
from pathlib import Path
from typing import Callable

from .host_enrich import HostEnricher
from .nfo import NfoDocument
from .pending import PendingList

DEFAULT_RETRY_HOURS = 12


class NfoCompletion:
    def __init__(self, load, save, retry_hours=DEFAULT_RETRY_HOURS, backup=True, dry_run=False,
                 enricher=None):
        self.pending = PendingList(load, save)
        self.interval = retry_hours * 3600
        self.backup = backup
        self.dry_run = dry_run
        self.enricher = enricher if enricher is not None else HostEnricher()

    def process(self, path: Path, cancelled: Callable[[], bool] = lambda: False):
        path = Path(path)
        missing = None
        result = {"status": "pending", "written": 0, "missing": [], "sources": {}, "message": ""}
        try:
            if cancelled():
                result.update(status="canceled", message="补全已取消")
                return result
            if not path.is_file():
                if self.pending.get(path):
                    self.pending.record(path, None, self.interval, "文件暂不可访问；保留记录")
                result["message"] = "文件暂不可访问；保留记录"
                return result
            try:
                doc = NfoDocument(path)
            except ValueError as error:
                # season.nfo and music NFOs are outside the three supported root schemas.
                if str(error).startswith("不支持的 NFO 根节点"):
                    if self.pending.get(path):
                        self.pending.record(path, None, self.interval, str(error))
                    result.update(status="unsupported", message=str(error))
                    return result
                raise
            missing = doc.missing_fields()
            result["missing"] = missing
            if not missing:
                self.pending.remove(path)
                result.update(status="complete", message="NFO 字段已完整")
                return result
            self.pending.record(path, missing, self.interval, "等待宿主多源补全")
            if self.dry_run:
                self.pending.record(path, missing, self.interval, "仅检测不写回")
                result.update(status="detected", message="已记录缺失字段，仅检测不写回")
                return result
            self.pending.record(path, missing, self.interval, "正在补全", attempted=True)
            enriched = self.enricher.enrich_fields(doc.kind, doc.identity(), missing)
            if cancelled():
                self.pending.record(path, missing, self.interval, "补全已取消；保留待补全记录")
                result.update(status="canceled", message="补全已取消，未写回 NFO")
                return result
            written, backup_path = doc.apply(enriched.updates, tmdb_id=enriched.tmdb_id, backup=self.backup)
            remaining = NfoDocument(path).missing_fields()
            if remaining:
                self.pending.record(path, remaining, self.interval, "多源补全后仍有缺失字段")
            else:
                self.pending.remove(path)
            result.update(status="partial" if remaining else "complete", written=written,
                          missing=remaining, sources=enriched.field_sources, backup=backup_path,
                          message=f"写入 {written} 个字段；" +
                                  ("仍缺：" + ", ".join(remaining) if remaining else "字段已完整"))
        except Exception as error:
            try:
                self.pending.record(path, missing, self.interval,
                                    f"处理失败：{type(error).__name__}: {error}")
            except Exception as storage_error:
                result.update(status="failed", message=f"{error}；待补全记录保存失败：{storage_error}")
            else:
                result.update(status="failed", message=str(error))
        return result

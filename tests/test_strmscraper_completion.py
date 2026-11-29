"""StrmScraper's unified NFO queue, persistence and slow retry integration.

STRMSCRAPER_TEST_HOST=1 uses installed MoviePilot dependencies; otherwise only host
boundaries are doubled. Source queries are controlled; live probes are separate.
"""
import contextlib
import copy
from enum import Enum
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
HOST = bool(os.environ.get("STRMSCRAPER_TEST_HOST"))

def load_plugin():
    doubles = {}
    if not HOST:
        class MediaType(Enum):
            MOVIE = "movie"
            TV = "tv"
        class MediaSource(str, Enum):
            TMDB = "themoviedb"
            Douban = "douban"
            IMDb = "imdb"
            TVDB = "tvdb"
            Bangumi = "bangumi"
            AniList = "anilist"
        class MediaInfo:
            def __init__(self, **values):
                self.__dict__.update(dict.fromkeys([
                    "title", "year", "type", "season", "media_source", "media_id",
                    "tmdb_id", "imdb_id", "tvdb_id", "douban_id", "bangumi_id", "anilist_id"]))
                self.names = []
                self.__dict__.update(values)
        exports = {
            "app": {}, "app.plugins": {}, "app.chain": {}, "app.sdk": {}, "app.schemas": {},
            "app.chain.scraping": {"ScrapingChain": Mock()},
            "app.chain.storage": {"StorageChain": Mock()},
            "app.runtime": {}, "app.runtime.thread": {"ThreadHelper": Mock()},
            "app.schemas.file": {"FileItem": type("FileItem", (), {})},
            "app.schemas.response": {"Response": type("Response", (), {})},
            "app.schemas.types": {"MediaType": MediaType, "MediaSource": MediaSource,
                                  "MediaRecognizeType": types.SimpleNamespace(TMDB="tmdb")},
            "app.sdk.plugin": {"_PluginBase": type("PluginBase", (), {}), "ModuleManager": Mock()},
            "app.sdk.logging": {"logger": Mock()},
            "app.sdk.config": {"settings": types.SimpleNamespace(SEARCH_SOURCE="")},
            "app.sdk.media": {"MediaInfo": MediaInfo, "MetaInfo": lambda title: types.SimpleNamespace(name=title)},
            "apscheduler": {}, "apscheduler.triggers": {},
            "apscheduler.triggers.cron": {"CronTrigger": Mock()},
            "fastapi": {"Body": lambda **kw: kw.get("default"), "HTTPException": Exception},
            "fastapi.responses": {"FileResponse": Mock(), "RedirectResponse": Mock()},
            "watchdog": {}, "watchdog.events": {"FileSystemEventHandler": type("Handler", (), {})},
            "watchdog.observers": {"Observer": Mock()},
            "watchdog.observers.polling": {"PollingObserver": Mock()},
        }
        for name, values in exports.items():
            mod = types.ModuleType(name)
            mod.__dict__.update(values)
            mod.__path__ = []
            doubles[name] = mod
    with patch.dict(sys.modules, doubles) if doubles else contextlib.nullcontext():
        path = ROOT / "plugins.v3/strmscraper"
        spec = importlib.util.spec_from_file_location("app.plugins.strmscraper", path / "__init__.py",
                                                     submodule_search_locations=[str(path)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod

MOD = load_plugin()
Engine = MOD.NfoCompletion
Doc = Engine.process.__globals__["NfoDocument"]

class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="strmscraper-merge-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = {}
        self.enricher = Mock()
        self.answer({})

    def load(self, key):
        return copy.deepcopy(self.store.get(key))

    def save(self, key, value):
        self.store[key] = copy.deepcopy(value)

    def answer(self, updates):
        self.enricher.enrich_fields.return_value = types.SimpleNamespace(
            updates=updates, tmdb_id=None, field_sources={field: "douban" for field in updates})

    def engine(self, **kwargs):
        return Engine(self.load, self.save, enricher=self.enricher, **kwargs)

    def plugin(self):
        p = object.__new__(MOD.StrmScraper)
        p._StrmScraper__init_runtime()
        p._enabled = p._nfo_enabled = True
        p._monitor_dirs = str(self.root)
        p._exclude_keywords = "excluded"
        p.get_data, p.save_data, p.del_data = self.load, self.save, lambda key: self.store.pop(key, None)
        p._nfo_completion = self.engine()
        p._StrmScraper__ensure_worker = Mock()
        p._StrmScraper__write_record = Mock()
        return p

    def doc(self, missing=("plot",), name="movie.nfo"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        values = {"title": "Preserved", "year": "2024", "runtime": "120", "rating": "8",
                  "votes": "100", "premiered": "2024-01-01"}
        parts = []
        for field, kind in Doc.from_xml("<movie/>").schema.items():
            if field not in missing:
                value = values.get(field, "Present")
                parts.append(f"<{field}><name>Actor</name></{field}>" if kind == "person"
                             else f"<{field}>{value}</{field}>")
        path.write_text("<movie>" + "".join(parts) + "</movie>", encoding="utf-8")
        return path

    def test_partial_survives_reload_until_actual_completion(self):
        path = self.doc(("plot", "director"))
        original = path.read_bytes()
        self.answer({"director": ["Director"]})
        first = self.engine().process(path)
        self.assertEqual(first["status"], "partial")
        restored = self.engine()
        record = restored.pending.get(path)
        self.assertEqual(record["missing"], ["plot"])
        self.assertAlmostEqual(record["next_retry"] - record["updated_at"], 12 * 3600)
        self.assertEqual(Path(first["backup"]).read_bytes(), original)
        self.answer({"plot": "Added plot"})
        self.assertEqual(restored.process(path)["status"], "complete")
        self.assertEqual(len(self.engine().pending), 0)
        self.assertEqual(Doc(path).identity()["title"], "Preserved")

    def test_valid_synopsis_completes_each_kind_without_optional_fields_or_queries(self):
        for root in ("movie", "tvshow", "episodedetails"):
            with self.subTest(root=root):
                path = self.root / (root + ".nfo")
                original = ("<" + root + "><plot>Valid synopsis</plot></" + root + ">").encode()
                path.write_bytes(original)
                engine = self.engine()
                self.assertEqual(engine.process(path)["status"], "complete")
                self.assertEqual(len(engine.pending), 0)
                self.assertEqual(path.read_bytes(), original)
                self.assertFalse(path.with_suffix(".nfo.bak").exists())
        self.enricher.enrich_fields.assert_not_called()

    def test_missing_synopsis_alone_controls_pending_and_source_requests(self):
        path = self.root / "episode.nfo"
        path.write_text("<episodedetails><season>1</season><episode>2</episode></episodedetails>")
        engine = self.engine()
        self.assertEqual(engine.process(path)["status"], "partial")
        self.assertEqual(engine.pending.get(path)["missing"], ["plot"])
        self.assertEqual(self.enricher.enrich_fields.call_args.args[2], ["plot"])
        self.answer({"plot": "Episode synopsis"})
        self.assertEqual(engine.process(path)["status"], "complete")
        self.assertTrue(Doc(path).missing_fields())
        self.assertEqual(len(engine.pending), 0)

    def test_placeholder_synopsis_still_needs_completion(self):
        for plot in ("", "Unknown", "N/A", "0", " "):
            with self.subTest(plot=plot):
                path = self.root / "episode.nfo"
                path.write_text("<episodedetails><plot>" + plot + "</plot></episodedetails>")
                self.assertEqual(Doc(path).missing_required(), ["plot"])
                self.assertEqual(self.engine().process(path)["status"], "partial")

    def test_upgrade_reconciles_old_fields_once_and_keeps_deadlines(self):
        engine = self.engine()
        complete = self.doc(missing=("rating", "votes", "mpaa"), name="complete.nfo")
        incomplete = self.doc(missing=("plot", "director"), name="incomplete.nfo")
        offline = self.doc(name="offline.nfo")
        malformed = self.root / "malformed.nfo"
        malformed.write_text("<movie>")
        engine.pending.record(complete, ["rating", "votes", "mpaa"], 43200, attempted=True)
        engine.pending.record(incomplete, ["plot", "director"], 43200, attempted=True)
        engine.pending.record(offline, ["plot"], 43200, attempted=True)
        engine.pending.record(malformed, ["plot"], 43200, attempted=True)
        offline.unlink()
        before = engine.pending.get(incomplete)
        original = complete.read_bytes()
        with patch.object(self, "save", wraps=self.save) as save:
            restored = self.engine()
        self.assertIsNone(restored.pending.get(complete))
        self.assertEqual(complete.read_bytes(), original)
        record = restored.pending.get(incomplete)
        self.assertEqual(record["missing"], ["plot"])
        for field in ("attempts", "last_attempt", "next_retry", "created_at"):
            self.assertEqual(record[field], before[field])
        self.assertIsNotNone(restored.pending.get(offline))
        self.assertIsNotNone(restored.pending.get(malformed))
        self.assertEqual(save.call_count, 1)
        self.enricher.enrich_fields.assert_not_called()
        with patch.object(self, "save", wraps=self.save) as save:
            self.engine()
        save.assert_not_called()

    def test_upgrade_storage_failure_preserves_persisted_records(self):
        engine = self.engine()
        path = self.doc(missing=("rating",))
        engine.pending.record(path, ["rating"], 43200)
        original = copy.deepcopy(self.store)
        with patch.object(self, "save", side_effect=OSError("database offline")):
            with self.assertRaises(OSError):
                self.engine()
        self.assertEqual(self.store, original)

    def test_dry_run_has_no_source_requests_or_writes(self):
        path = self.doc()
        original = path.read_bytes()
        engine = self.engine(dry_run=True)
        self.assertEqual(engine.process(path)["status"], "detected")
        self.enricher.enrich_fields.assert_not_called()
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(engine.pending.get(path)["attempts"], 0)

    def test_storage_failure_prevents_source_request_and_write(self):
        path = self.doc()
        original = path.read_bytes()
        engine = self.engine()
        engine.pending._save = Mock(side_effect=OSError("database offline"))
        self.assertEqual(engine.process(path)["status"], "failed")
        self.enricher.enrich_fields.assert_not_called()
        self.assertEqual(path.read_bytes(), original)

    def test_source_failure_retains_record_for_slow_retry(self):
        path = self.doc()
        self.enricher.enrich_fields.side_effect = TimeoutError("source offline")
        engine = self.engine()
        self.assertEqual(engine.process(path)["status"], "failed")
        self.assertEqual(engine.pending.get(path)["attempts"], 1)
        self.assertEqual(engine.pending.snapshot(due_only=True), [])

    def test_cancel_after_network_query_prevents_write(self):
        path = self.doc()
        original = path.read_bytes()
        cancel = threading.Event()
        def query(*args):
            cancel.set()
            return types.SimpleNamespace(updates={"plot": "Added"}, tmdb_id=None, field_sources={})
        self.enricher.enrich_fields.side_effect = query
        engine = self.engine()
        self.assertEqual(engine.process(path, cancel.is_set)["status"], "canceled")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(engine.pending), 1)

    def test_external_edit_is_preserved_and_remains_pending(self):
        path = self.doc()
        def query(*args):
            path.write_text("<movie><title>External edit</title></movie>", encoding="utf-8")
            return types.SimpleNamespace(updates={"plot": "Added"}, tmdb_id=None, field_sources={})
        self.enricher.enrich_fields.side_effect = query
        result = self.engine().process(path)
        self.assertEqual(result["status"], "failed")
        self.assertIn("External edit", path.read_text())
        self.assertNotIn("Added", path.read_text())

    def test_offline_file_retains_pending_record(self):
        path = self.doc()
        engine = self.engine()
        engine.process(path)
        path.unlink()
        engine.process(path)
        self.assertEqual(engine.pending.get(path)["missing"], ["plot"])
        self.assertEqual(engine.pending.get(path)["attempts"], 1)

    def test_due_retry_waits_twelve_hours_and_manual_retry_bypasses_delay(self):
        p = self.plugin()
        path = self.doc()
        clock = [1000]
        p._nfo_completion.pending._clock = lambda: clock[0]
        p._nfo_completion.pending.record(path, ["plot"], 43200)
        with patch.object(MOD.time, "time", side_effect=lambda: clock[0]):
            self.assertEqual(p._StrmScraper__retry_nfo_pending()["queued"], 0)
            clock[0] += 43199
            self.assertEqual(p._StrmScraper__retry_nfo_pending()["queued"], 0)
            clock[0] += 1
            self.assertEqual(p._StrmScraper__retry_nfo_pending()["queued"], 1)
        p._queue.clear()
        p._nfo_completion.pending.record(path, ["plot"], 43200)
        self.assertEqual(p.api_nfo_retry()["data"]["queued"], 1)

    def test_discovery_does_not_retry_pending_before_due(self):
        p = self.plugin()
        path = self.doc()
        p._nfo_completion.process(path)
        self.assertEqual(p._StrmScraper__enqueue_nfo_paths([path])["queued"], 0)
        p._StrmScraper__expand_nfo_scan({"key": "scan", "paths": [str(self.root)]})
        self.assertEqual(p._queue, [])
        self.assertEqual(self.enricher.enrich_fields.call_count, 1)

    def test_nfo_operation_survives_directory_scrape_dedup(self):
        p = self.plugin()
        path = self.doc()
        p._StrmScraper__enqueue([{"kind": "dir", "target": str(self.root)}], False, "user")
        p._StrmScraper__enqueue_nfo_paths([path])
        self.assertEqual([item["kind"] for item in p._queue], ["dir", "nfo"])
        self.assertEqual(p._StrmScraper__enqueue_nfo_paths([path])["deduped"], 1)

    def test_directory_task_does_not_drop_waiting_nfo(self):
        p = self.plugin()
        path = self.doc()
        p._StrmScraper__enqueue_nfo_paths([path])
        p._StrmScraper__enqueue([{"kind": "dir", "target": str(self.root)}], False, "user")
        self.assertEqual({item["kind"] for item in p._queue}, {"dir", "nfo"})

    def test_scan_handles_independent_uppercase_and_excluded_nfo(self):
        p = self.plugin()
        path = self.doc(name="sub/independent.NFO")
        self.doc(name="excluded/movie.nfo")
        self.doc(name=".hidden/movie.nfo")
        p._StrmScraper__expand_nfo_scan({"key": "scan", "paths": []})
        self.assertEqual([item["target"] for item in p._queue], [MOD.PendingList.key(path)])
        self.assertEqual(p.api_nfo_scan({"paths": [str(self.root.parent)]})["success"], False)

    def test_nfo_file_event_and_source_provenance_use_shared_history(self):
        p = self.plugin()
        path = self.doc()
        self.answer({"plot": "Plot"})
        p.event_handler(str(path), str(self.root))
        p._StrmScraper__run_item(p._queue.pop())
        args = p._StrmScraper__write_record.call_args.args
        self.assertEqual(args[:3], (MOD.PendingList.key(path), "nfo", True))
        self.assertEqual(p._StrmScraper__write_record.call_args.kwargs["field_sources"], {"plot": "douban"})
        self.assertEqual(p._recent[-1]["field_sources"], {"plot": "douban"})
        self.assertEqual(p._stats["done"], 1)

    def test_disabled_keeps_list_and_rejects_manual_execution(self):
        p = self.plugin()
        p._nfo_completion.process(self.doc())
        p._enabled = False
        self.assertFalse(p.api_nfo_pending()["data"]["enabled"])
        self.assertEqual(p.api_nfo_pending()["data"]["total"], 1)
        self.assertFalse(p.api_nfo_retry()["success"])
        self.assertFalse(p.api_nfo_scan({})["success"])
        self.assertEqual(p._StrmScraper__retry_nfo_pending()["queued"], 0)

    def test_out_of_scope_is_paused_without_removing_record(self):
        p = self.plugin()
        p._nfo_completion.process(self.doc())
        p._monitor_dirs = str(self.root / "other")
        self.assertFalse(p.api_nfo_pending()["data"]["items"][0]["in_scope"])
        self.assertEqual(p._StrmScraper__retry_nfo_pending(force=True)["queued"], 0)
        self.assertEqual(len(p._nfo_completion.pending), 1)

    def test_cancelled_scan_cannot_enqueue_children_after_cancel(self):
        p = self.plugin()
        path = self.doc()
        item = {"key": "nfo_scan:all", "kind": "nfo_scan", "epoch": 0, "paths": []}
        p._current = item
        p.api_queue_cancel({"mode": "all"})
        p._StrmScraper__expand_nfo_scan(item)
        self.assertEqual(p._queue, [])
        p._current = None
        self.assertEqual(p._StrmScraper__enqueue_nfo_paths([path])["queued"], 1)

    def test_scrape_then_supplement_execute_in_one_consumer(self):
        p = self.plugin()
        del p._StrmScraper__ensure_worker
        path = self.doc()
        self.answer({"plot": "Added"})
        order = []
        p._StrmScraper__scrape_target = Mock(side_effect=lambda *args: (order.append("scrape") or True, "ok"))
        self.enricher.enrich_fields.side_effect = lambda *args: (
            order.append("nfo") or types.SimpleNamespace(updates={"plot": "Added"}, tmdb_id=None, field_sources={}))
        threads = []
        def submit(callback, *args):
            thread = threading.Thread(target=callback, args=args)
            threads.append(thread)
            thread.start()
        with patch.object(MOD, "ThreadHelper", return_value=types.SimpleNamespace(submit=submit)):
            p._StrmScraper__enqueue([{"kind": "dir", "target": str(self.root)}], False, "user")
            for thread in threads:
                thread.join(5)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(threads), 1)
        self.assertEqual(order, ["scrape", "nfo"])
        self.assertEqual(Doc(path).missing_fields(), [])
        self.assertEqual(p._stats["done"], 2)

    def test_stop_timeout_retains_consumer_and_blocks_second_generation(self):
        p = self.plugin()
        path = self.doc()
        before = path.read_bytes()
        entered, release = threading.Event(), threading.Event()
        def source(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test release")
            return types.SimpleNamespace(updates={"plot": "Added"}, tmdb_id=None, field_sources={})
        self.enricher.enrich_fields.side_effect = source
        p._StrmScraper__enqueue_nfo_paths([path])
        token, done = object(), threading.Event()
        p._worker_running, p._worker_token, p._worker_done = True, token, done
        thread = threading.Thread(target=p._StrmScraper__worker_loop, args=(token, done))
        thread.start()
        try:
            self.assertTrue(entered.wait(3))
            with patch.object(MOD, "WORKER_STOP_TIMEOUT", 0.01):
                p.stop_service()
                self.assertTrue(p._stopping)
                self.assertIs(p._worker_token, token)
                p.init_plugin({"enabled": True, "nfo_enabled": True})
                self.assertFalse(p._enabled)
                self.assertEqual(p._StrmScraper__enqueue_nfo_paths([path])["queued"], 0)
        finally:
            release.set()
            thread.join(5)
        self.assertTrue(done.is_set())
        self.assertEqual(path.read_bytes(), before)
        p.init_plugin(None)
        self.assertFalse(p._enabled)
        self.assertFalse(p._stopping)
        self.assertEqual(len(self.engine().pending), 1)

    def test_lazy_engine_is_shared_by_concurrent_api_readers(self):
        p = self.plugin()
        engine = p._nfo_completion
        p._nfo_completion = None
        results = []
        barrier = threading.Barrier(8)
        def read():
            barrier.wait()
            results.append(p._StrmScraper__completion())
        with patch.object(MOD, "NfoCompletion", return_value=engine) as factory:
            threads = [threading.Thread(target=read) for _ in range(8)]
            for thread in threads: thread.start()
            for thread in threads: thread.join(3)
            factory.assert_called_once()
        self.assertEqual(len(results), 8)
        self.assertTrue(all(result is engine for result in results))

    @unittest.skipUnless(HOST, "requires real MoviePilot plugin storage")
    def test_real_sdk_pending_storage_survives_plugin_instances(self):
        import subprocess
        env = {**os.environ, "CONFIG_DIR": str(self.root / "isolated-config"),
               "DB_TYPE": "sqlite", "PYTHONDONTWRITEBYTECODE": "1"}
        script = """
from pathlib import Path
import sys
from app.testing.bootstrap import prepare_v3_backend
prepare_v3_backend(Path(sys.argv[1]))
from app.plugins.strmscraper import StrmScraper
from app.plugins.strmscraper.nfo_completion.pending import PendingList
from app.db.oper.plugindata import PluginDataOper
first = object.__new__(StrmScraper)
first.plugindata = PluginDataOper()
pending = PendingList(first.get_data, first.save_data)
pending.record(sys.argv[2], ["plot"], 43200, attempted=True)
second = object.__new__(StrmScraper)
second.plugindata = PluginDataOper()
record, = PendingList(second.get_data, second.save_data).snapshot()
assert record["missing"] == ["plot"] and record["attempts"] == 1
assert abs(record["next_retry"] - record["last_attempt"] - 43200) < .01
assert second.get_data("pending_nfo_v1")["version"] == 1
print("SDK_PERSISTENCE_OK")
"""
        run = subprocess.run([sys.executable, "-c", script, str(ROOT), str(self.root / "movie.nfo")],
                             env=env, cwd="/app", capture_output=True, text=True, timeout=40)
        self.assertEqual(run.returncode, 0, (run.stdout + run.stderr)[-4000:])
        self.assertIn("SDK_PERSISTENCE_OK", run.stdout)

    @unittest.skipUnless(HOST and os.name != "nt", "requires POSIX symlink support")
    def test_scan_rejects_symlink_escape(self):
        p = self.plugin()
        with tempfile.TemporaryDirectory(prefix="strmscraper-outside-") as outside:
            link = self.root / "escape.nfo"
            target = Path(outside) / "movie.nfo"
            target.write_text("<movie/>")
            link.symlink_to(target)
            self.assertEqual(p._StrmScraper__enqueue_nfo_paths([link])["queued"], 0)

    def test_retry_service_exists_without_scrape_cron_and_new_api_is_authenticated(self):
        p = self.plugin()
        p._cron_expression = ""
        service, = p.get_service()
        self.assertEqual(service["id"], "strmscraper_nfo_retry")
        self.assertEqual(service["trigger"], "interval")
        self.assertEqual(service["kwargs"]["hours"], 1)
        routes = [r for r in p.get_api() if r["path"].startswith("/nfo/")]
        self.assertEqual(len(routes), 3)
        self.assertTrue(all(r["auth"] == "bear" for r in routes))
        if HOST:
            from apscheduler.schedulers.background import BackgroundScheduler
            scheduler = BackgroundScheduler()
            scheduler.start(paused=True)
            try:
                job = scheduler.add_job(service["func"], service["trigger"], **service["kwargs"])
                self.assertEqual(job.trigger.interval.total_seconds(), 3600)
                service["func"]()
                self.assertEqual(p._queue, [])
            finally:
                scheduler.shutdown()
            from fastapi import APIRouter
            router = APIRouter()
            for route in routes:
                router.add_api_route(route["path"], route["endpoint"], methods=route["methods"],
                                     response_model=route["response_model"])
            self.assertEqual(len(router.routes), 3)

if __name__ == "__main__":
    unittest.main()

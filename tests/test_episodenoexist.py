"""EpisodeNoExist regressions; opt into real MoviePilot SDK with EPISODENOEXIST_TEST_HOST=1."""
from __future__ import annotations

import contextlib
import copy
import datetime
from enum import Enum
import importlib.util
import inspect
import json
import os
from pathlib import Path
import sys
from threading import Event, Lock
import types
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from typing import Generic, Optional, TypeVar
from apscheduler.schedulers.background import BackgroundScheduler

ROOT = Path(__file__).resolve().parents[1]
HOST = bool(os.environ.get("EPISODENOEXIST_TEST_HOST"))


def load_plugin():
    doubles = {}
    if not HOST:
        class MediaSource(str, Enum):
            TMDB = "themoviedb"
            Douban = "douban"
        class MediaType(str, Enum):
            TV = "电视剧"
            MOVIE = "电影"
        T = TypeVar("T")
        class Response(BaseModel, Generic[T]):
            success: bool
            message: str = ""
            data: Optional[T] = None
        exports = {
            "app": {}, "app.sdk": {}, "app.chain": {}, "app.db": {}, "app.db.oper": {},
            "app.plugins": {}, "app.schemas": {},
            "app.sdk.plugin": {"_PluginBase": type("PluginBase", (), {})},
            "app.sdk.config": {"settings": types.SimpleNamespace(TZ="Asia/Shanghai", MP_DOMAIN=lambda: "")},
            "app.sdk.logging": {"logger": Mock()},
            "app.sdk.services": {"MediaServerHelper": Mock()},
            "app.schemas.types": {"MediaSource": MediaSource, "MediaType": MediaType},
            "app.schemas.response": {"Response": Response},
            "app.chain.media": {"MediaChain": Mock()},
            "app.chain.mediaserver": {"MediaServerChain": Mock()},
            "app.chain.subscribe": {"SubscribeChain": Mock()},
            "app.chain.tmdb": {"TmdbChain": Mock()},
            "app.db.oper.subscribe": {"SubscribeOper": Mock()},
        }
        for name, values in exports.items():
            module = types.ModuleType(name)
            module.__dict__.update(values)
            module.__path__ = []
            doubles[name] = module
    target = ROOT / "plugins.v3/episodenoexist/__init__.py"
    with patch.dict(sys.modules, doubles) if doubles else contextlib.nullcontext():
        spec = importlib.util.spec_from_file_location("app.plugins.episodenoexist", target,
                                                    submodule_search_locations=[str(target.parent)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return module


P = load_plugin()
NS = types.SimpleNamespace


class EpisodeNoExistTests(unittest.TestCase):
    def setUp(self):
        self.plugin = object.__new__(P.EpisodeNoExist)
        p = self.plugin
        p._stop, p._run_lock, p._scheduler = Event(), Lock(), None
        p._enabled, p._cron, p._only_season_exist = True, "0 */12 * * *", True
        p._history_type = P.HistoryDataType.ALL.value
        p._no_exist_action = P.NoExistAction.ONLY_HISTORY.value
        p._save_path_replaces, p._whitelist_librarys, p._whitelist_media_servers = [], [], []
        p._config = {}
        self.store = {}
        p.get_data = lambda key: copy.deepcopy(self.store.get(key))
        p.save_data = lambda key, value: self.store.__setitem__(key, copy.deepcopy(value))
        p.update_config = Mock()
        p._now = lambda: datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.timezone(datetime.timedelta(hours=8)))
        for name in ("_subChain", "_subOper", "_mediaChain", "_tmdbChain", "_msChain", "_msHelper"):
            setattr(p, name, Mock())
        p._subOper.exists.return_value = False
        p._subChain.add.return_value = (123, "ok")
        self.media = NS(title="示例剧", year="2026", poster_path="", vote_average=8,
                        last_air_date="2026-11-30", seasons={0: [1], 1: [1, 2, 3, 4]}, tmdb_id=42)
        p._mediaChain.recognize_media.return_value = self.media
        self.episodes = [self.episode(1, "2026-11-01"), self.episode(2, "2026-11-30"),
                         self.episode(3, "2026-12-01"), self.episode(4, "2026-12-08")]
        p._tmdbChain.tmdb_episodes.return_value = self.episodes
        self.item = NS(item_id="show-1", library="tv", item_type="Series", title="示例剧", original_title="",
                       year=2026, path="/media/library/tv/示例剧 (2026)",
                       media_source=P.MediaSource.TMDB, media_id="42")
        self.library = NS(id="tv", name="电视剧")
        p._msHelper.get_services.return_value = {"emby": object()}
        p._msChain.librarys.return_value = [self.library]
        p._msChain.items.return_value = [self.item]
        p._msChain.episodes.return_value = [NS(season=1, episodes=[1])]

    @staticmethod
    def episode(number, date):
        return NS(episode_number=number, air_date=date)

    def record(self):
        return next(iter(self.store["history"]["details"].values()))

    def test_v3_identity_and_aired_missing(self):
        result = self.plugin._inspect_item(self.item, {1: [1]})
        self.plugin._mediaChain.recognize_media.assert_called_once_with(
            mtype=P.MediaType.TV, media_source=P.MediaSource.TMDB, media_id="42")
        season = result["season_episode_no_exist_info"]["1"]
        self.assertEqual(season["episode_no_exist"], [2])
        self.assertEqual(season["episode_total"], 4)
        self.assertEqual(result["media_id"], "42")
        self.assertNotIn("0", result["season_episode_no_exist_info"])

    def test_ignores_undated_invalid_duplicate_and_future_episodes(self):
        self.plugin._tmdbChain.tmdb_episodes.return_value = self.episodes + [
            self.episode(2, "2026-11-30"), self.episode(5, None), self.episode(6, "bad"), None]
        result = self.plugin._inspect_item(self.item, {1: [1]})
        self.assertEqual(result["season_episode_no_exist_info"]["1"]["episode_no_exist"], [2])

    def test_existing_seasons_only(self):
        result = self.plugin._inspect_item(self.item, {})
        self.assertFalse(result["season_episode_no_exist_info"])
        self.plugin._tmdbChain.tmdb_episodes.assert_not_called()

    def test_missing_entire_season(self):
        self.plugin._only_season_exist = False
        info = self.plugin._inspect_item(self.item, {})
        self.assertTrue(info["season_episode_no_exist_info"]["1"]["whole_season"])
        self.assertEqual(info["season_episode_no_exist_info"]["1"]["episode_no_exist"], [1, 2])

    def test_other_source_resolves_only_through_tmdb_mapping(self):
        self.item.media_source, self.item.media_id = P.MediaSource.Douban, "999"
        result = self.plugin._inspect_item(self.item, {1: [1]})
        self.assertEqual(result["media_id"], "42")
        self.assertEqual(self.plugin._mediaChain.recognize_media.call_count, 2)

    def test_unmapped_source_fails(self):
        self.item.media_source, self.item.media_id = P.MediaSource.Douban, "999"
        self.media.tmdb_id = None
        with self.assertRaisesRegex(ValueError, "TMDB"):
            self.plugin._inspect_item(self.item, {1: [1]})
        self.plugin._tmdbChain.tmdb_episodes.assert_not_called()

    def test_missing_metadata_fails(self):
        self.plugin._tmdbChain.tmdb_episodes.return_value = []
        with self.assertRaises(ValueError):
            self.plugin._inspect_item(self.item, {1: [1]})

    def test_repeat_scan_updates_history_without_duplicates(self):
        self.plugin.refresh()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.NO_EXIST.value)
        self.plugin._msChain.episodes.return_value = [NS(season=1, episodes=[1, 2])]
        self.plugin.refresh()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.ALL_EXIST.value)
        self.assertEqual(len(self.store["history"]["item_unique_flags"]), 1)

    def test_title_changes_keep_same_history_key(self):
        self.plugin.refresh()
        self.item.title = "新标题"
        self.plugin.refresh()
        self.assertEqual(len(self.store["history"]["details"]), 1)

    def test_scan_error_isolated_and_retried(self):
        bad = copy.copy(self.item)
        bad.item_id, bad.media_id = "bad", None
        self.plugin._msChain.items.return_value = [bad, self.item]
        self.plugin.refresh()
        records = list(self.store["history"]["details"].values())
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["exist_status"], P.HistoryStatus.FAILED.value)
        self.assertEqual(records[1]["exist_status"], P.HistoryStatus.NO_EXIST.value)
        bad.media_id = "42"
        self.plugin.refresh()
        self.assertTrue(all(r["exist_status"] == P.HistoryStatus.NO_EXIST.value
                            for r in self.store["history"]["details"].values()))

    def test_failed_library_does_not_block_next_library(self):
        self.plugin._msChain.librarys.return_value = [NS(id="bad", name="bad"), self.library]
        self.plugin._msChain.items.side_effect = [RuntimeError("offline"), [self.item]]
        self.plugin.refresh()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.NO_EXIST.value)

    def test_whitelists(self):
        self.plugin._whitelist_media_servers = ["plex"]
        self.plugin.refresh()
        self.plugin._msChain.librarys.assert_not_called()
        self.plugin._whitelist_media_servers = []
        self.plugin._whitelist_librarys = ["电影"]
        self.plugin.refresh()
        self.plugin._msChain.items.assert_not_called()

    def test_subscribe_uses_canonical_identity_and_full_season_total(self):
        self.plugin._no_exist_action = P.NoExistAction.ADD_SUBSCRIBE.value
        self.plugin.refresh()
        args = self.plugin._subChain.add.call_args.kwargs
        self.assertNotIn("tmdbid", args)
        self.assertEqual((args["media_source"], args["media_id"], args["season"], args["total_episode"]),
                         (P.MediaSource.TMDB, "42", 1, 4))
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.ADDED_RSS.value)
        self.plugin._subOper.exists.assert_called_with(media_source=P.MediaSource.TMDB, media_id="42", season=1)

    def test_existing_subscription_is_not_duplicated(self):
        self.plugin._subOper.exists.return_value = True
        self.plugin._no_exist_action = P.NoExistAction.ADD_SUBSCRIBE.value
        self.plugin.refresh()
        self.plugin._subChain.add.assert_not_called()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.ADDED_RSS.value)

    def test_failed_subscription_remains_retryable(self):
        self.plugin._no_exist_action = P.NoExistAction.ADD_SUBSCRIBE.value
        self.plugin._subChain.add.return_value = (None, "failed")
        self.plugin.refresh()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.NO_EXIST.value)
        self.plugin._subChain.add.return_value = (1, "ok")
        self.plugin.refresh()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.ADDED_RSS.value)

    def test_path_prefix_mapping_and_windows_drives(self):
        p = self.plugin
        p._save_path_replaces = ["/media/lib => /wrong", "/media/library:/downloads"]
        self.assertEqual(p._download_path(self.item.path), "/downloads/tv")
        p._save_path_replaces = [r"D:\media => E:\downloads"]
        self.assertEqual(p._download_path(r"D:\media\tv\Show"), r"E:\downloads\tv")
        self.assertIsNone(p._download_path(None))

    def test_mark_then_delete_resumes_checks(self):
        p = self.plugin
        p.refresh()
        key = next(iter(self.store["history"]["details"]))
        self.assertTrue(p.set_all_exist_history(key).success)
        p._msChain.items.reset_mock()
        p._tmdbChain.tmdb_episodes.reset_mock()
        p.refresh()
        p._tmdbChain.tmdb_episodes.assert_not_called()
        self.assertTrue(p.delete_history(key).success)
        p.refresh()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.NO_EXIST.value)

    def test_scan_lock_blocks_mutation_and_duplicate_scan(self):
        p = self.plugin
        p._run_lock.acquire()
        try:
            p.refresh()
            self.assertFalse(p.delete_history("x").success)
            p._msChain.items.assert_not_called()
        finally:
            p._run_lock.release()
        p._stop.set()
        p.refresh()
        p._msChain.items.assert_not_called()

    def test_post_json_and_response_contract(self):
        p = self.plugin
        p.refresh()
        key = next(iter(self.store["history"]["details"]))
        app = FastAPI()
        for api in p.get_api():
            self.assertEqual(api["auth"], "bear")
            app.add_api_route(api["path"], api["endpoint"], methods=api["methods"], response_model=api["response_model"])
        with TestClient(app) as client:
            result = client.post("/add_subscribe_history", json={"key": key})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(result.json()["success"])
            self.assertEqual(set(result.json()), {"success", "message", "data"})
            self.assertEqual(client.get("/delete_history", params={"key": key}).status_code, 405)
            self.assertEqual(client.post("/delete_history", json={}).status_code, 422)
            self.assertTrue(client.post("/delete_history", json={"key": key}).json()["success"])

    def test_native_page_uses_post_without_api_token(self):
        self.plugin.refresh()
        with patch.object(P, "settings", NS(TZ="Asia/Shanghai", MP_DOMAIN=lambda: "https://mp.example/")):
            page = self.plugin.get_page()
        text = json.dumps(page, ensure_ascii=False)
        self.assertNotIn("apikey", text)
        self.assertIn('"method": "post"', text)
        self.assertIn("https://mp.example/#/media?", text)
        self.assertIn("media_id=42", text)

    def test_cron_reconciles_with_real_scheduler(self):
        scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
        try:
            service = self.plugin.get_service()[0]
            job = scheduler.add_job(service["func"], service["trigger"], **service["kwargs"])
            scheduler.start(paused=True)
            self.assertEqual(job.max_instances, 1)
            self.assertIsNotNone(job.next_run_time)
        finally:
            if scheduler.running:
                scheduler.shutdown()
        self.plugin._cron = "invalid"
        self.assertEqual(self.plugin.get_service(), [])

    def test_init_clear_works_disabled_and_resets_stale_config(self):
        p = self.plugin
        self.store["history"] = {"details": {"old": {}}, "item_unique_flags": ["old"]}
        with contextlib.ExitStack() as stack:
            for name in ("SubscribeChain", "SubscribeOper", "MediaChain", "TmdbChain", "MediaServerChain", "MediaServerHelper"):
                stack.enter_context(patch.object(P, name, Mock()))
            p.init_plugin({"clear": True, "enabled": False, "whitelist_librarys": "电视剧, 动漫", "custom": 1})
            self.assertEqual(self.store["history"]["details"], {})
            self.assertEqual(p._whitelist_librarys, ["电视剧", "动漫"])
            self.assertFalse(p.update_config.call_args.args[0]["clear"])
            self.assertEqual(p.update_config.call_args.args[0]["custom"], 1)
            p.init_plugin(None)
            self.assertFalse(p._enabled)
            self.assertEqual(p._whitelist_librarys, [])

    @unittest.skipUnless(HOST, "requires real host")
    def test_actual_host_media_server_model(self):
        from app.schemas.mediaserver import MediaServerItem, MediaServerSeasonInfo
        self.item = MediaServerItem(item_id="show-1", library="tv", item_type="Series", title="示例剧",
                                    media_source=P.MediaSource.TMDB, media_id="42", year=2026,
                                    path="/media/library/tv/示例剧 (2026)")
        self.assertFalse(hasattr(self.item, "tmdbid"))
        self.plugin._msChain.items.return_value = [self.item]
        self.plugin._msChain.episodes.return_value = [MediaServerSeasonInfo(season=1, episodes=[1])]
        self.plugin.refresh()
        self.assertEqual(self.record()["exist_status"], P.HistoryStatus.NO_EXIST.value)

    @unittest.skipUnless(HOST, "requires real host")
    def test_actual_host_route_registry_enforces_auth(self):
        from fastapi import Header, HTTPException
        from app.adapters.web.plugin.routes import FastAPIDynamicRouteRegistry
        self.plugin.refresh()
        key = next(iter(self.store["history"]["details"]))
        def verify_token(authorization: str = Header(default="")):
            if authorization != "Bearer isolated-test-token":
                raise HTTPException(status_code=401)
        apis = [dict(api, path="/EpisodeNoExist" + api["path"]) for api in self.plugin.get_api()]
        app = FastAPI()
        registry = FastAPIDynamicRouteRegistry(app, lambda: ["EpisodeNoExist"], lambda pid: apis,
                                              verify_token, Mock(), "/api/v1/plugin", Mock())
        registry.update("EpisodeNoExist", "add")
        with TestClient(app) as client:
            url = "/api/v1/plugin/EpisodeNoExist/delete_history"
            self.assertEqual(client.post(url, json={"key": key}).status_code, 401)
            result = client.post(url, json={"key": key}, headers={"Authorization": "Bearer isolated-test-token"})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(result.json()["success"])
            schema = client.get("/openapi.json").json()
            self.assertIn(url, schema["paths"])

    @unittest.skipUnless(HOST, "requires real host")
    def test_actual_host_method_signatures(self):
        args = dict(title="Show", year="2026", mtype=P.MediaType.TV, media_source=P.MediaSource.TMDB,
                    media_id="42", season=1, exist_ok=True, username="test", save_path=None, total_episode=4)
        inspect.signature(P.SubscribeChain.add).bind(None, **args)
        inspect.signature(P.SubscribeOper.exists).bind(None, media_source=P.MediaSource.TMDB, media_id="42", season=1)
        inspect.signature(P.MediaChain.recognize_media).bind(None, mtype=P.MediaType.TV, media_source=P.MediaSource.TMDB, media_id="42")


if __name__ == "__main__":
    unittest.main()

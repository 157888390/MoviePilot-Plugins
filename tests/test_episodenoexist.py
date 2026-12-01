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
from tempfile import TemporaryDirectory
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
            "app.api": {}, "app.api.dependencies": {},
            "app.api.dependencies.auth": {"get_current_active_manage_user": lambda: True},
            "app.chain.transfer": {"TransferChain": Mock()}, "app.chain.storage": {"StorageChain": Mock()},
            "app.schemas.transfer": {"EpisodeFormat": types.SimpleNamespace},
            "app.sdk.queries": {"list_transfer_history": Mock()},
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


class ReorganizationTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(contextlib.ExitStack())
        base = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.root = base / 'Show'
        self.current = self.root / 'Season 2' / 'Show.S02E01.strm'
        self.current.parent.mkdir(parents=True)
        self.current.write_bytes(b'https://media.invalid/test')
        self.target = self.root / 'Season 1' / 'Show.S01E26.strm'
        self.file = NS(path=str(self.current), storage='local', type='file', size=self.current.stat().st_size, fileid='fixture')
        self.row = NS(id=1, src=str(base / 'download.strm'), src_storage='local', dest=str(self.current), dest_storage='local',
                      dest_fileitem={'path': str(self.current), 'size': self.file.size, 'fileid': 'fixture', 'type': 'file'})
        def mock(name):
            return stack.enter_context(patch.object(P.reorganize, name))
        self.query = mock('list_transfer_history')
        self.query.return_value = NS(total=1, items=[self.row])
        self.storage = mock('StorageChain').return_value
        self.storage.get_file_item_strict.side_effect = lambda _, path: self.file if path.exists() else None
        self.transfer = mock('TransferChain').return_value.manual_transfer
        self.preview = dict(success=True, source=str(self.current), target=str(self.target), season=1, episode=26)
        self.transfer.return_value = (True, {'items': [self.preview]})

    def prepare(self):
        return P.reorganize.prepare({'media_id': '42', 'path': str(self.root)}, {'old':'S02E01', 'season':1, 'episode':26})

    def test_single_file_preview_and_verified_receipt(self):
        args, plan = self.prepare()
        self.assertEqual(self.query.call_args.kwargs['filters']['episodes'], 'E01')
        self.assertTrue(self.transfer.call_args.kwargs['preview'])
        self.assertIs(args['fileitem'], self.file)
        self.assertEqual(args['epformat'].detail, '26')
        self.assertFalse(args['sync_extra_files'] or args['force'] or args['background'])
        receipt = dict(source=str(self.current), target=str(self.target), state='completed')
        self.transfer.return_value = (True, {'items': [receipt]})
        self.assertEqual(P.reorganize.submit(args, plan), '已整理')
        self.assertTrue(self.transfer.call_args.kwargs['report_results'])
        self.assertFalse(self.transfer.call_args.kwargs['preview'])
        receipt.update(target='different')
        self.assertNotEqual(P.reorganize.submit(args, plan), '已整理')

    def test_requires_unique_history(self):
        for count in [0, 2]:
            self.query.return_value = NS(total=count, items=[self.row]*count)
            with self.assertRaises(ValueError): self.prepare()
        self.transfer.assert_not_called()

    def test_rejects_changed_snapshot_and_download_source(self):
        self.row.dest_fileitem['size'] += 1
        with self.assertRaises(ValueError): self.prepare()
        self.row.dest_fileitem['size'] -= 1
        self.row.src = self.row.dest
        with self.assertRaises(ValueError): self.prepare()
        self.transfer.assert_not_called()

    def test_rejects_wrong_season_collision_or_escape(self):
        self.preview.update(season=2)
        with self.assertRaises(ValueError): self.prepare()
        self.preview.update(season=1)
        self.target.parent.mkdir()
        self.target.touch()
        with self.assertRaises(ValueError): self.prepare()
        self.preview.update(target=str(self.root.parent / 'outside.strm'))
        with self.assertRaises(ValueError): self.prepare()
        self.assertTrue(all(call.kwargs['preview'] for call in self.transfer.call_args_list))

    def test_rejects_relative_strm_on_directory_change(self):
        self.current.write_bytes(b'../media/test.mkv')
        with self.assertRaisesRegex(ValueError, 'STRM'): self.prepare()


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

    def group_catalog(self):
        self.media.seasons = {1: list(range(1, 52))}
        self.media.episode_groups = [{'id': 'seasons'}]
        self.plugin._tmdbChain.tmdb_group_seasons.return_value = [NS(season_number=s, episode_count=25) for s in (1, 2)]
        def episodes(tmdbid, season, episode_group=None):
            start = (season - 1) * 25 if episode_group else 0
            return [NS(id=start+i, episode_number=i, name=str(start+i), air_date='2027-01-10' if i == 51 else '2025-11-01')
                    for i in range(1, 26 if episode_group else 52)]
        self.plugin._tmdbChain.tmdb_episodes.side_effect = episodes
        return {1: list(range(1, 26)), 2: list(range(1, 26))}

    def test_alternate_order_complete_partial_and_missing(self):
        inventory = self.group_catalog()
        inspect_item = lambda: self.plugin._inspect_item(self.item, inventory)
        info = inspect_item()
        self.assertEqual(info['season_episode_no_exist_info'], {})
        self.assertEqual([(r['old'], r['new']) for r in info['alignment']], [(f'S02E{i:02}', f'S01E{i+25}') for i in range(1, 26)])
        inventory[2].remove(1)
        inventory[1].append(26)
        self.assertEqual(len(inspect_item()['alignment']), 24)
        self.assertFalse(inspect_item()['season_episode_no_exist_info'])
        inventory[2].remove(7)
        info = inspect_item()
        self.assertEqual(info['season_episode_no_exist_info']['2']['episode_no_exist'], [7])
        self.assertTrue(self.plugin._subscribe(info))
        for call in (self.plugin._subChain.add, self.plugin._subOper.exists):
            self.assertEqual(call.call_args.kwargs['episode_group'], 'seasons')

    def test_ambiguous_group_blocks_auto_subscription(self):
        inventory = self.group_catalog()
        self.media.episode_groups.append({'id': 'also-matches'})
        self.plugin._msChain.episodes.return_value = [NS(season=s, episodes=v) for s, v in inventory.items()]
        self.plugin._no_exist_action = P.NoExistAction.ADD_SUBSCRIBE.value
        self.plugin.refresh()
        self.assertEqual(self.record()['exist_status'], P.HistoryStatus.FAILED.value)
        self.plugin._subChain.add.assert_not_called()

    def test_preview_confirmation_rechecks_and_prevents_replay(self):
        inv = self.group_catalog()
        self.plugin._msChain.episodes.return_value = [NS(season=s, episodes=v) for s, v in inv.items()]
        self.plugin.refresh()
        key = next(iter(self.store['history']['details']))
        old = 'S02E01'
        with patch.object(P.reorganize, 'prepare', return_value=({}, {'target': 'a'})) as prepare, patch.object(P.reorganize, 'submit', return_value='已整理') as submit:
            self.assertTrue(self.plugin.preview_alignment(key, old).success)
            token = self.record()['preview']['token']
            prepare.return_value = ({}, {'target': 'b'})
            self.assertFalse(self.plugin.confirm_alignment(key, old, token).success)
            submit.assert_not_called()
            self.assertTrue(self.plugin.preview_alignment(key, old).success)
            token = self.record()['preview']['token']
            self.assertTrue(self.plugin.confirm_alignment(key, old, token).success)
            self.assertFalse(self.plugin.confirm_alignment(key, old, token).success)
            submit.assert_called_once()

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
        with patch.object(self.plugin, 'get_render_mode', return_value=('vuetify', None)), patch.object(P, "settings", NS(TZ="Asia/Shanghai", MP_DOMAIN=lambda: "https://mp.example/")):
            page = self.plugin.get_page()
        text = json.dumps(page, ensure_ascii=False)
        self.assertNotIn("apikey", text)
        self.assertIn('"method": "post"', text)
        self.assertIn("https://mp.example/#/media?", text)
        self.assertIn("media_id=42", text)

    def test_vue_mode_loads_both_federated_components(self):
        self.assertEqual(self.plugin.get_render_mode(), ('vue', 'dist/assets'))
        self.assertEqual(self.plugin.get_page(), [])
        entry = (Path(P.__file__).parent / 'dist/assets/remoteEntry.js').read_text('utf-8')
        for component in ('./Page', './Config'):
            self.assertIn(component, entry)

    def test_records_endpoint_returns_full_history_without_preview_credentials(self):
        self.plugin._history_type = '最新6条记录'
        records = {str(i): {'last_update_full': f'{i:03}', 'exist_status': '存在缺失' if i < 12 else '全部存在',
                            'preview': {'token': 'private-token'}, 'tv_no_exist_info': {'title': f'Show {i}',
                            'alignment': [{'old': 'S02E01', 'new': 'S01E26', 'path': '/private/file'}] if i < 2 else []}}
                   for i in range(72)}
        self.store['history'] = {'details': records}
        app = FastAPI()
        app.dependency_overrides[P.get_current_active_manage_user] = lambda: True
        api = next(api for api in self.plugin.get_api() if api['path'] == '/records')
        app.add_api_route(api['path'], api['endpoint'], methods=api['methods'])
        with TestClient(app) as client:
            response = client.get('/records')
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()['data']
        self.assertEqual(data['default_filter'], self.plugin._history_type)
        rows = data['records']
        self.assertEqual([r['key'] for r in rows], [str(i) for i in reversed(range(72))])
        self.assertEqual(sum(r['status'] == '存在缺失' for r in rows), 12)
        self.assertEqual([r['key'] for r in rows if r['changes']], ['1', '0'])
        self.assertNotIn('private', response.text)

    def test_legacy_history_cannot_subscribe_until_rescan(self):
        self.plugin.refresh()
        key = next(iter(self.store['history']['details']))
        self.record()['tv_no_exist_info'].pop('numbering_checked')
        self.assertFalse(self.plugin.add_subscribe_history(key).success)
        self.plugin._subChain.add.assert_not_called()
        self.plugin.refresh()
        self.assertTrue(self.plugin.add_subscribe_history(key).success)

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

# SPDX-License-Identifier: GPL-3.0
# Derived from boeto/MoviePilot-Plugins, EpisodeNoExist 2.0.5.
# Upstream commit: 5d5aa4615266c9e6cea7e67545124ec8a7eb6eda
# Modified by 157888390: V3 identities, SDK imports, API and scan lifecycle.
from __future__ import annotations

import datetime
import hashlib
import secrets
import time
from copy import deepcopy
from enum import Enum
from pathlib import Path, PurePosixPath, PureWindowsPath
from threading import Event, Lock
from typing import Any, Dict, List, Optional, TypedDict

import pytz
from fastapi import Body, Depends
from app.api.dependencies.auth import get_current_active_manage_user
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.chain.media import MediaChain
from app.chain.mediaserver import MediaServerChain
from app.chain.subscribe import SubscribeChain
from app.chain.tmdb import TmdbChain
from app.db.oper.subscribe import SubscribeOper
from app.schemas.response import Response
from app.schemas.types import MediaSource, MediaType
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from app.sdk.services import MediaServerHelper
from .alignment import resolve_group
from .workbench import render_page
from . import reorganize

class HistoryStatus(Enum):
    UNKNOW = "未知状态"
    ALL_EXIST = "全部存在"
    ADDED_RSS = "已加订阅"
    NO_EXIST = "存在缺失"
    FAILED = "获取失败"


class HistoryDataType(Enum):
    ALL_EXIST = "全部存在"
    ADDED_RSS = "已加订阅"
    NO_EXIST = "存在缺失"
    FAILED = "失败记录"
    ALL = "所有记录"
    LATEST = "最新6条记录"
    NOT_ALL_NO_EXIST = "已有季缺失"
    ALIGN = "待对齐"


class NoExistAction(Enum):
    ONLY_HISTORY = "仅检查记录"
    ADD_SUBSCRIBE = "添加到订阅"
    SET_ALL_EXIST = "标记为存在"


class Icons(Enum):
    STATISTICS = "icon_statistics"
    WARNING = "icon_warning"
    BUG_REMOVE = "icon_bug_remove"
    GLASSES = "icon_3d_glasses"
    ADD_SCHEDULE = "icon_add_schedule"
    TARGET = "icon_target"


class EpisodeNoExistInfo(TypedDict, total=False):
    # 季
    season: Optional[int]

    # 失剧集列表
    episode_no_exist: Optional[List[int]]

    # 总集数
    episode_total: int
    whole_season: bool


class TvNoExistInfo(TypedDict):
    """
    电视剧媒体信息
    """

    title: str
    year: str
    path: str

    # TMDB ID
    tmdbid: int

    # 海报地址
    poster_path: str
    # 评分
    vote_average: float | str
    # 最后发行日期
    last_air_date: str

    season_episode_no_exist_info: Dict[str, EpisodeNoExistInfo]


default_poster_path = "https://raw.githubusercontent.com/157888390/MoviePilot-Plugins/main/icons/episodenoexist.png"


def create_tv_no_exist_info(
    title="未知",
    year="未知",
    path="未知",
    last_air_date="未知",
    tmdbid=0,
    vote_average=0.0,
    poster_path=default_poster_path,
    season_episode_no_exist_info: Optional[
        Dict[str, EpisodeNoExistInfo]
    ] = None,
) -> TvNoExistInfo:
    logger.debug(
        f"season_episode_no_exist_info: {season_episode_no_exist_info}"
    )
    return TvNoExistInfo(
        title=title,
        year=year,
        path=path,
        tmdbid=tmdbid,
        poster_path=poster_path,
        vote_average=vote_average,
        last_air_date=last_air_date,
        season_episode_no_exist_info=season_episode_no_exist_info or {},
    )


class HistoryDetail(TypedDict):
    exist_status: Optional[str]
    tv_no_exist_info: Optional[TvNoExistInfo]
    last_update: Optional[str]
    last_update_full: Optional[str]


class ExtendedHistoryDetail(HistoryDetail):
    unique: Optional[str]


class History(TypedDict):
    item_unique_flags: List[str]
    details: Dict[str, HistoryDetail]


class EpisodeNoExist(_PluginBase):
    """检查媒体库中已经播出的缺集，并交给宿主订阅链补齐。"""

    plugin_name = "缺失集数订阅"
    plugin_desc = "检查媒体库电视剧缺集并添加订阅，适配 MoviePilot V3"
    plugin_icon = "https://raw.githubusercontent.com/157888390/MoviePilot-Plugins/main/icons/episodenoexist.png"
    plugin_version = "3.2.0"
    plugin_author = "boeto,157888390"
    author_url = "https://github.com/157888390/MoviePilot-Plugins"
    plugin_config_prefix = "episodenoexist_"
    plugin_order = 6
    auth_level = 2

    def __init__(self):
        super().__init__()
        self._stop = Event()
        self._run_lock = Lock()
        self._scheduler = None
        self._enabled = False
        self._cron = "0 */12 * * *"
        self._only_season_exist = True
        self._history_type = HistoryDataType.LATEST.value
        self._no_exist_action = NoExistAction.ONLY_HISTORY.value
        self._save_path_replaces = []
        self._whitelist_librarys = []
        self._whitelist_media_servers = []
        self._config = {}

    @staticmethod
    def _split_names(value):
        """兼容旧版逗号字符串和多选列表。"""
        values = value if isinstance(value, list) else str(value or "").split(",")
        return [str(name).strip() for name in values if str(name).strip()]

    def init_plugin(self, config: dict[str, Any] | None = None):
        """重置实例配置，清理开关立即生效，一次性检查异步运行。"""
        self.stop_service()
        with self._run_lock:
            self._stop.clear()
            self._config = dict(config or {})
            self._enabled = bool(self._config.get("enabled", False))
            self._cron = str(self._config.get("cron") or "0 */12 * * *").strip()
            self._only_season_exist = bool(self._config.get("only_season_exist", True))
            self._history_type = self._config.get("history_type", HistoryDataType.LATEST.value)
            self._no_exist_action = self._config.get("no_exist_action", NoExistAction.ONLY_HISTORY.value)
            self._save_path_replaces = str(self._config.get("save_path_replaces") or "").splitlines()
            self._whitelist_librarys = self._split_names(self._config.get("whitelist_librarys"))
            self._whitelist_media_servers = self._split_names(self._config.get("whitelist_media_servers"))
            self._subChain = SubscribeChain()
            self._subOper = SubscribeOper()
            self._mediaChain = MediaChain()
            self._tmdbChain = TmdbChain()
            self._msChain = MediaServerChain()
            self._msHelper = MediaServerHelper()
            onlyonce = bool(self._config.get("onlyonce"))
            clear = bool(self._config.get("clear"))
            if clear:
                self.save_data("history", {"item_unique_flags": [], "details": {}})
            if onlyonce or clear:
                self._config.update(onlyonce=False, clear=False)
                self.update_config(self._config)
        # 周期服务由宿主调度器托管，仅立即运行使用一次性本地任务。
        self.get_service()
        if onlyonce:
            self._scheduler = BackgroundScheduler(timezone=settings.TZ)
            self._scheduler.add_job(self.refresh, "date", run_date=self._now() + datetime.timedelta(seconds=3))
            self._scheduler.start()

    @staticmethod
    def _now():
        return datetime.datetime.now(tz=pytz.timezone(settings.TZ))

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    def get_service(self) -> List[Dict[str, Any]]:
        """返回宿主可直接注册的触发器，非法周期不会导致插件加载失败。"""
        if not self._enabled:
            return []
        try:
            trigger = CronTrigger.from_crontab(self._cron, timezone=settings.TZ)
        except (ValueError, TypeError) as exc:
            logger.error(f"缺失集数订阅执行周期无效：{exc}")
            return []
        return [{"id": "EpisodeNoExist", "name": self.plugin_name,
                 "trigger": trigger, "func": self.refresh,
                 "kwargs": {"max_instances": 1, "coalesce": True}}]

    def get_api(self) -> List[Dict[str, Any]]:
        """修改记录的接口使用登录认证及 POST，不在页面传输 API 密钥。"""
        return [{"path": "/records", "endpoint": self.list_records, "methods": ["GET"], "auth": "bear",
                 "summary": "获取全部缺集核对记录", "response_model": Response[dict]}] + [{"path": "/" + name, "endpoint": getattr(self, name),
                 "methods": ["POST"], "auth": "bear", "summary": summary,
                 "response_model": Response[dict] if name == 'preview_alignment' else Response[None]}
                for name, summary in (("delete_history", "删除缺集检查记录"),
                                      ("set_all_exist_history", "标记缺集记录为存在"),
                                      ("preview_alignment", "预览单集重新整理"),
                                      ("confirm_alignment", "确认单集重新整理"),
                                      ("add_subscribe_history", "订阅缺失季集"))]

    def stop_service(self):
        """阻止后续扫描；不等待调度线程，避免线程停止时互相等待。"""
        self._stop.set()
        scheduler, self._scheduler = self._scheduler, None
        if scheduler and scheduler.running:
            scheduler.shutdown(wait=False)

    def _history(self):
        history = self.get_data("history")
        if not isinstance(history, dict) or not isinstance(history.get("details"), dict):
            return {"item_unique_flags": [], "details": {}}
        return deepcopy(history)

    def _save_record(self, history, key, status, info, *, error="", ignored=False):
        now = self._now()
        journal = history['details'].get(key, {}).get('journal', {})
        history["details"][key] = {"exist_status": status.value, "tv_no_exist_info": info,
                                   "last_update": now.strftime("%m-%d %H:%M"),
                                   "last_update_full": now.strftime("%Y-%m-%d %H:%M:%S"),
                                   "error": error, "ignored": ignored, 'journal': journal}
        history["item_unique_flags"] = list(history["details"])
        self.save_data("history", history)

    @staticmethod
    def _item_key(server, library, item):
        # 使用固定媒体库/条目标识，改标题不会重复生成记录。
        value = f"{server}\0{library}\0{item.item_id}"
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def refresh(self):
        """串行检查媒体库，失败记录和缺集记录会在下次周期重新检查。"""
        if self._stop.is_set() or not self._run_lock.acquire(blocking=False):
            return
        try:
            history = self._history()
            logger.info("开始检查媒体库电视剧缺失集数")
            for server in self._msHelper.get_services() or {}:
                if self._stop.is_set():
                    break
                if self._whitelist_media_servers and server not in self._whitelist_media_servers:
                    continue
                try:
                    for library in self._msChain.librarys(server) or []:
                        if self._stop.is_set():
                            break
                        if library.id is None or (self._whitelist_librarys and library.name not in self._whitelist_librarys):
                            continue
                        try:
                            self._scan_library(server, library, history)
                        except Exception as exc:
                            logger.error(f"检查媒体库 {server}/{library.name} 失败：{exc}")
                except Exception as exc:
                    logger.error(f"获取媒体服务器 {server} 失败：{exc}")
            logger.info(f"缺集检查完成，历史记录共 {len(history['details'])} 条")
        except Exception as exc:
            logger.error(f"缺集检查失败：{exc}")
        finally:
            self._run_lock.release()

    def _scan_library(self, server, library, history):
        for item in self._msChain.items(server, library.id) or []:
            if self._stop.is_set():
                return
            if not item or not item.item_id or str(item.item_type).lower() not in ("series", "show", "tv", "电视剧"):
                continue
            key = self._item_key(server, library.id, item)
            # 接续旧插件记录，保留用户手动标记。
            legacy_key = f"{server}_{getattr(item, 'library', library.id)}_{item.item_id}_{item.title or item.original_title or f'ItemID: {item.item_id}'}"
            if key not in history["details"] and legacy_key in history["details"]:
                history["details"][key] = history["details"].pop(legacy_key)
            if history["details"].get(key, {}).get("ignored"):
                continue
            info = create_tv_no_exist_info(title=item.title or item.original_title or "未知",
                                          year=str(item.year or ""), path=item.path or "")
            try:
                seasons = self._msChain.episodes(server, item.item_id)
                if seasons is None:
                    raise ValueError("媒体库季集信息获取失败")
                existing = {int(row.season): row.episodes or [] for row in seasons if row.season is not None}
                info = self._inspect_item(item, existing)
                if self._stop.is_set():
                    return
                missing = info["season_episode_no_exist_info"]
                status = HistoryStatus.NO_EXIST if missing else HistoryStatus.ALL_EXIST
                ignored = False
                if missing and self._no_exist_action == NoExistAction.ADD_SUBSCRIBE.value:
                    if self._subscribe(info):
                        status = HistoryStatus.ADDED_RSS
                elif missing and self._no_exist_action == NoExistAction.SET_ALL_EXIST.value:
                    status, ignored = HistoryStatus.ALL_EXIST, True
                self._save_record(history, key, status, info, ignored=ignored)
            except Exception as exc:
                logger.error(f"检查 {info['title']} 失败：{exc}")
                self._save_record(history, key, HistoryStatus.FAILED, info, error=str(exc))

    def _inspect_item(self, item, existing):
        """从 V3 身份解析 TMDB 剧集目录；不把其他来源 ID 当作 TMDB ID。"""
        source, media_id = getattr(item, "media_source", None), getattr(item, "media_id", None)
        if not source or not media_id:
            raise ValueError("媒体库条目缺少数据源身份")
        media = self._mediaChain.recognize_media(mtype=MediaType.TV, media_source=source, media_id=str(media_id))
        if not media:
            raise ValueError("未获取到媒体元数据")
        tmdbid = str(media_id) if source == MediaSource.TMDB else str(getattr(media, "tmdb_id", None) or "")
        if not tmdbid.isdigit() or int(tmdbid) <= 0:
            raise ValueError("此媒体尚未关联 TMDB 身份，无法检查缺集")
        if source != MediaSource.TMDB:
            media = self._mediaChain.recognize_media(mtype=MediaType.TV, media_source=MediaSource.TMDB, media_id=tmdbid)
            if not media:
                raise ValueError("未获取到关联 TMDB 媒体信息")
        info = create_tv_no_exist_info(title=media.title or item.title or "未知",
                                      year=str(media.year or item.year or ""), path=item.path or "",
                                      tmdbid=int(tmdbid), poster_path=media.poster_path or default_poster_path,
                                      vote_average=media.vote_average or 0, last_air_date=media.last_air_date or "未知")
        info.update(media_source=MediaSource.TMDB.value, media_id=tmdbid, numbering_checked=True)
        if not media.seasons:
            raise ValueError("未获取到 TMDB 季目录")
        today = self._now().date()
        existing = {int(season): set(episodes or []) for season, episodes in existing.items()}
        present = {(s, int(n)) for s, numbers in existing.items() for n in numbers if s > 0 and int(n) > 0}
        directory = {int(s): {int(n) for n in numbers} for s, numbers in media.seasons.items() if int(s) > 0}
        grouped = None
        if any(n not in directory.get(s, ()) for s, n in present):
            default = {}
            for s, numbers in directory.items():
                rows = self._tmdbChain.tmdb_episodes(tmdbid=int(tmdbid), season=s)
                season_rows = {(s, e.episode_number): e for e in rows or [] if e and e.episode_number}
                if any((s, n) not in season_rows for n in numbers):
                    raise ValueError('默认季目录不完整，无法核对编号')
                default.update(season_rows)
            gid, grouped, inventory, changes, covered = resolve_group(self._tmdbChain, media, int(tmdbid), default, present)
            if any(e.air_date and str(e.air_date) < today.isoformat() for k, e in default.items() if k not in covered):
                raise ValueError('剧集组未覆盖已播出的默认集数，需人工核对')
            info.update(episode_group=gid, alignment=changes)
            existing = {s: {n for ss, n in inventory if ss == s} for s, _ in grouped}
        for season in sorted({s for s, _ in grouped} if grouped else directory):
            if self._stop.is_set():
                break
            if self._only_season_exist and not existing.get(season):
                continue
            episodes = ([e for (s, _), e in grouped.items() if s == season] if grouped else
                        self._tmdbChain.tmdb_episodes(tmdbid=int(tmdbid), season=season))
            if not episodes:
                raise ValueError(f"未获取到 TMDB 第 {season} 季集数")
            aired, all_numbers = set(), set()
            for episode in episodes:
                if not episode or not episode.episode_number or int(episode.episode_number) <= 0:
                    continue
                number = int(episode.episode_number)
                all_numbers.add(number)
                if not episode.air_date:
                    continue
                try:
                    air_date = datetime.date.fromisoformat(str(episode.air_date))
                except ValueError:
                    continue
                # 保持上游语义，播出当天及未来的集数留到后续周期。
                if air_date < today:
                    aired.add(number)
            missing = sorted(aired - existing.get(season, set()))
            if missing:
                info["season_episode_no_exist_info"][str(season)] = {
                    "season": season, "episode_no_exist": missing,
                    "episode_total": len(all_numbers), "whole_season": not bool(existing.get(season))}
        return info

    def _download_path(self, save_path):
        """以目录前缀替换父路径，兼容 Windows 盘符和原冒号规则。"""
        if not save_path:
            return None
        path_class = PureWindowsPath if "\\" in save_path or (len(save_path) > 1 and save_path[1] == ":") else PurePosixPath
        parent = path_class(save_path).parent
        for rule in self._save_path_replaces:
            separator = "=>" if "=>" in rule else ":"
            left, found, right = rule.partition(separator)
            left, right = left.strip(), right.strip()
            if not found or not left or not right:
                continue
            try:
                relative = parent.relative_to(path_class(left))
            except ValueError:
                continue
            target_class = PureWindowsPath if "\\" in right or (len(right) > 1 and right[1] == ":") else PurePosixPath
            return str(target_class(right).joinpath(*relative.parts))
        return None

    def _subscribe(self, info):
        """按 TMDB 身份逐季补订阅；只在全部季成功时返回成功。"""
        tmdbid = str(info.get("media_id") or info.get("tmdbid") or "")
        seasons = info.get("season_episode_no_exist_info") or {}
        if not tmdbid.isdigit() or int(tmdbid) <= 0 or not info.get("title") or not seasons:
            return False
        for number, season_info in seasons.items():
            if self._stop.is_set():
                return False
            season = int(number)
            group = {'episode_group': info['episode_group']} if info.get('episode_group') else {}
            if self._subOper.exists(media_source=MediaSource.TMDB, media_id=tmdbid, season=season, **group):
                continue
            sub_id, message = self._subChain.add(title=info["title"], year=str(info.get("year") or ""),
                mtype=MediaType.TV, media_source=MediaSource.TMDB, media_id=tmdbid,
                season=season, exist_ok=True, username=self.plugin_name,
                **group,
                save_path=self._download_path(info.get("path")), total_episode=season_info.get("episode_total"))
            if not sub_id:
                logger.warning(f"订阅 {info['title']} 第 {season} 季失败：{message}")
                return False
        return True

    def _change_history(self, key, action) -> Response[None]:
        if not self._run_lock.acquire(blocking=False):
            return Response(success=False, message="正在检查媒体库，请稍后再试")
        try:
            history = self._history()
            record = history["details"].get(key)
            if not record:
                return Response(success=False, message="未找到检查记录")
            if action == "delete":
                del history["details"][key]
                history["item_unique_flags"] = list(history["details"])
                self.save_data("history", history)
            else:
                info = record.get("tv_no_exist_info") or {}
                if action == "subscribe" and (not info.get('numbering_checked') or record.get('ignored')
                        or record.get('exist_status') != HistoryStatus.NO_EXIST.value):
                    return Response(success=False, message="请先重新检查媒体库，确认当前缺集后再订阅")
                if action == "subscribe" and not self._subscribe(info):
                    return Response(success=False, message="订阅失败，请查看插件日志")
                status = HistoryStatus.ADDED_RSS if action == "subscribe" else HistoryStatus.ALL_EXIST
                self._save_record(history, key, status, info, ignored=action == "mark")
            return Response(success=True, message={"delete": "删除成功", "mark": "标记存在成功", "subscribe": "订阅成功"}[action])
        except Exception as exc:
            logger.error(f"操作缺集记录失败：{exc}")
            return Response(success=False, message="操作失败，请查看插件日志")
        finally:
            self._run_lock.release()

    def delete_history(self, key: str = Body(..., embed=True)) -> Response[None]:
        """删除记录，下次扫描重新检查。"""
        return self._change_history(key, "delete")

    def set_all_exist_history(self, key: str = Body(..., embed=True)) -> Response[None]:
        """手动标记后不再检查，删除记录可恢复。"""
        return self._change_history(key, "mark")

    def add_subscribe_history(self, key: str = Body(..., embed=True)) -> Response[None]:
        """手动订阅记录中的缺失季。"""
        return self._change_history(key, "subscribe")

    def preview_alignment(self, key: str = Body(...), old: str = Body(...),
                          _: object = Depends(get_current_active_manage_user)) -> Response[dict]:
        return self._alignment_action(key, old, None)

    def confirm_alignment(self, key: str = Body(...), old: str = Body(...), token: str = Body(..., min_length=1),
                          _: object = Depends(get_current_active_manage_user)) -> Response[None]:
        return self._alignment_action(key, old, token)

    def _alignment_action(self, key, old, token):
        if not self._run_lock.acquire(blocking=False):
            return Response(success=False, message='正在检查或整理，请稍后再试')
        record = None
        try:
            history = self._history()
            record = history['details'].get(key) or {}
            info = record.get('tv_no_exist_info') or {}
            change = next((r for r in info.get('alignment', []) if r['old'] == old), None)
            if not change or record.get('ignored') or self._stop.is_set():
                return Response(success=False, message='编号已变化或检查已暂停，请重新扫描')
            journal = record.setdefault('journal', {})
            if old in journal:
                return Response(success=False, message='已有提交记录，请核对宿主整理历史')
            previous = record.pop('preview', {})
            if token is not None and (token != previous.get('token') or previous.get('old') != old
                                      or time.time() > previous.get('expires', 0)):
                return Response(success=False, message='预览已失效，请重新预览')
            args, plan = reorganize.prepare(info, change)
            if token is None:
                record['preview'] = dict(old=old, plan=plan, token=secrets.token_urlsafe(24), expires=time.time()+600)
                message = '预览已生成，尚未移动文件'
            elif plan != previous['plan']:
                raise ValueError('文件或预览已变化，请重新预览')
            else:
                journal[old] = '已提交，待核对'
                self.save_data('history', history)  # 写前记录；中断后不能盲目重放
                journal[old] = reorganize.submit(args, plan)
                message = journal[old]
            record.pop('alignment_error', None)
            self.save_data('history', history)
            if token is None:
                fields = {k: plan.get(k) for k in ('src', 'current', 'target')}
                return Response(success=True, message=message, data=dict(paths=fields, token=record['preview']['token']))
            return Response(success=True, message=message)
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else '宿主查询或整理失败，请核对整理历史'
            if record:
                record['alignment_error'] = message
                self.save_data('history', history)
            return Response(success=False, message=message)
        finally:
            self._run_lock.release()

    def get_form(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        return [
            {
                "component": "VForm",
                "content": [
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "enabled",
                                            "label": "启用插件",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "only_season_exist",
                                            "label": "仅检查已有季缺失",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "clear",
                                            "label": "清理检查记录",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "onlyonce",
                                            "label": "立即运行一次",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "cron",
                                            "label": "执行周期",
                                            "placeholder": "5位cron表达式, 留空自动",
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSelect",
                                        "props": {
                                            "model": "history_type",
                                            "label": "历史数据类型",
                                            "items": [
                                                {
                                                    "title": f"{HistoryDataType.LATEST.value}",
                                                    "value": f"{HistoryDataType.LATEST.value}",
                                                },
                                                {
                                                    "title": f"{HistoryDataType.NO_EXIST.value}",
                                                    "value": f"{HistoryDataType.NO_EXIST.value}",
                                                },
                                                {
                                                    "title": HistoryDataType.ALIGN.value,
                                                    "value": HistoryDataType.ALIGN.value,
                                                },
                                                {
                                                    "title": f"{HistoryDataType.NOT_ALL_NO_EXIST.value}",
                                                    "value": f"{HistoryDataType.NOT_ALL_NO_EXIST.value}",
                                                },
                                                {
                                                    "title": f"{HistoryDataType.ALL_EXIST.value}",
                                                    "value": f"{HistoryDataType.ALL_EXIST.value}",
                                                },
                                                {
                                                    "title": f"{HistoryDataType.ADDED_RSS.value}",
                                                    "value": f"{HistoryDataType.ADDED_RSS.value}",
                                                },
                                                {
                                                    "title": f"{HistoryDataType.FAILED.value}",
                                                    "value": f"{HistoryDataType.FAILED.value}",
                                                },
                                                {
                                                    "title": f"{HistoryDataType.ALL.value}",
                                                    "value": f"{HistoryDataType.ALL.value}",
                                                },
                                            ],
                                        },
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSelect",
                                        "props": {
                                            "model": "no_exist_action",
                                            "label": "缺失处理方式",
                                            "items": [
                                                {
                                                    "title": f"{NoExistAction.ONLY_HISTORY.value}",
                                                    "value": f"{NoExistAction.ONLY_HISTORY.value}",
                                                },
                                                {
                                                    "title": f"{NoExistAction.ADD_SUBSCRIBE.value}",
                                                    "value": f"{NoExistAction.ADD_SUBSCRIBE.value}",
                                                },
                                                {
                                                    "title": f"{NoExistAction.SET_ALL_EXIST.value}",
                                                    "value": f"{NoExistAction.SET_ALL_EXIST.value}",
                                                },
                                            ],
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 12},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "whitelist_librarys",
                                            "label": "电视剧媒体库白名单",
                                            "placeholder": "留空检查全部电视剧媒体库，多个名称用英文逗号分隔",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 12},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "whitelist_media_servers",
                                            "label": "媒体服务器名称白名单",
                                            "placeholder": "留空默认全部, 多个名称用英文逗号分隔: emby,embyA,embyB,jellyfin,plex",
                                        },
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "content": [
                                    {
                                        "component": "VTextarea",
                                        "props": {
                                            "model": "save_path_replaces",
                                            "label": "下载路径替换, 一行一个",
                                            "placeholder": "将媒体库电视剧的路径替换为下载路径, 推荐用 => 分隔（兼容原冒号规则）。不输入则按默认下载路径处理。\n例如将'/media/library/tv/上载新生 (2020)'的下载路径设置为'/downloads/tv', 则输入 /media/library => /downloads",
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                ],
            }
        ], {
            "enabled": False,
            "cron": "0 */12 * * *",
            "onlyonce": False,
            "only_season_exist": True,
            "clear": False,
            "history_type": HistoryDataType.LATEST.value,
            "save_path_replaces": "",
            "no_exist_action": NoExistAction.ONLY_HISTORY.value,
            "whitelist_media_servers": "",
            "whitelist_librarys": "",
        }

    @staticmethod
    def get_render_mode():
        if (Path(__file__).parent / 'dist' / 'assets' / 'remoteEntry.js').is_file():
            return 'vue', 'dist/assets'
        return 'vuetify', None

    def get_page(self) -> List[Dict[str, Any]]:
        if self.get_render_mode()[0] == 'vue':
            return []
        return render_page(self._history()['details'], self._history_type, settings.MP_DOMAIN())

    def list_records(self, _: object = Depends(get_current_active_manage_user)) -> Response[dict]:
        rows = []
        for key, r in self._history()['details'].items():
            info = r.get('tv_no_exist_info') or {}
            journal = r.get('journal') or {}
            changes = [dict(old=c['old'], new=c['new'], state=journal.get(c['old'])) for c in info.get('alignment', [])]
            rows.append(dict(key=key, title=info.get('title') or '未知剧集', tmdbid=info.get('tmdbid'),
                             status=r.get('exist_status'), updated=r.get('last_update_full') or '',
                             error=r.get('error') or r.get('alignment_error'), checked=bool(info.get('numbering_checked')),
                             ignored=bool(r.get('ignored')), changes=changes,
                             missing=list((info.get('season_episode_no_exist_info') or {}).values())))
        rows.sort(key=lambda row: row['updated'], reverse=True)
        return Response(success=True, data=dict(records=rows, default_filter=self._history_type))

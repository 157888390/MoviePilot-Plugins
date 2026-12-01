# SPDX-License-Identifier: GPL-3.0
# Derived from boeto/MoviePilot-Plugins, EpisodeNoExist 2.0.5.
# Upstream commit: 5d5aa4615266c9e6cea7e67545124ec8a7eb6eda
# Modified by 157888390: V3 identities, SDK imports, API and scan lifecycle.
from __future__ import annotations

import datetime
import hashlib
from copy import deepcopy
from enum import Enum
from pathlib import PurePosixPath, PureWindowsPath
from threading import Event, Lock
from typing import Any, Dict, List, Optional, TypedDict
from urllib.parse import urlencode

import pytz
from fastapi import Body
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
    plugin_version = "3.0.0"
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
        return [{"path": "/" + name, "endpoint": getattr(self, name),
                 "methods": ["POST"], "auth": "bear", "summary": summary,
                 "response_model": Response[None]}
                for name, summary in (("delete_history", "删除缺集检查记录"),
                                      ("set_all_exist_history", "标记缺集记录为存在"),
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
        history["details"][key] = {"exist_status": status.value, "tv_no_exist_info": info,
                                   "last_update": now.strftime("%m-%d %H:%M"),
                                   "last_update_full": now.strftime("%Y-%m-%d %H:%M:%S"),
                                   "error": error, "ignored": ignored}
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
        info.update(media_source=MediaSource.TMDB.value, media_id=tmdbid)
        if not media.seasons:
            raise ValueError("未获取到 TMDB 季目录")
        today = self._now().date()
        existing = {int(season): set(episodes or []) for season, episodes in existing.items()}
        for season in sorted(int(number) for number in media.seasons if int(number) > 0):
            if self._stop.is_set():
                break
            if self._only_season_exist and not existing.get(season):
                continue
            episodes = self._tmdbChain.tmdb_episodes(tmdbid=int(tmdbid), season=season)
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
            if self._subOper.exists(media_source=MediaSource.TMDB, media_id=tmdbid, season=season):
                continue
            sub_id, message = self._subChain.add(title=info["title"], year=str(info.get("year") or ""),
                mtype=MediaType.TV, media_source=MediaSource.TMDB, media_id=tmdbid,
                season=season, exist_ok=True, username=self.plugin_name,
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

    def __get_action_buttons_content(self, unique: str | None, status: str):
        if not unique:
            return []
        action_buttons = {
            "add_subscribe_history": {
                "component": "VBtn",
                "props": {
                    "class": "text-primary flex-grow",
                    "variant": "tonal",
                    "style": "height: 100%",
                },
                "events": {
                    "click": {
                        "api": "plugin/EpisodeNoExist/add_subscribe_history",
                        "method": "post",
                        "params": {
                            "key": f"{unique}",
                        },
                    }
                },
                "text": "订阅缺失",
            },
            "set_all_exist_history": {
                "component": "VBtn",
                "props": {
                    "class": "text-success flex-grow",
                    "style": "height: 100%",
                    "variant": "tonal",
                },
                "events": {
                    "click": {
                        "api": "plugin/EpisodeNoExist/set_all_exist_history",
                        "method": "post",
                        "params": {
                            "key": f"{unique}",
                        },
                    }
                },
                "text": "标记存在",
            },
            "delete_history": {
                "component": "VBtn",
                "props": {
                    "class": "text-error flex-grow",
                    "style": "height: 100%",
                    "variant": "tonal",
                },
                "events": {
                    "click": {
                        "api": "plugin/EpisodeNoExist/delete_history",
                        "method": "post",
                        "params": {
                            "key": f"{unique}",
                        },
                    }
                },
                "text": "删除记录",
            },
        }

        action_names = {
            HistoryStatus.NO_EXIST.value: [
                "delete_history",
                "set_all_exist_history",
                "add_subscribe_history",
            ],
            HistoryStatus.ADDED_RSS.value: [
                "delete_history",
                "set_all_exist_history",
            ],
        }.get(status, ["delete_history"])

        action_buttons_list = [
            action_buttons.get(name)
            for name in action_names
            if action_buttons.get(name) is not None
        ]

        return action_buttons_list

    def __get_history_post_content(self, history: ExtendedHistoryDetail):
        def __count_seasons_episodes(
            seasons_episodes_info: Dict[str, EpisodeNoExistInfo],
        ):
            seasons_episodes_info = seasons_episodes_info or {}
            seasons_count = len(seasons_episodes_info.keys())
            episodes_count = 0
            for season in seasons_episodes_info.values():
                episode_no_exist = season.get("episode_no_exist")
                if episode_no_exist:
                    episodes_count += len(episode_no_exist)
                else:
                    episodes_count += season.get("episode_total", 0)
            return seasons_count, episodes_count

        history = history or {}
        time_str = history.get("last_update")

        tv_no_exist_info: TvNoExistInfo = history.get("tv_no_exist_info") or {}  # type: ignore

        title = tv_no_exist_info.get("title", "未知")
        title = title[:8] + "..." if len(title) > 8 else title

        year = tv_no_exist_info.get("year", "未知")
        tmdbid = tv_no_exist_info.get("tmdbid", 0)
        poster = tv_no_exist_info.get("poster_path", default_poster_path)
        vote = tv_no_exist_info.get("vote_average", 0.0)
        last_air_date = tv_no_exist_info.get("last_air_date", "未知")
        season_episode_no_exist_info = tv_no_exist_info.get(
            "season_episode_no_exist_info", {}
        )

        season_no_exist_count, episode_no_exist_count = (
            __count_seasons_episodes(season_episode_no_exist_info)
        )

        _status = history.get("exist_status") or HistoryStatus.UNKNOW.value
        status = _status
        if history.get("error"):
            status = f"{status}：{history['error']}"
        if status == HistoryStatus.NO_EXIST.value:
            status = (
                f"缺失{season_no_exist_count}季, {episode_no_exist_count}集"
            )

        mp_domain = settings.MP_DOMAIN()
        link = "#/media?" + urlencode({"media_source": MediaSource.TMDB.value, "media_id": str(tmdbid), "type": MediaType.TV.value})
        if mp_domain:
            link = f"{mp_domain.rstrip('/')}/{link}"

        unique = history.get("unique")

        if tmdbid and tmdbid != 0:
            href = f"{link}"
        else:
            href = "#"

        action_buttons_content = self.__get_action_buttons_content(
            unique,
            _status,
        )

        component = {
            "component": "VCard",
            "props": {
                "variant": "tonal",
                "props": {"class": ""},
            },
            "content": [
                {
                    "component": "div",
                    "props": {"class": "flex flex-row"},
                    "content": [
                        {
                            "component": "VImg",
                            "props": {
                                "src": poster,
                                "height": 240,
                                "width": 160,
                                "aspect-ratio": "2/3",
                                "class": "object-cover shadow ring-gray-500 max-w-32",
                                "cover": True,
                                "transition": True,
                                "lazy-src": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAPAAAACgCAQAAACY0inuAAABB0lEQVR42u3RMREAAAjEMF45M65xwcClEppMlx4XwIAFWIAFWIAFWIABC7AAC7AAC7AAAxZgARZgARZgARZgwAIswAIswAIswIAFWIAFWIAFWIABC7AAC7AAC7AACzBgARZgARZgARZgwAIswAIswAIswIABAxZgARZgARZgAQYswAIswAIswAIMWIAFWIAFWIAFWIABC7AAC7AAC7AAAxZgARZgARZgAQYswAIswAIswAIswIAFWIAFWIAFWIABC7AAC7AAC7AAAzYBsAALsAALsAALMGABFmABFmABFmDAAizAAizAAizAAgxYgAVYgAVYgAUYsAALsAALsAALMGABFmAB1m0LDz+locM0WkgAAAAASUVORK5CYII=",
                            },
                        },
                        {
                            "component": "div",
                            "props": {"class": ""},
                            "content": [
                                {
                                    "component": "VCardTitle",
                                    "props": {
                                        "class": "pt-6 pl-4 pr-4 text-lg whitespace-nowrap",
                                        "style": "width: 12rem",
                                    },
                                    "content": [
                                        {
                                            "component": "a",
                                            "props": {
                                                "href": f"{href}",
                                                "target": "_blank",
                                            },
                                            "text": title,
                                        }
                                    ],
                                },
                                {
                                    "component": "VCardText",
                                    "props": {
                                        "class": "pa-0 pl-4 pr-4 pb-1 whitespace-nowrap"
                                    },
                                    "text": f"状态: {status}",
                                },
                                {
                                    "component": "VCardText",
                                    "props": {
                                        "class": "pa-0 pl-4 pr-4 py-1 whitespace-nowrap"
                                    },
                                    "text": f"年份: {year}",
                                },
                                {
                                    "component": "VCardText",
                                    "props": {
                                        "class": "pa-0 pl-4 pr-4 py-1 whitespace-nowrap"
                                    },
                                    "text": f"评分: {vote}",
                                },
                                {
                                    "component": "VCardText",
                                    "props": {
                                        "class": "pa-0 pl-4 pr-4 py-1 whitespace-nowrap"
                                    },
                                    "text": f"检查: {time_str}",
                                },
                                {
                                    "component": "VCardText",
                                    "props": {
                                        "class": "pa-0 pl-4 pr-4 py-1 whitespace-nowrap"
                                    },
                                    "text": f"最后: {last_air_date}",
                                },
                            ],
                        },
                    ],
                },
                {
                    "component": "VBtnToggle",
                    "props": {
                        "class": "bg-opacity-80 flex flex-row-reverse justify-between items-center flex-nowrap space-x-reverse space-x-4",
                        "variant": "tonal",
                        "rounded": "0",
                    },
                    "content": action_buttons_content,
                },
            ],
        }

        return component

    def __get_historys_posts_content(
        self, historys: List[ExtendedHistoryDetail] | None
    ):

        posts_content = []
        if not historys:
            posts_content = [
                {
                    "component": "div",
                    "text": "暂无数据",
                    "props": {
                        "class": "text-start",
                    },
                }
            ]
        else:
            for history in historys:
                posts_content.append(self.__get_history_post_content(history))

        component = {
            "component": "div",
            "content": [
                {
                    "component": "VCardTitle",
                    "props": {
                        "class": "pt-8 pb-2 px-0 text-base whitespace-nowrap text-center",
                    },
                    "content": [
                        {
                            "component": "span",
                            "text": f"··· {self._history_type} ···",
                        }
                    ],
                },
                {
                    "component": "div",
                    "props": {
                        "class": "flex flex-row flex-wrap gap-4 items-center justify-center",
                    },
                    "content": posts_content,
                },
            ],
        }

        return component

    @staticmethod
    def __get_svg_content(color: str, ds: List[str]):
        def __get_path_content(fill: str, d: str) -> dict[str, Any]:
            return {
                "component": "path",
                "props": {"fill": fill, "d": d},
            }

        path_content = [__get_path_content(color, d) for d in ds]
        component = {
            "component": "svg",
            "props": {
                "class": "icon",
                "viewBox": "0 0 1024 1024",
                "width": "40",
                "height": "40",
            },
            "content": path_content,
        }
        return component

    @staticmethod
    def __get_icon_content():
        color = "#8a8a8a"
        icon_content = {
            Icons.TARGET: EpisodeNoExist.__get_svg_content(
                color,
                [
                    "M512 307.2c-114.688 0-204.8 90.112-204.8 204.8 0 110.592 90.112 204.8 204.8 204.8s204.8-90.112 204.8-204.8-90.112-204.8-204.8-204.8z",
                    "M962.56 471.04H942.08c-20.48-204.8-184.32-372.736-389.12-389.12v-20.48c0-24.576-16.384-40.96-40.96-40.96s-40.96 16.384-40.96 40.96v16.384c-204.8 20.48-372.736 184.32-389.12 393.216h-20.48c-24.576 0-40.96 16.384-40.96 40.96s16.384 40.96 40.96 40.96h16.384c20.48 204.8 184.32 372.736 393.216 393.216v16.384c0 24.576 16.384 40.96 40.96 40.96s40.96-16.384 40.96-40.96V942.08c204.8-20.48 372.736-184.32 393.216-389.12h16.384c24.576 0 40.96-16.384 40.96-40.96s-16.384-40.96-40.96-40.96z m-409.6 389.12v-24.576c0-24.576-16.384-40.96-40.96-40.96s-40.96 16.384-40.96 40.96v24.576c-159.744-20.48-290.816-147.456-307.2-307.2h24.576c24.576 0 40.96-16.384 40.96-40.96s-16.384-40.96-40.96-40.96H163.84c16.384-159.744 147.456-290.816 307.2-307.2v24.576c0 24.576 16.384 40.96 40.96 40.96s40.96-16.384 40.96-40.96V163.84c159.744 20.48 290.816 147.456 307.2 307.2h-24.576c-24.576 0-40.96 16.384-40.96 40.96s16.384 40.96 40.96 40.96h24.576c-16.384 159.744-147.456 290.816-307.2 307.2z",
                ],
            ),
            Icons.ADD_SCHEDULE: EpisodeNoExist.__get_svg_content(
                color,
                [
                    "M611.157333 583.509333h-63.146666v-63.146666c0-20.138667-16.042667-36.181333-35.84-36.181334-20.138667 0-35.84 16.042667-35.84 35.84v63.146667h-63.146667c-19.797333 0-36.181333 16.384-36.181333 36.181333 0.7168 21.128533 16.759467 35.498667 36.181333 36.181334h63.146667v62.805333c0 20.923733 16.759467 35.84 35.84 35.84 19.797333 0 35.84-16.042667 35.84-35.84v-63.146667h63.146666a35.84 35.84 0 1 0 0-71.68z",
                    "M839.338667 145.749333h-13.653334v86.016c0 56.32-45.738667 102.4-102.4 102.4-56.32 0-102.4-46.08-102.4-102.4V145.749333h-217.770666v86.016c0 56.32-46.08 102.4-102.4 102.4-56.661333 0-102.4-46.08-102.4-102.4V145.749333h-13.653334C120.490667 145.749333 68.266667 197.973333 68.266667 262.144v551.594667c0 64.170667 52.224 116.394667 116.394666 116.394666h654.677334c64.170667 0 116.394667-52.224 116.394666-116.394666V262.144c0-64.170667-52.224-116.394667-116.394666-116.394667z m0 716.117334H184.661333c-26.624 0-48.128-21.504-48.128-48.128V402.773333h750.933334v410.965334c0 26.624-21.504 48.128-48.128 48.128z",
                    "M300.612267 265.796267a34.133333 34.133333 0 0 0 34.133333-34.133334V128a34.133333 34.133333 0 1 0-68.266667 0v103.6288a34.133333 34.133333 0 0 0 34.133334 34.133333zM723.3536 265.796267a34.133333 34.133333 0 0 0 34.133333-34.133334V128a34.133333 34.133333 0 1 0-68.266666 0v103.6288a34.133333 34.133333 0 0 0 34.133333 34.133333z",
                ],
            ),
            Icons.BUG_REMOVE: EpisodeNoExist.__get_svg_content(
                color,
                [
                    "M945.000296 566.802963c-25.486222-68.608-91.211852-79.530667-144.19437-72.855704a464.402963 464.402963 0 0 0-29.316741-101.148444c20.366222-8.343704 48.279704-12.136296 70.731852 14.487704a37.925926 37.925926 0 0 0 57.912889-49.000297c-51.655111-61.060741-117.94963-53.589333-164.636445-32.426666a333.482667 333.482667 0 0 0-72.021333-78.696297c2.654815-11.377778 4.399407-23.021037 4.399408-35.157333 0-19.683556-4.020148-38.305185-10.695112-55.675259 10.467556-10.960593 30.644148-25.979259 61.705482-23.058963a37.660444 37.660444 0 0 0 41.339259-34.17126 37.925926 37.925926 0 0 0-34.133333-41.339259 145.294222 145.294222 0 0 0-113.246815 36.560593A153.182815 153.182815 0 0 0 513.137778 56.888889c-36.408889 0-69.404444 13.160296-95.876741 34.285037a145.59763 145.59763 0 0 0-109.37837-33.450667 37.925926 37.925926 0 1 0 7.205926 75.548445 73.007407 73.007407 0 0 1 55.902814 17.597629A154.737778 154.737778 0 0 0 358.4 212.005926c0 12.212148 1.782519 23.969185 4.475259 35.384889A334.051556 334.051556 0 0 0 290.512593 326.807704c-46.800593-21.845333-114.194963-30.492444-166.646519 31.478518a37.925926 37.925926 0 0 0 57.912889 49.000297c23.134815-27.382519 52.261926-22.641778 72.969481-13.615408a464.213333 464.213333 0 0 0-28.975407 100.655408c-53.475556-7.395556-120.832 2.768593-146.773333 72.438518a37.925926 37.925926 0 1 0 71.111111 26.43437c10.24-27.534222 44.259556-27.230815 68.532148-23.134814-0.644741 33.374815 1.137778 64.891259 9.253926 106.192592-38.456889 10.884741-81.768296 39.405037-101.793185 103.461926a37.925926 37.925926 0 0 0 72.438518 22.603852c11.150222-35.65037 32.768-48.810667 49.682963-53.551407 47.900444 129.024 148.555852 218.339556 265.102222 218.339555 116.280889 0 216.746667-88.936296 264.798815-217.467259 16.535704 5.271704 36.712296 18.659556 47.369482 52.679111a37.888 37.888 0 1 0 72.400592-22.603852c-19.569778-62.691556-61.44-91.401481-99.252148-102.779259 8.305778-42.059852 10.012444-73.500444 9.367704-107.254519 24.007111-3.678815 55.978667-3.109926 65.877333 23.514074a37.925926 37.925926 0 1 0 71.111111-26.396444z m-321.308444 69.973333c14.791111 14.791111 14.791111 39.063704 0 53.854815a38.039704 38.039704 0 0 1-53.475556 0l-56.888889-56.888889-56.888888 56.888889a38.456889 38.456889 0 0 1-53.854815 0c-14.791111-14.791111-14.791111-39.063704 0-53.854815l56.888889-56.888889-56.888889-56.888888a37.774222 37.774222 0 0 1 0-53.475556c14.791111-14.791111 39.063704-14.791111 53.854815 0l56.888888 56.888889 56.888889-56.888889a37.774222 37.774222 0 0 1 53.475556 0c14.791111 14.791111 14.791111 38.684444 0 53.475556l-56.888889 56.888888 56.888889 56.888889z"
                ],
            ),
            Icons.WARNING: EpisodeNoExist.__get_svg_content(
                color,
                [
                    "M965.316923 727.276308l-319.015385-578.953846c-58.171077-106.299077-210.944-106.023385-268.996923 0l-318.621538 579.347692c-56.359385 102.636308 18.116923 227.643077 134.695385 227.643077h637.243076c116.184615 0 191.172923-124.416 134.695385-228.036923z m-453.316923 26.781538c-24.812308 0-44.504615-20.086154-44.504615-44.504615 0-24.812308 19.692308-44.898462 44.504615-44.898462a44.701538 44.701538 0 0 1 0 89.403077z m57.501538-361.156923l-20.873846 170.929231c-1.575385 19.298462-17.329231 33.870769-36.627692 33.870769s-35.446154-14.572308-37.021538-33.870769l-20.48-170.929231c-3.150769-33.870769 23.630769-63.015385 57.501538-63.015385 29.932308 0 57.501538 21.582769 57.501538 63.015385z"
                ],
            ),
            Icons.GLASSES: EpisodeNoExist.__get_svg_content(
                color,
                [
                    "M1028.096 503.808L815.104 204.8c-8.192-12.288-20.48-16.384-32.768-16.384h-126.976c-24.576 0-40.96 20.48-40.96 40.96 0 24.576 20.48 40.96 40.96 40.96h102.4l131.072 184.32H143.36l135.168-188.416h102.4c24.576 0 40.96-16.384 40.96-40.96s-16.384-40.96-40.96-40.96H253.952c-16.384 0-24.576 8.192-32.768 16.384L8.192 499.712c0 8.192-8.192 32.768-8.192 53.248v188.416c0 53.248 45.056 94.208 98.304 94.208h266.24c53.248 0 94.208-40.96 94.208-94.208v-188.416-12.288h122.88V741.376c0 53.248 40.96 94.208 98.304 94.208h266.24c53.248 0 94.208-40.96 94.208-94.208v-188.416c0-16.384-8.192-40.96-12.288-49.152zM376.832 716.8c0 20.48-16.384 40.96-40.96 40.96H122.88c-20.48 0-40.96-20.48-40.96-40.96v-135.168c0-24.576 20.48-40.96 40.96-40.96H335.872c24.576 0 40.96 16.384 40.96 40.96v135.168z m581.632 0c0 20.48-16.384 40.96-40.96 40.96H704.512c-20.48 0-40.96-20.48-40.96-40.96v-135.168c0-24.576 20.48-40.96 40.96-40.96h212.992c24.576 0 40.96 16.384 40.96 40.96v135.168z",
                ],
            ),
            Icons.STATISTICS: EpisodeNoExist.__get_svg_content(
                color,
                [
                    "M471.04 270.336V20.48c-249.856 20.48-450.56 233.472-450.56 491.52 0 274.432 225.28 491.52 491.52 491.52 118.784 0 229.376-40.96 315.392-114.688L655.36 708.608c-40.96 28.672-94.208 45.056-139.264 45.056-135.168 0-245.76-106.496-245.76-245.76 0-114.688 81.92-217.088 200.704-237.568z",
                    "M552.96 20.48v249.856C655.36 286.72 737.28 368.64 753.664 471.04h249.856C983.04 233.472 790.528 40.96 552.96 20.48zM712.704 651.264l176.128 176.128c65.536-77.824 106.496-172.032 114.688-274.432h-249.856c-8.192 36.864-20.48 69.632-40.96 98.304z",
                ],
            ),
        }
        return icon_content

    @staticmethod
    def __get_historys_statistic_content(
        title: str, value: str, icon_name: Icons
    ) -> dict[str, Any]:
        icon_content = EpisodeNoExist.__get_icon_content().get(icon_name, "")
        total_elements = {
            "component": "VCard",
            "props": {
                "variant": "tonal",
                "style": "width: 10rem;",
            },
            "content": [
                {
                    "component": "VCardText",
                    "props": {
                        "class": "d-flex align-center",
                    },
                    "content": [
                        icon_content,
                        {
                            "component": "div",
                            "props": {
                                "class": "ml-2",
                            },
                            "content": [
                                {
                                    "component": "span",
                                    "props": {"class": "text-caption"},
                                    "text": f"{title}",
                                },
                                {
                                    "component": "div",
                                    "props": {
                                        "class": "d-flex align-center flex-wrap"
                                    },
                                    "content": [
                                        {
                                            "component": "span",
                                            "props": {"class": "text-h6"},
                                            "text": f"{value}",
                                        }
                                    ],
                                },
                            ],
                        },
                    ],
                }
            ],
        }
        return total_elements

    def __get_historys_statistics_content(
        self,
        historys_total,
        historys_no_exist_total,
        historys_fail_total,
        historys_all_exist_total,
        historys_added_rss_total,
        history_not_all_no_exist_total,
    ):

        # 数据统计
        data_statistics = [
            {
                "title": "总处理",
                "value": f"{historys_total}部",
                "icon_name": Icons.STATISTICS,
            },
            {
                "title": "存在缺失",
                "value": f"{historys_no_exist_total}部",
                "icon_name": Icons.WARNING,
            },
            {
                "title": "已有季缺失",
                "value": f"{history_not_all_no_exist_total}部",
                "icon_name": Icons.TARGET,
            },
            {
                "title": "未识别",
                "value": f"{historys_fail_total}部",
                "icon_name": Icons.BUG_REMOVE,
            },
            {
                "title": "全部存在",
                "value": f"{historys_all_exist_total}部",
                "icon_name": Icons.GLASSES,
            },
            {
                "title": "已订阅",
                "value": f"{historys_added_rss_total}部",
                "icon_name": Icons.ADD_SCHEDULE,
            },
        ]

        content = list(
            map(
                lambda s: EpisodeNoExist.__get_historys_statistic_content(
                    title=str(s["title"]),
                    value=str(s["value"]),
                    icon_name=Icons(s["icon_name"]),
                ),
                data_statistics,
            )
        )

        component = {
            "component": "VRow",
            "props": {"class": "flex flex-row justify-center flex-wrap gap-6"},
            "content": content,
        }
        return component

    def get_page(self) -> List[Dict[str, Any]]:
        """
        拼装插件详情页面, 需要返回页面配置, 同时附带数据
        """

        # 查询检查记录
        historys = self.get_data("history")

        if not historys:
            return [
                {
                    "component": "div",
                    "text": "暂无数据",
                    "props": {
                        "class": "text-center",
                    },
                }
            ]

        details = historys.get("details", {})

        def sort_history(history_list):
            history_list.sort(
                key=lambda x: x["last_update_full"], reverse=True
            )

        history_failed: List[ExtendedHistoryDetail] = []
        history_all_exist: List[ExtendedHistoryDetail] = []
        history_added_rss: List[ExtendedHistoryDetail] = []
        history_no_exist: List[ExtendedHistoryDetail] = []
        history_all: List[ExtendedHistoryDetail] = []

        # 字典将exist_status映射到相应的列表
        status_to_list = {
            HistoryStatus.FAILED.value: history_failed,
            HistoryStatus.ADDED_RSS.value: history_added_rss,
            HistoryStatus.ALL_EXIST.value: history_all_exist,
            HistoryStatus.NO_EXIST.value: history_no_exist,
        }

        for key, item in details.items():
            item_with_key = item.copy()
            item_with_key["unique"] = key
            history_all.append(item_with_key)

            # 根据exist_status分类项目
            target_list = status_to_list.get(item["exist_status"])
            if target_list is not None:
                target_list.append(item_with_key)

        # 对所有列表排序
        sort_history(history_all)
        sort_history(history_failed)
        sort_history(history_all_exist)
        sort_history(history_added_rss)
        sort_history(history_no_exist)

        # 根据_history_type确定使用的列表
        history_type_to_list = {
            HistoryDataType.FAILED.value: history_failed,
            HistoryDataType.ADDED_RSS.value: history_added_rss,
            HistoryDataType.ALL_EXIST.value: history_all_exist,
            HistoryDataType.NO_EXIST.value: history_no_exist,
            HistoryDataType.ALL.value: history_all,
        }

        def __get_season_episode_no_exist_info(
            _history: ExtendedHistoryDetail,
        ):
            _tv_no_exist_info = _history.get("tv_no_exist_info")
            if not _tv_no_exist_info:
                return []
            _no_exist_info = _tv_no_exist_info.get(
                "season_episode_no_exist_info"
            )
            if not _no_exist_info:
                return []

            _values = _no_exist_info.values()
            return _values

        history_not_all_no_exist = [
            history
            for history in history_no_exist
            if any(
                season_info.get("episode_no_exist") and not season_info.get("whole_season")
                for season_info in __get_season_episode_no_exist_info(history)
            )
        ]

        if self._history_type == HistoryDataType.NOT_ALL_NO_EXIST.value:
            historys_in_type = history_not_all_no_exist
        else:
            historys_in_type = history_type_to_list.get(
                self._history_type, history_all[:6]
            )

        historys_posts_content = self.__get_historys_posts_content(
            historys_in_type
        )

        # 统计数据
        item_unique_flags = historys.get("item_unique_flags", [])
        historys_total = len(item_unique_flags)
        historys_no_exist_total = len(history_no_exist)
        historys_fail_total = len(history_failed)
        historys_added_rss_total = len(history_added_rss)
        historys_all_exist_total = len(history_all_exist)
        historys_all_exist_total = len(history_all_exist)
        history_not_all_no_exist_total = len(history_not_all_no_exist)
        historys_statistics_content = self.__get_historys_statistics_content(
            historys_total=historys_total,
            historys_no_exist_total=historys_no_exist_total,
            historys_fail_total=historys_fail_total,
            historys_all_exist_total=historys_all_exist_total,
            historys_added_rss_total=historys_added_rss_total,
            history_not_all_no_exist_total=history_not_all_no_exist_total,
        )

        # 拼装页面
        return [
            {
                "component": "div",
                "content": [
                    historys_statistics_content,
                    historys_posts_content,
                ],
            },
        ]

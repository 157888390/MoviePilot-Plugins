"""Fill NFO gaps through enabled host metadata providers, preserving source priority."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import re
import unicodedata
from typing import Any, Callable, Iterable, Optional

from app.schemas.types import MediaSource, MediaType
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.media import MediaInfo, MetaInfo
from app.sdk.plugin import ModuleManager

from .enrich import TmdbEnricher
from .nfo import NfoDocument

_ID_FIELDS = {
    "themoviedb": "tmdb_id", "imdb": "imdb_id", "tvdb": "tvdb_id",
    "douban": "douban_id", "bangumi": "bangumi_id", "anilist": "anilist_id",
}
_SUBTYPE_SOURCES = {"TheMovieDb": "themoviedb", "TheTvDb": "tvdb", "IMDb": "imdb",
                    "豆瓣": "douban", "Bangumi": "bangumi", "AniList": "anilist"}


def _source_name(value: Any) -> str:
    return str(getattr(value, "value", value) or "").strip().lower()


def _provider_source(provider: Any) -> str:
    source = getattr(provider, "auxiliary_media_source", None)
    if source:
        return _source_name(source)
    subtype = provider.get_subtype() if callable(getattr(provider, "get_subtype", None)) else None
    return _SUBTYPE_SOURCES.get(str(getattr(subtype, "value", subtype)), "")


def get_host_providers() -> list[Any]:
    """Use the host's running providers and configured search-source order."""
    configured = [_source_name(MediaSource(v.strip())) for v in
                  str(getattr(settings, "SEARCH_SOURCE", "") or "").split(",") if v.strip()]
    providers = list(ModuleManager().get_running_modules("get_media_auxiliary_info"))
    providers = [p for p in providers if _provider_source(p) and
                 (not configured or _provider_source(p) in configured)]
    if configured:
        providers.sort(key=lambda p: configured.index(_provider_source(p)))
    return providers


def _valid_id(value: Any) -> Optional[str]:
    value = str(value or "").strip()
    if value.lower() in {"", "0", "none", "null", "unknown"}:
        return None
    return value


def _titles(media: Any) -> set[str]:
    values = [getattr(media, f, None) for f in ("title", "original_title", "en_title", "original_name")]
    values.extend(getattr(media, "names", None) or [])
    return {re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(v)).casefold())
            for v in values if v and str(v).strip()}


def _same_media(seed: Any, candidate: Any) -> bool:
    """Reject conflicting IDs; otherwise require a shared ID or title AND year."""
    if not candidate or getattr(candidate, "type", None) != seed.type:
        return False
    shared = False
    for name in _ID_FIELDS.values():
        left, right = _valid_id(getattr(seed, name, None)), _valid_id(getattr(candidate, name, None))
        if left and right:
            if left != right:
                return False
            shared = True
    if shared:
        return True
    source = _source_name(getattr(seed, "media_source", None))
    if source and source == _source_name(getattr(candidate, "media_source", None)):
        left, right = _valid_id(getattr(seed, "media_id", None)), _valid_id(getattr(candidate, "media_id", None))
        if left and right:
            return left == right
    year, other_year = str(seed.year or ""), str(getattr(candidate, "year", None) or "")
    return bool(year and year == other_year and _titles(seed).intersection(_titles(candidate)))


@dataclass
class EnrichmentResult:
    updates: dict[str, Any] = field(default_factory=dict)
    tmdb_id: Optional[int] = None
    field_sources: dict[str, str] = field(default_factory=dict)
    unresolved: list[str] = field(default_factory=list)


class HostEnricher:
    """Try TMDB first, then fill only the remaining fields via host providers."""

    def __init__(self, primary: Optional[TmdbEnricher] = None,
                 providers: Optional[Callable[[], Iterable[Any]]] = None):
        self.primary = primary if primary is not None else TmdbEnricher()
        self._providers = providers if providers is not None else get_host_providers

    @property
    def available(self) -> bool:
        return self.primary.available or bool(self._provider_snapshot())

    def _provider_snapshot(self) -> list[Any]:
        try:
            return list(self._providers())
        except Exception as error:
            logger.warn(f"读取宿主补全来源失败：{error}")
            return []

    @staticmethod
    def _seed(kind: str, identity: dict[str, Any], primary_id: Optional[int]) -> Any:
        info = (identity.get("show") or {}) if kind == "episode" else identity
        title = info.get("title") or (identity.get("showtitle") if kind == "episode" else None)
        ids = dict(info.get("source_ids") or {})
        if kind != "episode" and (info.get("tmdb_id") or primary_id):
            ids["themoviedb"] = info.get("tmdb_id") or primary_id
        media = MediaInfo(type=MediaType.MOVIE if kind == "movie" else MediaType.TV,
                          title=title, year=info.get("year"),
                          season=int(identity["season"]) if kind == "episode" and
                          NfoDocument.valid_value("season", identity.get("season")) else None)
        for source, name in _ID_FIELDS.items():
            if _valid_id(ids.get(source)):
                setattr(media, name, ids[source])
        if _valid_id(ids.get("themoviedb")):
            media.media_source, media.media_id = MediaSource.TMDB, str(ids["themoviedb"])
        return media

    def enrich_fields(self, kind: str, identity: dict[str, Any], missing_fields: list[str]) -> EnrichmentResult:
        result = EnrichmentResult(unresolved=list(missing_fields))
        if not missing_fields:
            return result
        updates, result.tmdb_id = self.primary.enrich(kind, identity, missing_fields)
        self._accept(result, updates, "themoviedb")
        if not result.unresolved:
            return result
        seed = self._seed(kind, identity, result.tmdb_id)
        if not seed.title and not any(_valid_id(getattr(seed, f, None)) for f in _ID_FIELDS.values()):
            return result
        seen = {"themoviedb"} if self.primary.available else set()
        for provider in self._provider_snapshot():
            if not result.unresolved:
                break
            source = _provider_source(provider)
            if not source or source in seen:
                continue
            seen.add(source)
            try:
                selection = MediaSource(source)
                lookup = deepcopy(seed)
                field_name = _ID_FIELDS.get(source)
                source_id = getattr(seed, field_name, None) if field_name else (
                    seed.media_id if _source_name(seed.media_source) == source else None)
                if _valid_id(source_id):
                    lookup.media_source, lookup.media_id = selection, str(source_id)
                candidates = provider.get_media_auxiliary_info(mediainfo=lookup, media_source=(selection,)) or []
                for candidate in candidates:
                    if _source_name(getattr(candidate, "media_source", None)) != source or not _same_media(seed, candidate):
                        continue
                    self._accept(result, self._candidate_fields(provider, candidate, kind, identity), source)
                    if not result.tmdb_id and kind != "episode":
                        tmdb_id = _valid_id(getattr(candidate, "tmdb_id", None))
                        if tmdb_id and tmdb_id.isdigit():
                            result.tmdb_id = int(tmdb_id)
                    break
            except Exception as error:
                logger.warn(f"NFO 补全来源 {source} 查询失败，继续其它来源：{error}")
        return result

    @staticmethod
    def _accept(result: EnrichmentResult, values: dict[str, Any], source: str) -> None:
        for name in list(result.unresolved):
            value = values.get(name)
            if NfoDocument.valid_value(name, value):
                result.updates[name] = value
                result.field_sources[name] = source
                result.unresolved.remove(name)

    @staticmethod
    def _candidate_fields(provider: Any, candidate: Any, kind: str, identity: dict[str, Any]) -> dict[str, Any]:
        """Reuse the host's NFO projection; episode content must have exact season/episode."""
        values: dict[str, Any] = {}
        renderer = getattr(provider, "metadata_nfo", None)
        media = deepcopy(candidate)
        media.scrape_source = _source_name(candidate.media_source)
        if callable(renderer):
            season = int(identity["season"]) if kind == "episode" and identity.get("season") is not None else None
            episode = int(identity["episode"]) if kind == "episode" and identity.get("episode") is not None else None
            if kind == "episode" and (season is None or episode is None):
                return {}
            meta = MetaInfo(media.title or "")
            meta.type, meta.year, meta.begin_season, meta.begin_episode = media.type, media.year, season, episode
            text = renderer(meta=meta, mediainfo=media, season=season, episode=episode)
            if text:
                try:
                    doc = NfoDocument.from_xml(text)
                except ValueError as error:
                    # Some providers return season XML for an episode request.
                    if not str(error).startswith("不支持的 NFO 根节点"):
                        raise
                    doc = None
                if doc is not None and doc.kind == kind:
                    if kind == "episode" and (doc.identity().get("season"), doc.identity().get("episode")) != (str(season), str(episode)):
                        return {}
                    if kind == "episode":
                        current_ids = dict(identity.get("source_ids") or {})
                        if identity.get("tmdb_id"):
                            current_ids["themoviedb"] = identity["tmdb_id"]
                        for source, value in doc.source_ids().items():
                            if _valid_id(current_ids.get(source)) and str(current_ids[source]) != str(value):
                                return {}
                    values = doc.values()
                    if kind == "episode":
                        # Generic host renderers wrap show metadata in episodedetails.
                        # Matching requested numbers alone does not make it episode data.
                        show_plot = getattr(candidate, "overview", None)
                        plot = values.get("plot")
                        if plot and show_plot and " ".join(plot.split()) == " ".join(show_plot.split()):
                            values.pop("plot", None)
        if kind == "episode":
            # A show-level candidate can safely provide only the show title.
            if candidate.title:
                values.setdefault("showtitle", candidate.title)
            return values
        mapping = {"title": "title", "originaltitle": "original_title", "year": "year",
                   "premiered": "release_date", "runtime": "runtime", "plot": "overview",
                   "tagline": "tagline", "rating": "vote_average", "votes": "vote_count",
                   "mpaa": "content_rating"}
        for dest, attr in mapping.items():
            value = getattr(candidate, attr, None)
            if not NfoDocument.valid_value(dest, values.get(dest)) and NfoDocument.valid_value(dest, value):
                values[dest] = str(value)
        if kind == "tvshow":
            values.setdefault("showtitle", candidate.title)
        return values

    def enrich(self, kind: str, identity: dict[str, Any], missing_fields: list[str]):
        """Keep the existing plugin tuple contract for callers using enrich()."""
        result = self.enrich_fields(kind, identity, missing_fields)
        return result.updates, result.tmdb_id

"""Resolve TMDB group numbering without assuming a fixed season offset."""
from collections import defaultdict


def label(pair):
    return 'S%02dE%02d' % pair


def episode_map(default, group):
    ids, names = defaultdict(list), defaultdict(list)

    def title_date(ep):
        name = (getattr(ep, 'name', '') or '').strip().casefold()
        return (name, ep.air_date) if name and ep.air_date else None

    for number, ep in default.items():
        if getattr(ep, 'id', None):
            ids[ep.id].append(number)
        if title_date(ep):
            names[title_date(ep)].append(number)
    mapping = {}
    for number, ep in group.items():
        eid = getattr(ep, 'id', None)
        hits = ids.get(eid)
        if hits is None:
            hits = names.get(title_date(ep), [])
            if eid and any(getattr(default[n], 'id', None) for n in hits):
                return None
        if len(hits) != 1:
            return None
        mapping[number] = hits[0]
    return mapping if len(set(mapping.values())) == len(mapping) else None


def resolve_group(chain, media, tmdbid, default, present):
    matches = []
    for group in getattr(media, 'episode_groups', []) or []:
        gid = group.get('id')
        if not gid:
            continue
        seasons = chain.tmdb_group_seasons(gid)
        if not seasons:
            raise ValueError('无法核对 TMDB 剧集组，请稍后重试')
        counts = {s.season_number: s.episode_count for s in seasons if s.season_number and s.season_number > 0}
        if any(n > (counts.get(s) or 0) for s, n in present - default.keys()):
            continue
        grouped = {}
        for season, count in counts.items():
            rows = chain.tmdb_episodes(tmdbid=tmdbid, season=season, episode_group=gid)
            block = {(season, e.episode_number): e for e in rows or [] if e and e.episode_number and e.episode_number > 0}
            if not block or len(block) != count:
                raise ValueError('剧集组目录不完整，已暂停订阅和整理')
            grouped.update(block)
        mapping = episode_map(default, grouped)
        if not mapping:
            raise ValueError('剧集组与默认目录不能唯一对应，需人工核对')
        reverse = {v: k for k, v in mapping.items()}
        inventory, changes = set(), []
        for key in sorted(present):
            if key in mapping:
                original = key
                if key in reverse and reverse[key] != key:
                    raise ValueError('两种编号在库内重叠，需人工核对')
            elif key in reverse:
                original = reverse[key]  # 已对齐的文件
            else:
                break
            if original in inventory:
                raise ValueError('同一集同时存在两种编号，需人工核对')
            inventory.add(original)
            if key in mapping and key != mapping[key]:
                changes.append({'old': label(key), 'new': label(mapping[key]), 'season': mapping[key][0], 'episode': mapping[key][1]})
        else:
            matches.append((gid, grouped, inventory, changes, set(mapping.values())))
    if len(matches) != 1:
        raise ValueError('未找到唯一匹配的 TMDB 剧集组，已暂停订阅和整理')
    return matches[0]

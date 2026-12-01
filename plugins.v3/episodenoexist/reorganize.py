"""One-file reorganization through the host. Never accept paths from the client."""
from pathlib import Path, PureWindowsPath
import re

from app.chain.storage import StorageChain
from app.chain.transfer import TransferChain
from app.schemas.transfer import EpisodeFormat
from app.schemas.types import MediaSource, MediaType
from app.sdk.queries import list_transfer_history


def _within(path, root):
    return (path.is_absolute() and root.is_absolute() and root != root.parent and
            path.resolve() == path and root.resolve() == root and root in path.parents)


def _check_strm(path, target):
    if path.suffix.lower() != '.strm' or path.parent == target.parent:
        return
    try:
        with path.open('rb') as stream:
            data = stream.read(16385)
        link = data.decode('utf-8-sig').strip()
        if (len(data) <= 16384 and len(link.splitlines()) == 1 and
                (re.match(r'^\w+://', link) or Path(link).is_absolute() or PureWindowsPath(link).is_absolute())):
            return
    except (OSError, UnicodeError):
        pass
    raise ValueError('STRM 引用不能确认是绝对地址，跨目录移动可能失效')


def prepare(info, change):
    season, episode = change['old'].split('E')
    histories = list_transfer_history(filters=dict(media_source=MediaSource.TMDB, media_id=info['media_id'],
        media_types=[MediaType.TV], seasons=season, episodes='E' + episode, status=True), page={'count': 2})
    if histories.total != 1 or len(histories.items) != 1:
        raise ValueError('整理历史缺失或有多个版本，请通过宿主整理历史人工核对')
    row = histories.items[0]
    snap = row.dest_fileitem or {}
    path = Path(row.dest or '')
    if not path.is_absolute() or snap.get('type') != 'file' or snap.get('path') != str(path):
        raise ValueError('整理历史没有可验证的入库文件')
    if row.dest_storage != 'local':
        raise ValueError('网盘文件的外部 STRM 引用无法验证，请通过宿主整理历史处理')
    root = Path(info.get('path') or '')
    if not _within(path, root) or path.is_symlink():
        raise ValueError('历史目标与媒体库目录不一致，请先核对路径映射')
    source = str(row.src or '')
    if not row.src_storage or (row.src_storage == 'local' and
            (not Path(source).is_absolute() or Path(source).resolve() == path.resolve())):
        raise ValueError('不能区分下载来源和入库文件，请核对整理历史')
    storage = StorageChain()
    file = storage.get_file_item_strict('local', path)
    if not file or file.type != 'file' or file.path != str(path) or file.storage != 'local':
        raise ValueError('上次入库的文件不存在或已改变')
    if not snap.get('size') or snap['size'] != file.size or (snap.get('fileid') and snap['fileid'] != file.fileid):
        raise ValueError('文件身份或大小与历史不符')
    if not re.search(r'(?<![a-z0-9])' + change['old'] + r'(?!\d)', path.stem, flags=re.I):
        raise ValueError('当前文件名与库内季集不符')
    args = dict(fileitem=file, media_source=MediaSource.TMDB, media_id=info['media_id'], mtype=MediaType.TV,
                season=change['season'], epformat=EpisodeFormat(detail=str(change['episode'])),
                target_storage='local', target_path=root.parent, library_type_folder=False, library_category_folder=False,
                transfer_type='move', force=False, background=False, sync_extra_files=False, scrape=True)
    ok, result = TransferChain().manual_transfer(**args, preview=True)
    items = result.get('items') if isinstance(result, dict) else []
    if not ok or not items or len(items) != 1:
        raise ValueError('宿主未返回唯一可执行预览')
    item = items[0]
    target = Path(item.get('target') or '')
    if (not item.get('success') or item.get('overwrite_skipped') or item.get('source') != str(path)
            or item.get('season') != change['season'] or item.get('episode') != change['episode']
            or item.get('episode_end') not in (None, change['episode']) or not target.is_absolute()
            or not _within(target, root) or target == path or target.is_symlink()
            or (row.src_storage == 'local' and target == Path(source).resolve())
            or target.suffix.lower() != path.suffix.lower()
            or storage.get_file_item_strict('local', target) is not None):
        raise ValueError('目标已存在、越界或宿主预览与预期季集不符')
    _check_strm(path, target)
    display_source = source if row.src_storage == 'local' and not any(x in source for x in ('://', '?')) else '远程地址已隐藏'
    return args, dict(history_id=row.id, src=display_source, current=str(path), target=str(target), size=file.size,
                      file_id=file.fileid, modified=getattr(file, 'modify_time', None))


def submit(args, plan):
    ok, report = TransferChain().manual_transfer(**args, preview=False, report_results=True)
    items = report.get('items') if isinstance(report, dict) else []
    if (ok and items and len(items) == 1 and items[0].get('state') == 'completed'
            and items[0].get('source') == plan['current'] and items[0].get('target') == plan['target']):
        return '已整理'
    return '请核对宿主回执'

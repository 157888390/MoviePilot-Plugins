"""MoviePilot native detail page. All actions refresh the page via PageRender."""
from urllib.parse import urlencode


def node(component, text=None, children=None, **props):
    result = {'component': component, 'props': props}
    if text is not None:
        result['text'] = text
    if children is not None:
        result['content'] = children
    return result


def button(text, icon, action, **params):
    result = node('VBtn', text, size='small', variant='tonal', prependIcon=icon)
    result['events'] = {'click': {'method': 'post', 'api': 'plugin/EpisodeNoExist/' + action, 'params': params}}
    return result


def render_page(details, mode, domain):
    base = (domain or '').rstrip('/') + '/#/'
    records = sorted(details.items(), key=lambda x: x[1].get('last_update_full', ''), reverse=True)
    def pending(record):
        return sum(c['old'] not in record.get('journal', {}) for c in (record.get('tv_no_exist_info') or {}).get('alignment', [])) if not record.get('ignored') else 0
    count = sum(bool(pending(r)) for _, r in records)
    metrics = [(f'{len(records)} 部已检查', 'secondary'),
               (f'{sum(r.get("exist_status") == "存在缺失" for _, r in records)} 部存在缺失', 'warning'),
               (f'{count} 部待对齐', 'primary')]
    result = [node('h3', '缺集与编号核对', **{'class': 'text-h6'}),
              node('div', children=[node('VChip', text, color=color, size='small', variant='tonal') for text, color in metrics],
                   **{'class': 'd-flex flex-wrap ga-2 mt-2 mb-4'})]
    if mode == '最新6条记录':
        records = records[:6]
    elif mode == '待对齐':
        records = [(k, r) for k, r in records if pending(r)]
    elif mode == '已有季缺失':
        records = [(k, r) for k, r in records if r.get('exist_status') == '存在缺失' and any(not s.get('whole_season') for s in (r.get('tv_no_exist_info') or {}).get('season_episode_no_exist_info', {}).values())]
    elif mode != '所有记录':
        records = [(k, r) for k, r in records if r.get('exist_status') == ('获取失败' if mode == '失败记录' else mode)]
    panels = []
    for key, record in records:
        info = record.get('tv_no_exist_info') or {}
        status = record.get('exist_status') or '未知'
        changes = info.get('alignment', [])
        title = info.get('title') or '未知剧集'
        missing = info.get('season_episode_no_exist_info') or {}
        actions = []
        if info.get('tmdbid'):
            actions.append(node('VBtn', '媒体详情', href=base+'media?'+urlencode(dict(media_source='themoviedb', media_id=info['tmdbid'], type_name='电视剧')), variant='text', size='small'))
        actions.append(node('VBtn', '整理历史', href=base+'history?'+urlencode(dict(search=title, grouped='false')), variant='text', size='small'))
        if status == '存在缺失' and info.get('numbering_checked'):
            actions.append(button('订阅缺失', 'mdi-rss', 'add_subscribe_history', key=key))
        if status in ('已加订阅', '存在缺失'):
            actions.append(button('标记存在', 'mdi-check', 'set_all_exist_history', key=key))
        actions.append(button('删除记录', 'mdi-delete-outline', 'delete_history', key=key))
        body = [node('div', record.get('last_update_full', ''), **{'class': 'text-caption'}),
                node('div', children=actions, **{'class': 'd-flex flex-wrap ga-2 my-2'})]
        for s in missing.values():
            body.append(node('div', f"第 {s['season']} 季缺集：" + '、'.join(map(str, s['episode_no_exist']))))
        if status == '存在缺失' and not info.get('numbering_checked'):
            body.append(node('VAlert', '旧记录尚未核对编号，请先重新扫描', type='info', variant='tonal', density='compact'))
        for error in (record.get('error'), record.get('alignment_error')):
            if error:
                body.append(node('VAlert', error, type='warning', variant='tonal', density='compact'))
        preview = record.get('preview', {})
        for change in changes:
            old = change['old']
            state = record.get('journal', {}).get(old)
            line = [node('strong', old+' → '+change['new'])]
            if state:
                line.append(node('span', state))
            elif not record.get('ignored'):
                line.append(button('预览整理', 'mdi-file-find-outline', 'preview_alignment', key=key, old=old))
            body.append(node('div', children=line, **{'class': 'd-flex align-center justify-space-between flex-wrap ga-2 py-1'}))
            if preview.get('old') == old:
                plan = preview['plan']
                for name, field in [('下载来源', 'src'), ('当前入库文件', 'current'), ('整理后', 'target')]:
                    path = str(plan.get(field) or '未知')
                    body.append(node('div', name+'：'+('远程地址已隐藏' if '://' in path or '?' in path else path), style='overflow-wrap:anywhere'))
                body.append(button('确认移动这一集', 'mdi-file-move-outline', 'confirm_alignment', key=key, old=old, token=preview['token']))
        heading = [node('strong', title, style='overflow-wrap:anywhere'),
                   node('VChip', status, size='x-small', color={'存在缺失':'warning', '获取失败':'error', '全部存在':'success'}.get(status,'secondary'))]
        if pending(record):
            heading.append(node('span', f'{pending(record)} 集待对齐', **{'class':'text-caption'}))
        panels.append(node('VExpansionPanel', value=key, children=[node('VExpansionPanelTitle', children=[
            node('div', children=heading, **{'class':'d-flex align-center flex-wrap ga-2'})]), node('VExpansionPanelText', children=body)]))
    opened = next((k for k, r in records if r.get('preview') or r.get('alignment_error')), None)
    result.append(node('VExpansionPanels', children=panels, **({'modelValue': opened} if opened else {})) if panels
                  else node('VAlert', '当前筛选没有检查记录', variant='tonal', density='compact'))
    return result

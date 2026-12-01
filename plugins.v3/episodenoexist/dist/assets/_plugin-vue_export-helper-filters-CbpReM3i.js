const ALL = '所有记录', LATEST = '最新6条记录', MISSING = '存在缺失', ALIGN = '待对齐';
const modes = [ALL, MISSING, ALIGN, '已有季缺失', '全部存在', '已加订阅', '失败记录', LATEST];
const pending = r => r.ignored ? 0 : r.changes.filter(c => !c.state).length;
function selectRecords(rows, mode, query = '') {
  const term = (query || '').trim().toLowerCase();
  const found = rows.filter(r => {
    if (term && !r.title.toLowerCase().includes(term) && String(r.tmdbid || '') !== term) return false
    if (mode === ALIGN) return pending(r) > 0
    if (mode === '已有季缺失') return r.status === MISSING && r.missing.some(s => !s.whole_season)
    if (mode === ALL || mode === LATEST) return true
    return r.status === (mode === '失败记录' ? '获取失败' : mode)
  });
  return mode === LATEST ? found.slice(0, 6) : found
}

export { ALL as A, LATEST as L, MISSING as M, ALIGN as a, modes as m, pending as p, selectRecords as s };

import test from 'node:test'
import assert from 'node:assert/strict'
import { ALL, LATEST, MISSING, ALIGN, selectRecords } from '../plugins.v3/episodenoexist/src/filters.js'

const records = Array.from({length:72}, (_, i) => ({ title:`Show ${i}`, tmdbid:9000+i,
  status:i >= 60 ? MISSING : '全部存在', missing:[{whole_season:i===60}],
  ignored:i===68, changes:i>=68 ? [{state:i===69?'done':null}] : [] }))

test('快捷筛选使用全部记录，不受默认六条限制', () => {
  assert.equal(selectRecords(records,LATEST).length,6)
  assert.equal(selectRecords(records,ALL).length,72)
  assert.equal(selectRecords(records,MISSING).length,12)
  assert.equal(selectRecords(records,'已有季缺失').length,11)
  assert.deepEqual(selectRecords(records,ALIGN),records.slice(70))
})

test('搜索可叠加状态，精确匹配 TMDB ID，先匹配剧名再截取六条', () => {
  assert.deepEqual(selectRecords(records,ALIGN,' sHOw 71 '),[records[71]])
  assert.deepEqual(selectRecords(records,LATEST,'9070'),[records[70]])
  assert.deepEqual(selectRecords(records,ALIGN,'907'),[])
  assert.deepEqual(selectRecords(records,MISSING,'show 1'),[])
})

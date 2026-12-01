<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ALL, ALIGN, MISSING, modes, pending, selectRecords } from '../filters.js'

const props = defineProps({ api: [Object, Function], pluginId: { type: String, default: 'EpisodeNoExist' }, show_switch: Boolean })
const emit = defineEmits(['switch', 'close'])
const rows = ref([]), mode = ref(ALL), query = ref(''), page = ref(1), expanded = ref(null)
const busy = ref(false), loaded = ref(false), notice = ref(''), error = ref(''), preview = ref(null)
const metrics = computed(() => [[ALL, '已检查', rows.value.length], [MISSING, MISSING, selectRecords(rows.value,MISSING).length], [ALIGN, ALIGN, selectRecords(rows.value,ALIGN).length]])
const found = computed(() => selectRecords(rows.value, mode.value, query.value))
const pages = computed(() => Math.max(1, Math.ceil(found.value.length / 12)))
const visible = computed(() => found.value.slice((page.value-1)*12, page.value*12))
watch([mode, query], () => { page.value = 1 })
watch(pages, n => { page.value = Math.min(page.value, n) })
async function request(method, path, payload) {
  const res = await props.api[method](`plugin/${props.pluginId}/${path}`, payload)
  const body = typeof res?.success === 'boolean' ? res : res?.data
  if (!body?.success) throw new Error(body?.message || '请求未成功')
  return body
}
async function load() {
  const {data} = await request('get','records')
  if (!Array.isArray(data?.records)) throw new Error('未能读取检查记录')
  rows.value = data.records
  if (!loaded.value && modes.includes(data.default_filter)) mode.value = data.default_filter
  loaded.value = true
}
async function refresh() {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { await load() } catch(e) { error.value = e.message } finally { busy.value = false }
}
async function act(action, row, extra = {}) {
  if (busy.value) return
  if (action === 'delete_history' && !window.confirm(`删除《${row.title}》的检查记录？`)) return
  busy.value = true; error.value = ''; notice.value = ''
  try {
    const result = await request('post', action, {key:row.key, ...extra})
    if (action === 'preview_alignment') preview.value = {...result.data, key:row.key, old:extra.old}
    else preview.value = null
    notice.value = result.message; await load()
  } catch (e) { error.value = e.message; preview.value = null } finally { busy.value = false }
}
function href(path, params) { return '#/'+path+'?'+new URLSearchParams(params) }
onMounted(refresh)
</script>
<template>
  <section class="pa-4">
    <header class="d-flex align-center flex-wrap ga-1 mb-3"><h2 class="text-h6 flex-grow-1">缺集与编号核对</h2>
      <v-btn icon="mdi-refresh" title="刷新记录" aria-label="刷新记录" size="small" variant="text" :disabled="busy" @click="refresh" />
      <v-btn v-if="show_switch" icon="mdi-cog-outline" title="设置" aria-label="设置" size="small" variant="text" @click="emit('switch')" />
      <v-btn icon="mdi-close" title="关闭" aria-label="关闭" size="small" variant="text" @click="emit('close')" /></header>
    <div class="d-flex flex-wrap ga-2 mb-4" aria-label="快捷筛选">
      <v-btn v-for="[value,label,count] in metrics" :key="value" :variant="mode===value?'flat':'outlined'" :color="mode===value?'primary':undefined" :aria-pressed="mode===value" size="small" @click="mode=value">{{ label }} · {{ count }}</v-btn>
    </div>
    <div class="eno-filters"><v-text-field v-model="query" label="搜索剧名或 TMDB ID" prepend-inner-icon="mdi-magnify" clearable hide-details density="compact" variant="outlined" />
      <v-select v-model="mode" :items="modes" label="记录筛选" hide-details density="compact" variant="outlined" /></div>
    <v-progress-linear v-if="busy" indeterminate class="mt-2" />
    <v-alert v-if="error" type="error" density="compact" class="mt-2">{{ error }}</v-alert>
    <v-alert v-else-if="notice" type="info" density="compact" class="mt-2">{{ notice }}</v-alert>
    <div v-if="loaded" class="mt-3 mb-2 text-caption">{{ mode }} · {{ found.length }} 部</div>
    <div v-if="loaded && !found.length" class="py-5">没有匹配的剧集 <v-btn variant="text" size="small" @click="query=''; mode=ALL">清除筛选</v-btn></div>
    <v-expansion-panels v-model="expanded" variant="accordion">
      <v-expansion-panel v-for="r in visible" :key="r.key" :value="r.key">
        <v-expansion-panel-title><div class="d-flex flex-wrap align-center ga-2"><strong>{{ r.title }}</strong><v-chip size="x-small" :color="r.status===MISSING?'warning':r.status==='获取失败'?'error':undefined">{{ r.status }}</v-chip><span v-if="pending(r)" class="text-caption">{{ pending(r) }} 集待对齐</span></div></v-expansion-panel-title>
        <v-expansion-panel-text><small>{{ r.updated }}</small>
          <div class="d-flex flex-wrap ga-1 my-2">
            <v-btn v-if="r.tmdbid" :href="href('media',{media_source:'themoviedb',media_id:r.tmdbid,type_name:'电视剧'})" variant="text" size="small">媒体详情</v-btn>
            <v-btn :href="href('history',{search:r.title,grouped:'false'})" variant="text" size="small">整理历史</v-btn>
            <v-btn v-if="r.status===MISSING && r.checked" :disabled="busy" size="small" @click="act('add_subscribe_history',r)">订阅缺失</v-btn>
            <v-btn v-if="[MISSING,'已加订阅'].includes(r.status)" :disabled="busy" size="small" @click="act('set_all_exist_history',r)">标记存在</v-btn>
            <v-btn size="small" variant="text" :disabled="busy" @click="act('delete_history',r)">删除记录</v-btn></div>
          <p v-if="r.status===MISSING && !r.checked">旧记录尚未核对编号，请先重新扫描。</p><p v-if="r.error">{{ r.error }}</p>
          <p v-for="s in r.missing" :key="s.season">第 {{ s.season }} 季缺集：{{ (s.episode_no_exist || []).join('、') }}</p>
          <div v-for="c in r.changes" :key="c.old" class="py-1"><div class="d-flex align-center flex-wrap ga-2"><strong>{{ c.old }} → {{ c.new }}</strong><span v-if="c.state">{{ c.state }}</span>
            <v-btn v-else-if="!r.ignored" size="small" variant="tonal" :disabled="busy" @click="act('preview_alignment',r,{old:c.old})">预览整理</v-btn></div>
            <div v-if="!c.state && preview?.key===r.key && preview.old===c.old" class="eno-paths mt-2">
              <div v-for="[field,label] in [['src','下载来源'],['current','当前入库文件'],['target','整理后']]" :key="field">{{ label }}：{{ preview.paths[field] }}</div>
              <v-btn size="small" color="primary" :disabled="busy" @click="act('confirm_alignment',r,{old:c.old,token:preview.token})">确认移动这一集</v-btn></div></div>
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>
    <v-pagination v-if="pages>1" v-model="page" :length="pages" :total-visible="4" density="compact" class="mt-3" />
  </section>
</template>
<style scoped>
.eno-filters{display:grid;grid-template-columns:minmax(0,1fr) minmax(10rem,14rem);gap:12px}.eno-paths,strong{overflow-wrap:anywhere}@media(max-width:540px){.eno-filters{grid-template-columns:minmax(0,1fr)}}
</style>

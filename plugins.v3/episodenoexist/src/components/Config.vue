<script setup>
import { ref, watch } from 'vue'
import { LATEST, modes } from '../filters.js'
const props = defineProps({ initialConfig: Object })
const emit = defineEmits(['save','close','switch'])
const defaults = { enabled:false, onlyonce:false, clear:false, only_season_exist:true, cron:'0 */12 * * *',
  history_type:LATEST, no_exist_action:'仅检查记录', whitelist_librarys:'', whitelist_media_servers:'', save_path_replaces:'' }
const config = ref({})
watch(() => props.initialConfig, value => { config.value = {...defaults, ...value} }, { immediate:true })
function save() {
  if (config.value.clear && !window.confirm('清空所有检查记录？')) return
  emit('save',{...config.value})
}
</script>
<template>
  <section class="pa-4"><header class="d-flex align-center mb-3"><h2 class="text-h6 flex-grow-1">缺失集数订阅设置</h2><v-btn icon="mdi-close" title="关闭" aria-label="关闭" size="small" variant="text" @click="emit('close')" /></header>
    <div class="d-flex flex-wrap ga-3"><v-switch v-model="config.enabled" label="启用插件" hide-details density="compact" /><v-switch v-model="config.only_season_exist" label="仅检查已有季缺失" hide-details density="compact" /></div>
    <v-select v-model="config.history_type" :items="modes" label="打开详情页时的筛选" class="mt-3" />
    <v-select v-model="config.no_exist_action" :items="['仅检查记录','添加到订阅','标记为存在']" label="缺集处理方式" />
    <v-text-field v-model="config.cron" label="扫描周期（五段 Cron）" />
    <v-text-field v-model="config.whitelist_media_servers" label="媒体服务器白名单（英文逗号分隔）" />
    <v-text-field v-model="config.whitelist_librarys" label="媒体库白名单（英文逗号分隔）" />
    <v-textarea v-model="config.save_path_replaces" label="下载路径替换" placeholder="/media/library => /downloads" rows="2" />
    <div class="d-flex flex-wrap ga-3"><v-checkbox v-model="config.onlyonce" label="立即运行一次" hide-details /><v-checkbox v-model="config.clear" label="清空检查记录" hide-details /></div>
    <footer class="d-flex justify-end ga-2 mt-3"><v-btn variant="text" @click="emit('switch')">查看记录</v-btn><v-btn color="primary" @click="save">保存</v-btn></footer>
  </section>
</template>

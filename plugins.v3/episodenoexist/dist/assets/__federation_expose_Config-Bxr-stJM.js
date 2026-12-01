import { importShared } from './__federation_fn_import-JrT3xvdd.js';
import { L as LATEST, m as modes } from './_plugin-vue_export-helper-filters-CbpReM3i.js';

const {createElementVNode:_createElementVNode,resolveComponent:_resolveComponent,createVNode:_createVNode,unref:_unref,createTextVNode:_createTextVNode,withCtx:_withCtx,openBlock:_openBlock,createElementBlock:_createElementBlock} = await importShared('vue');


const _hoisted_1 = { class: "pa-4" };
const _hoisted_2 = { class: "d-flex align-center mb-3" };
const _hoisted_3 = { class: "d-flex flex-wrap ga-3" };
const _hoisted_4 = { class: "d-flex flex-wrap ga-3" };
const _hoisted_5 = { class: "d-flex justify-end ga-2 mt-3" };

const {ref,watch} = await importShared('vue');

const _sfc_main = {
  __name: 'Config',
  props: { initialConfig: Object },
  emits: ['save','close','switch'],
  setup(__props, { emit: __emit }) {

const props = __props;
const emit = __emit;
const defaults = { enabled:false, onlyonce:false, clear:false, only_season_exist:true, cron:'0 */12 * * *',
  history_type:LATEST, no_exist_action:'仅检查记录', whitelist_librarys:'', whitelist_media_servers:'', save_path_replaces:'' };
const config = ref({});
watch(() => props.initialConfig, value => { config.value = {...defaults, ...value}; }, { immediate:true });
function save() {
  if (config.value.clear && !window.confirm('清空所有检查记录？')) return
  emit('save',{...config.value});
}

return (_ctx, _cache) => {
  const _component_v_btn = _resolveComponent("v-btn");
  const _component_v_switch = _resolveComponent("v-switch");
  const _component_v_select = _resolveComponent("v-select");
  const _component_v_text_field = _resolveComponent("v-text-field");
  const _component_v_textarea = _resolveComponent("v-textarea");
  const _component_v_checkbox = _resolveComponent("v-checkbox");

  return (_openBlock(), _createElementBlock("section", _hoisted_1, [
    _createElementVNode("header", _hoisted_2, [
      _cache[12] || (_cache[12] = _createElementVNode("h2", { class: "text-h6 flex-grow-1" }, "缺失集数订阅设置", -1)),
      _createVNode(_component_v_btn, {
        icon: "mdi-close",
        title: "关闭",
        "aria-label": "关闭",
        size: "small",
        variant: "text",
        onClick: _cache[0] || (_cache[0] = $event => (emit('close')))
      })
    ]),
    _createElementVNode("div", _hoisted_3, [
      _createVNode(_component_v_switch, {
        modelValue: config.value.enabled,
        "onUpdate:modelValue": _cache[1] || (_cache[1] = $event => ((config.value.enabled) = $event)),
        label: "启用插件",
        "hide-details": "",
        density: "compact"
      }, null, 8, ["modelValue"]),
      _createVNode(_component_v_switch, {
        modelValue: config.value.only_season_exist,
        "onUpdate:modelValue": _cache[2] || (_cache[2] = $event => ((config.value.only_season_exist) = $event)),
        label: "仅检查已有季缺失",
        "hide-details": "",
        density: "compact"
      }, null, 8, ["modelValue"])
    ]),
    _createVNode(_component_v_select, {
      modelValue: config.value.history_type,
      "onUpdate:modelValue": _cache[3] || (_cache[3] = $event => ((config.value.history_type) = $event)),
      items: _unref(modes),
      label: "打开详情页时的筛选",
      class: "mt-3"
    }, null, 8, ["modelValue", "items"]),
    _createVNode(_component_v_select, {
      modelValue: config.value.no_exist_action,
      "onUpdate:modelValue": _cache[4] || (_cache[4] = $event => ((config.value.no_exist_action) = $event)),
      items: ['仅检查记录','添加到订阅','标记为存在'],
      label: "缺集处理方式"
    }, null, 8, ["modelValue"]),
    _createVNode(_component_v_text_field, {
      modelValue: config.value.cron,
      "onUpdate:modelValue": _cache[5] || (_cache[5] = $event => ((config.value.cron) = $event)),
      label: "扫描周期（五段 Cron）"
    }, null, 8, ["modelValue"]),
    _createVNode(_component_v_text_field, {
      modelValue: config.value.whitelist_media_servers,
      "onUpdate:modelValue": _cache[6] || (_cache[6] = $event => ((config.value.whitelist_media_servers) = $event)),
      label: "媒体服务器白名单（英文逗号分隔）"
    }, null, 8, ["modelValue"]),
    _createVNode(_component_v_text_field, {
      modelValue: config.value.whitelist_librarys,
      "onUpdate:modelValue": _cache[7] || (_cache[7] = $event => ((config.value.whitelist_librarys) = $event)),
      label: "媒体库白名单（英文逗号分隔）"
    }, null, 8, ["modelValue"]),
    _createVNode(_component_v_textarea, {
      modelValue: config.value.save_path_replaces,
      "onUpdate:modelValue": _cache[8] || (_cache[8] = $event => ((config.value.save_path_replaces) = $event)),
      label: "下载路径替换",
      placeholder: "/media/library => /downloads",
      rows: "2"
    }, null, 8, ["modelValue"]),
    _createElementVNode("div", _hoisted_4, [
      _createVNode(_component_v_checkbox, {
        modelValue: config.value.onlyonce,
        "onUpdate:modelValue": _cache[9] || (_cache[9] = $event => ((config.value.onlyonce) = $event)),
        label: "立即运行一次",
        "hide-details": ""
      }, null, 8, ["modelValue"]),
      _createVNode(_component_v_checkbox, {
        modelValue: config.value.clear,
        "onUpdate:modelValue": _cache[10] || (_cache[10] = $event => ((config.value.clear) = $event)),
        label: "清空检查记录",
        "hide-details": ""
      }, null, 8, ["modelValue"])
    ]),
    _createElementVNode("footer", _hoisted_5, [
      _createVNode(_component_v_btn, {
        variant: "text",
        onClick: _cache[11] || (_cache[11] = $event => (emit('switch')))
      }, {
        default: _withCtx(() => [...(_cache[13] || (_cache[13] = [
          _createTextVNode("查看记录", -1)
        ]))]),
        _: 1
      }),
      _createVNode(_component_v_btn, {
        color: "primary",
        onClick: save
      }, {
        default: _withCtx(() => [...(_cache[14] || (_cache[14] = [
          _createTextVNode("保存", -1)
        ]))]),
        _: 1
      })
    ])
  ]))
}
}

};

export { _sfc_main as default };

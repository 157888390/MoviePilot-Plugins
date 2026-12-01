import { importShared } from './__federation_fn_import-JrT3xvdd.js';
import { A as ALL, M as MISSING, a as ALIGN, s as selectRecords, m as modes, p as pending } from './_plugin-vue_export-helper-filters-CbpReM3i.js';

const _export_sfc = (sfc, props) => {
  const target = sfc.__vccOpts || sfc;
  for (const [key, val] of props) {
    target[key] = val;
  }
  return target;
};

const {createElementVNode:_createElementVNode,resolveComponent:_resolveComponent,createVNode:_createVNode,openBlock:_openBlock,createBlock:_createBlock,createCommentVNode:_createCommentVNode,renderList:_renderList,Fragment:_Fragment,createElementBlock:_createElementBlock,toDisplayString:_toDisplayString,createTextVNode:_createTextVNode,withCtx:_withCtx,unref:_unref} = await importShared('vue');


const _hoisted_1 = { class: "pa-4" };
const _hoisted_2 = { class: "d-flex align-center flex-wrap ga-1 mb-3" };
const _hoisted_3 = {
  class: "d-flex flex-wrap ga-2 mb-4",
  "aria-label": "快捷筛选"
};
const _hoisted_4 = { class: "eno-filters" };
const _hoisted_5 = {
  key: 3,
  class: "mt-3 mb-2 text-caption"
};
const _hoisted_6 = {
  key: 4,
  class: "py-5"
};
const _hoisted_7 = { class: "d-flex flex-wrap align-center ga-2" };
const _hoisted_8 = {
  key: 0,
  class: "text-caption"
};
const _hoisted_9 = { class: "d-flex flex-wrap ga-1 my-2" };
const _hoisted_10 = { key: 0 };
const _hoisted_11 = { key: 1 };
const _hoisted_12 = { class: "d-flex align-center flex-wrap ga-2" };
const _hoisted_13 = { key: 0 };
const _hoisted_14 = {
  key: 0,
  class: "eno-paths mt-2"
};

const {computed,onMounted,ref,watch} = await importShared('vue');


const _sfc_main = {
  __name: 'Page',
  props: { api: [Object, Function], pluginId: { type: String, default: 'EpisodeNoExist' }, show_switch: Boolean },
  emits: ['switch', 'close'],
  setup(__props, { emit: __emit }) {

const props = __props;
const emit = __emit;
const rows = ref([]), mode = ref(ALL), query = ref(''), page = ref(1), expanded = ref(null);
const busy = ref(false), loaded = ref(false), notice = ref(''), error = ref(''), preview = ref(null);
const metrics = computed(() => [[ALL, '已检查', rows.value.length], [MISSING, MISSING, selectRecords(rows.value,MISSING).length], [ALIGN, ALIGN, selectRecords(rows.value,ALIGN).length]]);
const found = computed(() => selectRecords(rows.value, mode.value, query.value));
const pages = computed(() => Math.max(1, Math.ceil(found.value.length / 12)));
const visible = computed(() => found.value.slice((page.value-1)*12, page.value*12));
watch([mode, query], () => { page.value = 1; });
watch(pages, n => { page.value = Math.min(page.value, n); });
async function request(method, path, payload) {
  const res = await props.api[method](`plugin/${props.pluginId}/${path}`, payload);
  const body = typeof res?.success === 'boolean' ? res : res?.data;
  if (!body?.success) throw new Error(body?.message || '请求未成功')
  return body
}
async function load() {
  const {data} = await request('get','records');
  if (!Array.isArray(data?.records)) throw new Error('未能读取检查记录')
  rows.value = data.records;
  if (!loaded.value && modes.includes(data.default_filter)) mode.value = data.default_filter;
  loaded.value = true;
}
async function refresh() {
  if (busy.value) return
  busy.value = true; error.value = '';
  try { await load(); } catch(e) { error.value = e.message; } finally { busy.value = false; }
}
async function act(action, row, extra = {}) {
  if (busy.value) return
  if (action === 'delete_history' && !window.confirm(`删除《${row.title}》的检查记录？`)) return
  busy.value = true; error.value = ''; notice.value = '';
  try {
    const result = await request('post', action, {key:row.key, ...extra});
    if (action === 'preview_alignment') preview.value = {...result.data, key:row.key, old:extra.old};
    else preview.value = null;
    notice.value = result.message; await load();
  } catch (e) { error.value = e.message; preview.value = null; } finally { busy.value = false; }
}
function href(path, params) { return '#/'+path+'?'+new URLSearchParams(params) }
onMounted(refresh);

return (_ctx, _cache) => {
  const _component_v_btn = _resolveComponent("v-btn");
  const _component_v_text_field = _resolveComponent("v-text-field");
  const _component_v_select = _resolveComponent("v-select");
  const _component_v_progress_linear = _resolveComponent("v-progress-linear");
  const _component_v_alert = _resolveComponent("v-alert");
  const _component_v_chip = _resolveComponent("v-chip");
  const _component_v_expansion_panel_title = _resolveComponent("v-expansion-panel-title");
  const _component_v_expansion_panel_text = _resolveComponent("v-expansion-panel-text");
  const _component_v_expansion_panel = _resolveComponent("v-expansion-panel");
  const _component_v_expansion_panels = _resolveComponent("v-expansion-panels");
  const _component_v_pagination = _resolveComponent("v-pagination");

  return (_openBlock(), _createElementBlock("section", _hoisted_1, [
    _createElementVNode("header", _hoisted_2, [
      _cache[7] || (_cache[7] = _createElementVNode("h2", { class: "text-h6 flex-grow-1" }, "缺集与编号核对", -1)),
      _createVNode(_component_v_btn, {
        icon: "mdi-refresh",
        title: "刷新记录",
        "aria-label": "刷新记录",
        size: "small",
        variant: "text",
        disabled: busy.value,
        onClick: refresh
      }, null, 8, ["disabled"]),
      (__props.show_switch)
        ? (_openBlock(), _createBlock(_component_v_btn, {
            key: 0,
            icon: "mdi-cog-outline",
            title: "设置",
            "aria-label": "设置",
            size: "small",
            variant: "text",
            onClick: _cache[0] || (_cache[0] = $event => (emit('switch')))
          }))
        : _createCommentVNode("", true),
      _createVNode(_component_v_btn, {
        icon: "mdi-close",
        title: "关闭",
        "aria-label": "关闭",
        size: "small",
        variant: "text",
        onClick: _cache[1] || (_cache[1] = $event => (emit('close')))
      })
    ]),
    _createElementVNode("div", _hoisted_3, [
      (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(metrics.value, ([value,label,count]) => {
        return (_openBlock(), _createBlock(_component_v_btn, {
          key: value,
          variant: mode.value===value?'flat':'outlined',
          color: mode.value===value?'primary':undefined,
          "aria-pressed": mode.value===value,
          size: "small",
          onClick: $event => (mode.value=value)
        }, {
          default: _withCtx(() => [
            _createTextVNode(_toDisplayString(label) + " · " + _toDisplayString(count), 1)
          ]),
          _: 2
        }, 1032, ["variant", "color", "aria-pressed", "onClick"]))
      }), 128))
    ]),
    _createElementVNode("div", _hoisted_4, [
      _createVNode(_component_v_text_field, {
        modelValue: query.value,
        "onUpdate:modelValue": _cache[2] || (_cache[2] = $event => ((query).value = $event)),
        label: "搜索剧名或 TMDB ID",
        "prepend-inner-icon": "mdi-magnify",
        clearable: "",
        "hide-details": "",
        density: "compact",
        variant: "outlined"
      }, null, 8, ["modelValue"]),
      _createVNode(_component_v_select, {
        modelValue: mode.value,
        "onUpdate:modelValue": _cache[3] || (_cache[3] = $event => ((mode).value = $event)),
        items: _unref(modes),
        label: "记录筛选",
        "hide-details": "",
        density: "compact",
        variant: "outlined"
      }, null, 8, ["modelValue", "items"])
    ]),
    (busy.value)
      ? (_openBlock(), _createBlock(_component_v_progress_linear, {
          key: 0,
          indeterminate: "",
          class: "mt-2"
        }))
      : _createCommentVNode("", true),
    (error.value)
      ? (_openBlock(), _createBlock(_component_v_alert, {
          key: 1,
          type: "error",
          density: "compact",
          class: "mt-2"
        }, {
          default: _withCtx(() => [
            _createTextVNode(_toDisplayString(error.value), 1)
          ]),
          _: 1
        }))
      : (notice.value)
        ? (_openBlock(), _createBlock(_component_v_alert, {
            key: 2,
            type: "info",
            density: "compact",
            class: "mt-2"
          }, {
            default: _withCtx(() => [
              _createTextVNode(_toDisplayString(notice.value), 1)
            ]),
            _: 1
          }))
        : _createCommentVNode("", true),
    (loaded.value)
      ? (_openBlock(), _createElementBlock("div", _hoisted_5, _toDisplayString(mode.value) + " · " + _toDisplayString(found.value.length) + " 部", 1))
      : _createCommentVNode("", true),
    (loaded.value && !found.value.length)
      ? (_openBlock(), _createElementBlock("div", _hoisted_6, [
          _cache[9] || (_cache[9] = _createTextVNode("没有匹配的剧集 ", -1)),
          _createVNode(_component_v_btn, {
            variant: "text",
            size: "small",
            onClick: _cache[4] || (_cache[4] = $event => {query.value=''; mode.value=_unref(ALL);})
          }, {
            default: _withCtx(() => [...(_cache[8] || (_cache[8] = [
              _createTextVNode("清除筛选", -1)
            ]))]),
            _: 1
          })
        ]))
      : _createCommentVNode("", true),
    _createVNode(_component_v_expansion_panels, {
      modelValue: expanded.value,
      "onUpdate:modelValue": _cache[5] || (_cache[5] = $event => ((expanded).value = $event)),
      variant: "accordion"
    }, {
      default: _withCtx(() => [
        (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(visible.value, (r) => {
          return (_openBlock(), _createBlock(_component_v_expansion_panel, {
            key: r.key,
            value: r.key
          }, {
            default: _withCtx(() => [
              _createVNode(_component_v_expansion_panel_title, null, {
                default: _withCtx(() => [
                  _createElementVNode("div", _hoisted_7, [
                    _createElementVNode("strong", null, _toDisplayString(r.title), 1),
                    _createVNode(_component_v_chip, {
                      size: "x-small",
                      color: r.status===_unref(MISSING)?'warning':r.status==='获取失败'?'error':undefined
                    }, {
                      default: _withCtx(() => [
                        _createTextVNode(_toDisplayString(r.status), 1)
                      ]),
                      _: 2
                    }, 1032, ["color"]),
                    (_unref(pending)(r))
                      ? (_openBlock(), _createElementBlock("span", _hoisted_8, _toDisplayString(_unref(pending)(r)) + " 集待对齐", 1))
                      : _createCommentVNode("", true)
                  ])
                ]),
                _: 2
              }, 1024),
              _createVNode(_component_v_expansion_panel_text, null, {
                default: _withCtx(() => [
                  _createElementVNode("small", null, _toDisplayString(r.updated), 1),
                  _createElementVNode("div", _hoisted_9, [
                    (r.tmdbid)
                      ? (_openBlock(), _createBlock(_component_v_btn, {
                          key: 0,
                          href: href('media',{media_source:'themoviedb',media_id:r.tmdbid,type_name:'电视剧'}),
                          variant: "text",
                          size: "small"
                        }, {
                          default: _withCtx(() => [...(_cache[10] || (_cache[10] = [
                            _createTextVNode("媒体详情", -1)
                          ]))]),
                          _: 1
                        }, 8, ["href"]))
                      : _createCommentVNode("", true),
                    _createVNode(_component_v_btn, {
                      href: href('history',{search:r.title,grouped:'false'}),
                      variant: "text",
                      size: "small"
                    }, {
                      default: _withCtx(() => [...(_cache[11] || (_cache[11] = [
                        _createTextVNode("整理历史", -1)
                      ]))]),
                      _: 1
                    }, 8, ["href"]),
                    (r.status===_unref(MISSING) && r.checked)
                      ? (_openBlock(), _createBlock(_component_v_btn, {
                          key: 1,
                          disabled: busy.value,
                          size: "small",
                          onClick: $event => (act('add_subscribe_history',r))
                        }, {
                          default: _withCtx(() => [...(_cache[12] || (_cache[12] = [
                            _createTextVNode("订阅缺失", -1)
                          ]))]),
                          _: 1
                        }, 8, ["disabled", "onClick"]))
                      : _createCommentVNode("", true),
                    ([_unref(MISSING),'已加订阅'].includes(r.status))
                      ? (_openBlock(), _createBlock(_component_v_btn, {
                          key: 2,
                          disabled: busy.value,
                          size: "small",
                          onClick: $event => (act('set_all_exist_history',r))
                        }, {
                          default: _withCtx(() => [...(_cache[13] || (_cache[13] = [
                            _createTextVNode("标记存在", -1)
                          ]))]),
                          _: 1
                        }, 8, ["disabled", "onClick"]))
                      : _createCommentVNode("", true),
                    _createVNode(_component_v_btn, {
                      size: "small",
                      variant: "text",
                      disabled: busy.value,
                      onClick: $event => (act('delete_history',r))
                    }, {
                      default: _withCtx(() => [...(_cache[14] || (_cache[14] = [
                        _createTextVNode("删除记录", -1)
                      ]))]),
                      _: 1
                    }, 8, ["disabled", "onClick"])
                  ]),
                  (r.status===_unref(MISSING) && !r.checked)
                    ? (_openBlock(), _createElementBlock("p", _hoisted_10, "旧记录尚未核对编号，请先重新扫描。"))
                    : _createCommentVNode("", true),
                  (r.error)
                    ? (_openBlock(), _createElementBlock("p", _hoisted_11, _toDisplayString(r.error), 1))
                    : _createCommentVNode("", true),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(r.missing, (s) => {
                    return (_openBlock(), _createElementBlock("p", {
                      key: s.season
                    }, "第 " + _toDisplayString(s.season) + " 季缺集：" + _toDisplayString((s.episode_no_exist || []).join('、')), 1))
                  }), 128)),
                  (_openBlock(true), _createElementBlock(_Fragment, null, _renderList(r.changes, (c) => {
                    return (_openBlock(), _createElementBlock("div", {
                      key: c.old,
                      class: "py-1"
                    }, [
                      _createElementVNode("div", _hoisted_12, [
                        _createElementVNode("strong", null, _toDisplayString(c.old) + " → " + _toDisplayString(c.new), 1),
                        (c.state)
                          ? (_openBlock(), _createElementBlock("span", _hoisted_13, _toDisplayString(c.state), 1))
                          : (!r.ignored)
                            ? (_openBlock(), _createBlock(_component_v_btn, {
                                key: 1,
                                size: "small",
                                variant: "tonal",
                                disabled: busy.value,
                                onClick: $event => (act('preview_alignment',r,{old:c.old}))
                              }, {
                                default: _withCtx(() => [...(_cache[15] || (_cache[15] = [
                                  _createTextVNode("预览整理", -1)
                                ]))]),
                                _: 1
                              }, 8, ["disabled", "onClick"]))
                            : _createCommentVNode("", true)
                      ]),
                      (!c.state && preview.value?.key===r.key && preview.value.old===c.old)
                        ? (_openBlock(), _createElementBlock("div", _hoisted_14, [
                            (_openBlock(), _createElementBlock(_Fragment, null, _renderList([['src','下载来源'],['current','当前入库文件'],['target','整理后']], ([field,label]) => {
                              return _createElementVNode("div", { key: field }, _toDisplayString(label) + "：" + _toDisplayString(preview.value.paths[field]), 1)
                            }), 64)),
                            _createVNode(_component_v_btn, {
                              size: "small",
                              color: "primary",
                              disabled: busy.value,
                              onClick: $event => (act('confirm_alignment',r,{old:c.old,token:preview.value.token}))
                            }, {
                              default: _withCtx(() => [...(_cache[16] || (_cache[16] = [
                                _createTextVNode("确认移动这一集", -1)
                              ]))]),
                              _: 1
                            }, 8, ["disabled", "onClick"])
                          ]))
                        : _createCommentVNode("", true)
                    ]))
                  }), 128))
                ]),
                _: 2
              }, 1024)
            ]),
            _: 2
          }, 1032, ["value"]))
        }), 128))
      ]),
      _: 1
    }, 8, ["modelValue"]),
    (pages.value>1)
      ? (_openBlock(), _createBlock(_component_v_pagination, {
          key: 5,
          modelValue: page.value,
          "onUpdate:modelValue": _cache[6] || (_cache[6] = $event => ((page).value = $event)),
          length: pages.value,
          "total-visible": 4,
          density: "compact",
          class: "mt-3"
        }, null, 8, ["modelValue", "length"]))
      : _createCommentVNode("", true)
  ]))
}
}

};
const Page = /*#__PURE__*/_export_sfc(_sfc_main, [['__scopeId',"data-v-a8a02e06"]]);

export { Page as default };

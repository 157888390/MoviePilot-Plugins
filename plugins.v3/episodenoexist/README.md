# 缺失集数订阅（MoviePilot V3）

检查宿主已配置媒体服务器中的电视剧，对照 TMDB 列出已播出但尚未收录的集数，可手动或自动添加逐季订阅。

| 项目 | 内容 |
| --- | --- |
| 插件版本 | 3.0.0 |
| 最低宿主版本 | MoviePilot 3.0.3 |
| 上游 | boeto/MoviePilot-Plugins 的 EpisodeNoExist 2.0.5 |
| 许可证 | GPL-3.0，见本目录 LICENSE |

原作者 boeto；157888390 维护 V3 移植。保留上游配置、历史卡片与统计界面，修改身份参数、SDK 导入、调度、历史重检与认证接口。图标沿用上游并存放于本仓库。

来源：https://github.com/boeto/MoviePilot-Plugins/tree/5d5aa4615266c9e6cea7e67545124ec8a7eb6eda/plugins.v2/episodenoexist

## 使用

1. 在宿主配置媒体服务器并确认电视剧条目有数据源身份。
2. 启用插件，按需要填写媒体服务器和媒体库白名单；留空检查全部，多个名称用英文逗号分隔。
3. 默认“仅检查记录”；在详情页点击“订阅缺失”，也可将处理方式改为“添加到订阅”。搜索、下载与查重由宿主负责。
4. 默认周期 `0 */12 * * *`（每天两次，宿主时区）。勾选“立即运行一次”可独立运行；一次性开关自动复位。

“仅检查已有季缺失”默认开启，只检查至少已有一集的季。关闭后可检查整季缺失。跳过特别篇（第 0 季）、无播出日期、当天及未来播出的集数。缺集计算使用已播出集数，订阅总集数使用完整季目录，避免连载剧提前完成订阅。

V3 使用 `media_source/media_id`；其他数据源条目必须已关联 TMDB ID，才能按 TMDB 季集编号检查。未关联时显示失败记录，不会将其他来源原生 ID 当成 TMDB ID。

每轮重新检查已有记录，补齐或新增集数会反映在下一轮。“标记存在”暂停该条目的后续检查；删除记录即可恢复。获取失败会保留记录并在下轮重试；单条媒体或单个媒体库异常不会阻断其余媒体库。

## 下载路径替换

留空时交由宿主默认下载目录处理。每行一条，以 `=>` 分隔媒体库目录前缀和下载目录，例如：

`/media/library => /downloads`

条目路径 `/media/library/tv/上载新生 (2020)` 对应下载目录 `/downloads/tv`。兼容旧版 `/media/library:/downloads`；Windows 盘符路径使用 `=>`。按完整目录前缀匹配。

## API

通过宿主登录认证（bear）调用以下 POST 接口，JSON 请求体为 `{"key":"检查记录键"}`：

- `/api/v1/plugin/EpisodeNoExist/delete_history`
- `/api/v1/plugin/EpisodeNoExist/set_all_exist_history`
- `/api/v1/plugin/EpisodeNoExist/add_subscribe_history`

返回标准 `success/message/data` 响应。页面不嵌入 API_TOKEN。扫描期间修改记录会提示稍后再试。

## 验证

`python -m unittest discover -s tests -p "test_episodenoexist*.py" -q`

本地测试使用宿主边界替身；设置 `EPISODENOEXIST_TEST_HOST=1` 可在宿主对真实 SDK 和模型运行同一套测试。DEV 实例不启动宿主周期服务，可直接调用 `refresh()` 或用 APScheduler 验证触发器。

### v3.0.0

适配 V3 媒体身份、订阅与认证，修复历史重检和异常隔离。

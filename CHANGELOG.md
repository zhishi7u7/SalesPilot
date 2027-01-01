# 更新日志

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 格式，按时间倒序记录对用户可见的变更。

## [Unreleased]

### Added
- `pyproject.toml` + `.pre-commit-config.yaml`：引入 ruff 静态检查与格式化，CI 增加 lint 步骤。
- `LICENSE`、`CHANGELOG.md`、`requirements.lock.txt`：补齐开源仓库合规信息与可复现依赖版本。
- 新增 `tests/test_chunker.py`、`tests/test_docparse.py`，覆盖结构化切块策略路由与 Word/CSV 解析边界。
- `Dockerfile` + `docker-compose.yml` + `.dockerignore`：容器化部署（默认 BM25 通道不下载模型，数据走 volume）。
- `scripts/build_architecture_svg.py`：架构图改为脚本生成（改架构改代码，不手改 SVG）。
- `scripts/presentation/`：项目汇报 PPT 生成与版面体检工具从 `scripts/` 隔离到独立子目录，明确标注为演示用、非运行依赖。
- 切换回答模式（简短 / 话术 / 详细）时，对话流中会出现一行提示说明该模式已生效，约 2 秒后自动淡出。
- 客户画像条：打开会话后展示本会话已记录的客户槽位（预算 / 意向版本 / 置换 / 竞品 / 关注点等），支持一键清空。
- 历史会话搜索：侧边栏按标题或消息内容搜索历史会话（`GET /api/conversations?q=`）。
- 欢迎页「客户异议 · 一键应对」：嫌贵 / 续航焦虑 / 充电不便 / 保值率 / 电池安全 / 竞品更便宜 6 个快捷入口。
- 管理面板「知识库缺口」看板：聚合最近 N 轮无本地证据 / 仅联网补答 / 护栏改写或拦截的问题，可复制清单（`GET /api/admin/gaps`）。
- PWA 与移动端适配：manifest、最小 Service Worker（不缓存业务数据）、图标；窄屏压缩欢迎页、侧栏抽屉、输入框 16px 防 iOS 聚焦放大、`100dvh` 适配移动浏览器地址栏。
- 左下角状态区改为紧凑两行状态条：第一行模型名（过长自动省略），第二行三个「图标 + 文字」状态标签（联网 / BM25 或向量 / 隔离），未启用的置灰。图标旁带文字，见名知意，不必猜图标含义。
- 侧栏分区优化：「历史记录」独立成块，与上方资料库之间加细分隔线与留白，两块不再糊在一起；资料列表底部补留白、分组次要说明弱化。
- 侧栏纵向空间再压缩：头部、按钮、资料库标题行、上传区、分组头、资料条目统一收紧内边距，资料列表上限由 34vh 降到 22vh。实测资料库区 144px → 126px，历史记录区 244px → 287px；资料多时两块各自滚动，历史区不再被挤没。

### Removed
- `eval/run_eval.py`、`eval/rescore.py`：v1/v2 历史评测脚本。**它们会真实调用 LLM**，留在仓库里容易被误跑白烧额度，且与当前 v3/v4 流程不兼容；v1/v2 的评测集与结果产物仍保留作演进留痕。
- `web/format-demo.html`：改版前的排版对比页，已被新视觉体系取代且全项目零引用。

### Fixed
- 登录后输入框被压成一条缝、占位文字被裁切：`autoGrow()` 在 `#app` 仍处于 `hidden`（`display:none`）时量到 `scrollHeight=0`，把高度写死成 `0px` 后没有再量过。现在 `#app` 隐藏时不写高度，`enterWorkspace()` 里补一次自动增高。
- 退出登录 / 会话过期后重新登录，欢迎页（「你好，我是 SalesPilot」+ 4 张快捷卡片）不显示：`doLogout()` 与 401 处理会清空 `#chat`，重新进入工作区时没有重新渲染。现在 `enterWorkspace()` 与 `restoreLastConversation()` 会在没有可恢复会话时补回欢迎页。

### Changed
- README 4 张界面截图按新视觉体系重拍（走真实登录流程与真实数据库内容），架构图从 v3 升级到 v4。
- `eval/README.md` 与 README 目录结构补充 v1/v2 历史产物说明与 `scripts/presentation/` 定位。
- `EMBED_PROVIDER` 默认值统一为 `none`（与 `.env.example`、README、CI 一致），避免首次启动意外下载本地向量模型。
- `README.md` / `llms.txt` 配置说明同步；护栏 docstring 明确 "函数 fail-open、流水线 fail-closed" 的两层语义。
- 高风险路径在「一条证据都没检索到」时不再跳过 Reflection，强制补检索一轮。
- 资料集登记表 `registry.json` 改为每份资料独立 `meta.json`，消除并发上传时的整表覆写竞态。
- 前端视觉体系升级为「展台精密仪表」风格：琥珀铜强调色、等宽数字、入场/流式/状态动效与无障碍补齐。

## [v4] - 2026-12-26

### Added
- 车型包配置化：新增 `l8_demo`、`m7_demo` 合成演示包（全部数据虚构、非官方口径），支持按包切换与分组评测。
- v4 评测集 152 条（ES9 80 + 未见题 12 + 演示包各 24 + 多轮对抗 12）与第二评审模型盲评。
- 角色权限体系：`admin`/`sales`、管理面板、审计日志、改密与设备吊销、注册 IP 限流、登录失败节流；会话/画像/轨迹按账号隔离。
- 回答模式 `concise` / `script` / `detailed`，前端可切换。
- `llms.txt` 供 AI 检索与引用。

### Changed
- 输出护栏升级为「分句流水线复核」：安全句即时出街，硬声称句后台 LLM 复核并行、按原顺序放行，复核不可用时 fail-closed。
- 证据层启用同来源合并（`merge_hits_by_source`），来源级召回不变、context precision 提升。
- CI 后端测试自包含：临时 `DATA_DIR` + 临时索引，不依赖工作区运行数据。

## [v3] - 2026-09-30

### Added
- 结构化自适应切块（`app/chunker.py`）：按文档形态路由 short/qa/markdown/table/prose 五路策略，每块前置标题面包屑。
- 混合检索（向量 + BM25 + RRF 融合）、Reflection 补检索、Trace Store 逐 span 落库。
- 确定性报价计算器 `quote_calc`：LLM 只抽参数，数字由规则算出；0 首付不编造利率与月供。
- 客户槽位记忆 `customer_note`（规则优先、LLM 兜底、冲突留历史）。
- 资料模式：上传 `.docx`/`.md`/`.txt`/`.csv`，独立 Chroma 集合 + 独立 BM25 索引，严格限定资料范围。
- v3 评测集 80 条八档、五层指标与回归门禁。

### Fixed
- 旧固定滑窗切块导致 84% 的块无标题上下文、23% 语料重复；新切块器实测召回显著提升。

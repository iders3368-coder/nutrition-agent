## 2026-12-18 #8 分流与统一选项卡布局调整

- #8 直接点击选项时不再追加 FQ-021；会话记录 `needMode=choices`，直接进入已选维度的后续题目和选填阶段。
- #8 通过底部文字输入或语音转写回答时仍记录 `needMode=narrative`，首轮维度必答完成后只展示一次 FQ-021；新增维度先补必答，不重复追问。对应逻辑位于 `service/engines/formal_v4.py`，文字/语音共用现有 V4 文本处理链。
- `testbench/index.html` 的 V4 选项题统一为双列等高卡片，统一间距和最小触控高度；准入题仍保持单列，窄屏不横向溢出。
- 验证：`pytest tests_py -q` **191 项通过**；前端内联 JavaScript 语法检查通过；`git diff --check` 通过。未重启本地服务，真实浏览器需用户重启后刷新确认。
## 2026-12-18 测试台 UI 视觉应用

- 用户确认预览方向后，已将青绿色 calm health UI 应用到 `testbench/index.html`；未改后端、题库、API 或现有问答业务逻辑。
- UI 变化：浅灰绿背景、深青绿色主色、低对比边框和阴影、助手/用户气泡、阶段进度、选项卡、确认/跳过/返回按钮、输入栏、设置抽屉、报告页和调试面板统一视觉；准入题长选项保持单列；小屏选项不横向溢出；设置按钮改为 SVG 图标；加入可见 focus 与 reduced-motion 支持。
- 验证：内联 JavaScript 经 Node `vm.Script` 语法检查通过；`.venv\\Scripts\\python.exe -m pytest tests_py -q` **191 项通过**；Chrome 360px 模拟页验证准入题无横向溢出、无分组小标题、选项高度至少 44px、“以上均无”互斥、青绿色选中标记和 reduced-motion 生效。浏览器验证使用模拟 fetch，无真实 API 请求和档案写入。
- 未重启本地服务；用户需自行重启/刷新测试台后进行真实服务走查。当前工作区仍有此前大量未提交改动，本轮仅追加 UI 样式和发送按钮无障碍标签。
# 项目当前状态与交接

## 2026-12-18 V4 准入卡与健康诉求两轮问答

- #4 准入卡仅展示完整选项，不显示编号或分组小标题。确认后，气泡显示选项文字（包括无生育选项时的“以上均无”）；保留适用人群过滤、互斥选项、后端校验和安全阻断。
- 点选或口述 #8 后，先完成首轮维度必答，再出一次 #21（仍有可补充项时）。明确补充即记录，继续新增维度必答，不再追问其他诉求；不补充则直接进入首轮选填。两轮健康诉求选填一起出，皆可跳过；生活习惯通用题保持原阶段。
- 验证：全量 `pytest tests_py -q` **191 项通过**，覆盖准入拦截、两轮必答顺序、点选和文本补充、无补充与选填跳过。前端脚本语法检查及点击/提交模拟通过（有、无生育选项两种准入卡）。未改原工作簿或激活题库；未使用真实模型或重启本地服务。下一步：用户重启并刷新测试台后，新开一轮走查上述界面。

## 2026-12-17 饮酒和吸烟快捷选项点击提交

- #17 不喝酒、#18 不抽烟和仅接触二手烟均点选即提交。二手烟年限未提供时保持未知，对应风险为待确认。模型仍参与理解，题库校验保留用户明确选择。
- 从 V4 原工作簿重新生成激活题库，除 #17、#18 交互元数据外无变化。185 项回归通过，前端点击模拟覆盖三个选项及 #6 原确认流程。重启服务并刷新页面后生效，浏览器现场复测待完成。

## 2026-12-17 历史报告查询修复

- 历史报告较多时，SQLite 排序需要临时文件，打开失败导致接口返回 500，跨端口前端显示 `Failed to fetch` 并进入锁定状态。启动时会给现有数据库补建按账号和完成时间排序的索引，历史列表直接按索引读取。显式关闭 SQLite 连接，释放 Windows 文件句柄。
- 历史列表和详情无法读取时返回 503 与重试提示。首页读取历史失败后仍可点击开始新测评。
- 现有数据库的只读内存副本验证通过，33 条已完成记录可按账号读取。全量 183 项通过，前端模拟 503 和网络失败后的界面恢复与重试通过。待用户重启服务并刷新测试台后复测实际页面。

## 2026-12-17 V4 单选点选即提交

- V4 测试台的独立单选和数字选项点选即提交，多选和组合题保留确认。
- Node 点击验证覆盖单选、数字选项、多选、组合题、提交中防重复点击和失败后重试。刷新测试台页面加载改动。

## 2026-12-17 V4 三餐追问、答题依据与报告调整

- 原点选链路在 12 秒截止，并将调用异常统称超时。V4 点选等待窗口调整为 30 秒，区分超时和调用失败。回退按题库保存已明确选择并执行准入规则。V3 保持原等待窗口和兼容提示。
- #23 保留工作簿题干。三餐是完成条件，明确没吃也记为已回答。跨轮保留候选，只追问缺餐，主动提及的下午茶、夜宵、饮品一并入档。
- V4 作答检索本地知识库，通过关键词限制相关性。前端展示模型摘要和通过本轮命中校验的来源。未审核条目仅作为术语辅助，保留测试标记。报告入口和正文隐藏综合分，保留风险分级。
- 验证：`pytest tests_py -q` 共 181 项通过，前端内联脚本及旧 V4 报告去分、依据展示断言通过，`git diff --check` 通过。真实模型 `deepseek-v4.1-flash-1214` 两个合成用例通过，#6 用药识别引用 DRG-004，#23 返回齐全三餐。
- 运行中的用户服务等待用户自行重启并加载本次改动，尚未做重启后的浏览器全流程复测。

## 2026-12-17 模型切换到 deepseek-v4.1-flash-1214

- 已将 Windows 当前用户环境变量 `SIRIO_MODEL` 切换为 `deepseek-v4.1-flash-1214`，未写入密钥或仓库配置文件。启动器新进程已读取该模型，`/api/health` 返回 `bankVersion=nutrition-profile-v4`、`model=deepseek-v4.1-flash-1214`、`modelConfigured=true`。
- 网关 `/v1/models` 返回并匹配该模型 ID。真实模型验收 `scripts/verify_v3_model.py` 结果为 **8/8 通过**，`modelMode=real`。全量回归 **176 passed**，`git diff --check` 通过。
- 当前服务测试进程仍在运行，用户可以直接打开启动器显示的测试台地址继续验收。历史 `deepseek-v4.1-flash-1017` 的失败与旧验收记录保留为历史事实。


## 2026-12-17 知情同意并入基本信息与文本回答卡顿修复

- 知情同意仍保留为必需控制动作，但前端进度条和后端返回阶段统一归入 `basic_info`，不再显示独立的“知情同意”模块。
- 自由文本模型解释增加 20 秒后端上限，前端请求增加 90 秒断开提示，模型网关不可用时不会无限显示“正在理解”。结构化答案仍按确定性校验和题库规则处理。
- 当前启动日志曾记录 `deepseek-v4.1-flash-1017` 返回 503 `model_not_found`，这会触发模型重试并造成等待。该网关配置问题需要用户在模型服务恢复后重启验证。
- 本轮已更新 `service/api.py`、`service/engines/formal_profile.py`、`testbench/index.html`、`tests_py/test_v4.py`、`docs/formal-question-flow.md`。验证：`pytest tests_py -q` **176 passed**；从 HTML 提取主脚本后 `node --check` 通过；`git diff --check` 通过。未重启服务，未调用真实模型。


## 2026-12-17 启动入口兼容源码工作区

- 用户实测后仍报错并反馈 CMD 将 `锘緻echo`、乱码文案当作命令执行。复核发现上一轮只跑 Python 静态测试，未验证 CMD 对批处理文件的真实解析；`启动.bat` 被写成带 UTF-8 BOM 且仅 LF 换行，CMD 无法正确读取。
- 已重写为 UTF-8 无 BOM + CRLF；继续保留便携包优先使用 `runtime\python.exe`、源码工作区回退 `.venv\Scripts\python.exe` 的逻辑，并更新 `docs/run-local.md` 和回归测试。
- 验证：CMD 在临时夹具中实际解释批处理，便携路径及源码回退两分支均命中预期解释器路径；`pytest tests_py -q` **176 passed**，`git diff --check` 通过。未执行真实服务进程，避免替用户启动/重启服务。用户现在可重试当前目录的 `启动.bat`。


## 2026-12-17 项目目录清理

- 将旧打包目录、题库临时导出与检查脚本、V3 源表历史备份、界面原型与截图、安装和测试缓存共 69 项移到 `C:\Users\wenbo2\Desktop\项目2-清理归档-2026-12-17`，合计约 1.09 GB。`归档清单.csv` 记录原相对路径和结果，目录结构按原路径保留。下方历史记录提到的三个 V3 源表备份和 `v3_questions.txt` 现可在归档中查阅。
- 保留默认 V4 及历史 V3 的源表、激活题库、运行和测试文件，以及原始工作簿、SQLite 档案、日志、独立模型测评与厂商资料。Excel 正在运行，保留两个 `~$` 锁文件。`.nutrition-agent-workspaces/` 中五个历史 pytest 目录访问被拒，继续留在原位。
- 更新项目接手说明与启动文档，注明源码目录用 `.\.venv\Scripts\python.exe -u .\scripts\serve.py`，`启动.bat` 用于含 `runtime` 的便携包。V4 实施前交接单已标明历史状态。
- 清理前后分别运行 `pytest tests_py -q -p no:cacheprovider`，均为 **176 passed**。两份外层测评脚本均以 `--dry-run --limit 1` 通过离线检查，本次进程使用系统 Python 的 `openpyxl` 和项目虚拟环境的 `requests`。当前分支 `main`，HEAD `ed8389b`。业务源码和未提交的 V4 工作保留。未启动或重启服务，未调用真实模型，未提交 Git。

## 2026-12-17 V4 题库、交互与报告

- 默认题库切换为 `nutrition-profile-v4`。从仓库源工作簿重新生成 33 道正式题。V4 的题干和选项来自正式题库 H 列，显式用户覆盖除外。撤销从其他表补入 #10 阅读、看屏幕、驾驶和环境触发的处理。#10 保留 H 列 7 个选项，其中五个不适项各计 1 分。正式 H 列缺少的驾驶选项无法触发 K 列的对应高风险分支。
- 按 B 列归属保留 #5 → #6 和 #9 在 #8 之前。选填阶段可后台跳过，#22 承接运动。#6 文本和快捷项、#8/#21 点选与文本分流、#24 组内单选、#25 互斥、#30 文字选项、矛盾确认已接入。后端用确定性规则校验，模型只返回候选内容。
- V4 前端对话使用响应式选项块和底部输入，选项要求补充说明时提供行内输入。问答过程按默认折叠的步骤摘要显示。V4 报告返回 `riskTable`，不含人体图和仅记录诉求维度。V3 历史题库、资产与回归保留。
- #18 源表给出累计吸烟达到 20 包年或二手烟超过 20 年为高，仍吸烟且低于 20 包年为中。单纯二手烟 20 年及以内无独立分层规则，记待确认。#17 未填足或量与频率矛盾时不判低。#34 界面只有源表 0–10 分，用户明确没有可参考的恢复经历时作未评估。
- 验证已运行导入器、`pytest tests_py -q`、主脚本 `node --check` 与 `git diff --check`。Chrome 使用本地 HTML 和模拟问题数据验证 #10 七项、#6 快捷项、#24 互斥、步骤默认折叠和风险表。API 测试用模型替身。未启动或重启服务，未调用真实模型。

## 2026-12-15 便携包首次启动与端口兼容修复

- 同事反馈截图：`[ERROR] scripts\serve.py not found`。核对旧 ZIP 后确认包内确实包含 `scripts/serve.py`、`runtime/python.exe`、`service/app.py` 和 `testbench/index.html`；因此不是源码缺失，而是 ZIP 未完整解压或直接在压缩包预览中运行。
- `启动.bat` 现校验 4 个必需入口，缺失时显示当前目录并明确要求完整解压；同时修复打包时一次反斜杠被控制字符替换的问题，并加入控制字符回归。
- `scripts/serve.py` 不再因 8000/8080 被其他软件占用直接退出：优先使用原端口，冲突时自动在后续端口中选择空闲端口，并把实际 API 地址用查询参数传给前端；同一系统已在运行时直接打开现有页面。
- `service/app.py` CORS 改为仅允许 `127.0.0.1`/`localhost` 任意本机端口；`testbench/index.html` 支持启动器传入 `api` 地址。
- 验证：`pytest tests_py -q` 为 **141 passed**；`py_compile` 通过；`tests_py/test_launcher.py` 覆盖端口顺延、同系统识别、前端地址覆盖及 BAT 完整性/控制字符。
- 下一步：重新生成 ZIP，从 ZIP 分别完整解压并在 8000/8080 被占用的条件下启动复查，再交付同事。未重新调用真实模型。


## 2026-12-14 问卷选项与完整风险维度图修复

- 目标：按用户截图修复 #4 选项标签重复、“高血压/低血压”可同时选择、最终报告维度图显示不完整，以及 #22 第一个运动选项应与其他运动类型互斥。
- #4：前端准入筛查只由分组标题显示一次 `A./B./C.` 前缀，组内选项显示原始标签。用户重启后仍看到三个 `A.`，确认源码已正确、根因是启动器继续打开裸地址且 `http.server` 的 Last-Modified 缓存使浏览器沿用旧 HTML；启动器现改为打开 `?v=<index.html mtime_ns>`，静态服务同时返回 `Cache-Control: no-store`，旧地址普通刷新也不会复用旧页面。
- #5：导入器为“高血压/低血压”写入同一个 `group: blood_pressure`；重新生成激活题库。后端既有同组互斥校验会拒绝同时提交；前端分组多选共用单一选中状态，后选血压项替换另一项并保留无关选项，“以上均无”和“其他”输入语义不变。新增对应回归。
- #22：导入器将第一个运动类型“几乎不运动/没有计划性运动”标为 `exclusive`；前端选中它时清空其他运动类型，选中其他类型时自动清除该独占项。后端动态生成并返回“该选项不能与其他选项同时选择”的明确错误，新增互斥与普通多选回归。
- 维度图：基础层直接使用用户提供的干净人体底图 `testbench/assets/nutrition-body-base.png`（1024×1536），按容器等比例完整显示；最终报告只遍历 `report.dimensionStatus` 中实际存在的维度，动态叠加标签、人体风险点和同侧连接线，未涉及维度不渲染。高风险红色、中风险橙色、低风险绿色、仅记录诉求蓝色。17 维和仅 3 维场景的手机宽度截图见 `.nutrition-agent-workspaces/analysis-v3/dimension-report-17.png`、`.nutrition-agent-workspaces/analysis-v3/dimension-report-3.png`。
- 涉及文件：`testbench/index.html`、`testbench/assets/nutrition-body-base.png`、`scripts/import_v3_question_bank.py`、`question-bank/active/questions.nutrition-profile-v3.json`、`service/engines/formal_profile.py`、`scripts/serve.py`、`scripts/serve_testbench.py`（新增）、`README.md`、`tests_py/test_v3.py`、`tests_py/test_launcher.py`、`docs/formal-question-flow.md`、`docs/question-bank-v3-analysis.md`、`docs/project-status.md`。
- 验证：`.\.venv\Scripts\python.exe -m pytest tests_py -q` 为 **136 passed in 4.75s**；HTML 主脚本提取后 `node --check` 通过；`git diff --check` 通过；手机宽度无头浏览器截图确认 17 维场景按数据全部叠加、3 维场景只显示睡眠/体重/关节三项，人体完整且标签文字清楚。此前同轮已用无头浏览器核对 #4 无重复前缀及 #5 血压互斥。
- 未验证：按约定未启动或重启本地服务，当前 8080/8000 均未运行；未在真实手机壳做验收，也未重新调用真实模型。#22 已由前后端回归覆盖，但尚未在重启后的真实会话点选验收。
- 下一步：用户完全停止旧启动窗口后重新双击 `启动.bat`，复测 #4/#5/#22 和最终报告维度图；若实际设备上字体或人体尺寸仍需调整，再按截图微调。

## 2026-12-14 V3 路由矩阵、真实模型契约与并发提交保护

- 当前任务：补齐 V3 分支路由的可回归覆盖，扩展真实模型结构化输出验收，并防止同一会话的并发/重复提交产生重复答案或报告。
- 涉及文件：`tests_py/test_v3_matrix.py`（新增）、`tests_py/test_v3.py`、`tests_py/memory_repository.py`、`service/api.py`、`service/agents/v3_understanding.py`、`service/data/persona.json`、`service/engines/formal_v3.py`、`scripts/verify_v3_model.py`、`docs/question-bank-v3-analysis.md`。
- 路由矩阵：覆盖生育字段性别/年龄边界、女性需求 34/35/55/56 岁边界、Q14–Q16 的 39/40/55/56 岁边界、Q8 unknown 不推断为 no、Q8 明确睡眠激活 Q20、Q34 运动证据门槛与顺序、选填饮食两条路径、Q4 安全停机、未满 18 岁停机、`/catalog` 无需身份头。
- 并发保护：API 按 `(user_id, session_id)` 在单个 Python 进程内串行化同一会话请求。并发提交最后一题 `FQ-026` 的测试结果为 `[200, 422]`，答案仅记录一次且只生成一份报告。该锁不覆盖多 worker、多实例；跨进程一致性仍需数据库事务/CAS 或分布式锁。
- 真实模型输出契约：增加 Q6 药物/补充剂分离、Q32 部分选择不完成及“以上均无”、Q9 cm/斤换算、Q4 精确结构化安全值、题外内容拒绝等 8 项检查；模型返回的中文 label 仅在精确匹配题库 label 时归一为配置 value，不做模糊猜测。
- 女性月经分流口径：用户确认按现有题库统一收紧为女性 35–55 岁适用。Q14 仅对 40–55 岁、且 Q8 未选择月经/围绝经期诉求的女性出现；Q15 上限为 55 岁，Q16 保持 35–55 岁，56 岁及以上不再进入 Q14–Q16。另对旧会话残留的 `need_pms/need_menopause` 标记加年龄防御，避免重新打开不适用分支。源 Excel 未修改。
- 验证：路由矩阵 `35 passed in 2.35s`；`test_v3.py` `68 passed in 4.03s`；全量 `134 passed in 4.28s`；`py_compile` 与 `git diff --check` 通过。真实模型验收此前为 `8/8 passed`（2026-12-14 09:14:11–09:14:59 +08:00，`modelMode=real; bankVersion=nutrition-profile-v3`）；本次仅改确定性年龄路由，未重新调用模型。
- 未验证：未重启本地服务，未做浏览器交互验收，未验证多 worker/多实例并发。`v3_questions.txt` 为历史未跟踪文件，本轮保留。
- Git：本轮提交前基线为 HEAD `681b918`（已包含 2026-12-11 历史快照）；本轮代码、测试和文档单独提交。历史未跟踪文件 `v3_questions.txt` 保持未提交。
- 下一步：用户重启服务后复测 55/56 岁分支与并发提交；若业务未来希望覆盖绝经后症状，应另立明确的绝经后模块，而不是放宽 Q16；若准备多进程部署，再补持久层原子更新或分布式锁。

## 2026-12-11 #28 问卷体验与最终报告改版（用户 8 项反馈）

- 目标：按用户截图逐条修正题面、跳题逻辑、维度图与最终报告。
- 题库改动（改源工作簿 `question-bank/source/nutrition-profile-v3.xlsx` 后用导入器重编译，备份 `C:\Users\wenbo2\Desktop\项目2\nutrition-profile-v3.source-backup-20261211.xlsx`）：
  - #9/#23 题干不再带“示例”，示例只留作小字提示（`hint`）；
  - #35 选项“以上均无（不计分）”改为“以上均无”；导入器新增 `visible_label()`，统一清除所有选项里的“（不计分）/（反向计分）”标注（当前激活题库已无此类文字）；
  - #26 改为单选，题干改为“请选出您每天最常喝的一种饮品。”；
  - #17 题干“本题组记0分，不再询问第2、3题”改为“后两题无需填写”（不再向用户解释计分）；
  - #35 题干去掉源表分组标题“疼痛：/活动困难：”。
- 跳题逻辑：`formal_v3.has_exercise_evidence()` 判定运动证据（#19 分钟数 > 0，或 #22 类型不是“几乎不运动”）；没有证据时 **#34 整题不出**，不记 0 分，并清掉旧 `v3_q34`。存在 #34 时 #22 排到它前面，恢复题才有依据。
- 流程：删除“档案复核 + 待复核提示”。`formal_response` 在题库完成时自动写入 revision 并直接返回 `report_ready`；`POST /review` 保留但正常流程不再调用；报告不再输出 `personalizedInsights`（会话内仍保留用于 revision）。出报告后 `/reopen` 返回 409。
- 维度图：`assets/nutrition-figure.png`（从 `nutrition-map.png` 裁出中央人体，424×1536，无标签）+ HTML 标签。`dimensionStatus` 现在返回 **所有 #8 勾选的诉求**：有分数的 `scored`（高红/中橙/低绿），没有量表题的 `need_only`（蓝，“已记录诉求”，不伪装成低关注）。整块标签着色，不再只画一个点。
- 最终报告：新增 `v3_report.build_final_report()`（纯代码，不调用模型）：结论段 + 基础信息摘要（性别年龄/BMI/睡眠/运动/饮食/诉求统计）+ 按诉求的维度卡片（本次情况 → 营养解读 → 知识依据（`nutrition.json` 原文）→ 可以这样做 → 依据）+ 饮食回顾 + 免责声明。删除逐题“关注度/原始值”卡片和 insight 卡片。
- 涉及文件：`scripts/import_v3_question_bank.py`、`question-bank/source/*.xlsx`、`question-bank/active/*.json`、`service/engines/formal_v3.py`、`service/engines/formal_profile.py`、`service/engines/v3_report.py`、`service/engines/report.py`、`service/api.py`、`testbench/index.html`、`testbench/assets/nutrition-figure.png`、`tests_py/test_v3.py`、`tests_py/test_v3_report.py`、`docs/formal-question-flow.md`、`docs/question-bank-v3-analysis.md`。
- 验证：`pytest` 覆盖 5 个文件 **95 passed**；`test_launcher.py` 另 2 passed / 1 failed（失败项读 HKCU 的 `SIRIO_MODEL`，沙箱用户不是桌面用户，属环境限制，与本次改动无关）；HTML 主脚本 `node --check` 通过；用真实档案（女38岁、睡眠/眼/记忆/关节/体重/饮食诉求、运动为0）生成报告，浏览器截图核对维度图标签、颜色与报告卡片。
- 未做：未重启服务（按约定由用户重启验收）；未在真实手机壳做交互验收；知识库仍 `test_only_unreviewed`、文献为占位。
- 下一步：用户重启后按原截图复测；业务确认 #26 单选、#35 取消计分标注与最终报告结构；如需在报告里引用正式文献，先替换 `reference.json`。

## 2026-12-11 #27 修复 Redis 失败导致一键启动整体退出

- 现象：双击 `启动.bat` 后 API 与前端已就绪，随即打印“redis 已退出（code=1），全部停止”，三个端口全部释放。
- 根因：`scripts/serve.py` 的托管循环对**所有**子进程一视同仁，任一退出即全停；而 Redis 只是旧会话兼容缓存，本来就允许缺席。`launcher-logs/redis.out.log` 显示真实失败原因是 `Could not create server TCP listening socket 127.0.0.1:6379: bind: Permission denied`（端口被 Windows 保留段或权限拦截），Redis 启动即退出，触发全停。
- 修复：`Service` 增加 `required` 标记（API/前端为必需，Redis 为非必需）；新增 `first_exited_required()` 取代原内联判断；Redis 探测失败时终止并**不加入**托管列表，只打印原因后继续；探测循环在 Redis 进程已退出时立即跳出，不再白等 10 秒。
- 新增 `tests_py/test_launcher.py` 两项：非必需服务退出不停止启动器；必需服务退出才停止。
- 验证：`pytest tests_py -q` **96 passed in 3.57s**；`py_compile scripts/serve.py` 通过。未实际双击启动（按约定由用户重启验收）。
- 影响范围：仅启动脚本；API、前端、Redis 配置均未改动。
- 备注：Redis 绑 6379 失败若持续出现，可用 `netsh interface ipv4 show excludedportrange protocol=tcp` 确认是否落在保留段；不影响正式评测（档案在 SQLite）。

## 2026-12-11 #26 报告去掉医疗建议、粒子作用说明+文献、维度图打标

- 文案合规：`v3-report-copy.json` 全部 45 段建议重写，删除就诊、科室、检查、用药类建议（眼科/皮肤科/妇科/骨科/睡眠门诊/内分泌/神经内科/戒烟门诊/血常规/铁蛋白/骨密度检查等），只保留饮食、作息、运动、记录与自我观察；新增 `reportDisclaimer`（不提供医疗建议、诊断或治疗方案）。
- 粒子推荐增加“为什么能帮”：`particle.json` 每个粒子新增 `benefits`（dimension / mechanism / referenceIds，共 32 条），`recommendation.py` 按当前 needKey 取对应机制，随推荐项输出 `benefit.mechanism` 与 `benefit.references`。
- 新增 `service/kb/corpus/reference.json`（20 条文献占位）：全部 `synthetic: true`、`10.test/*` DOI、标注“测试环境虚构文献，非真实出版物”；正式使用须替换为业务上传的真实文献。
- 维度图打标：报告新增 `dimensionStatus`，**只输出「#8 勾选且有量表分数」的维度**（皮肤、抗衰、体重、饮食等无计分题维度不返回，避免永远是灰点）；`ReportSchema` 增加同名字段。前端在综合分下方渲染 `assets/nutrition-map.png`（1024×1536，由用户提供的“人体营养维度图-AI版”复制而来），按维度坐标叠彩色圆点：高=红、中=橙、低=绿；图例只保留三档。若某次没有可打标维度，整张图不渲染。
- 坐标来自像素检测：扫描标签框边框线得到左列 x 65–296、右列 x 727–959，9+8 个框的 y 中心，换算为百分比常量 `MAP_POS`；无头 Chrome 截图复核 15/17 点准确落在框内不压字（“情绪与压力”视觉紧贴左边缘，实测坐标在框内）。
- 综合分维持 `composite_v1`（低100/中60/高30 等权，运动量题不计入，85/70 分档）。
- 验证：`pytest tests_py -q` **93 passed in 7.25s**；HTML 主脚本 `node --check` 通过；真实报告核对 `dimensionStatus` 为 eyes/joints/sleep=high、skin/aging=no_score；推荐项带 mechanism 与 REF-010（synthetic=true）。
- 未做：未重启服务、未在真实手机壳做视觉验收；文献为占位，不可对外。
- 下一步：业务提供真实文献替换 `reference.json`；确认图上是否需要同时显示维度名称；确认是否需要“已排除维度”的灰点开关。

## 2026-12-10 #25 V3 报告逐题解读、生活建议与综合关注分

- 新增 `service/data/v3-report-copy.json`：15 道计分题 × 低/中/高三级文案（`reading` 解读 + `advice` 建议 + `knowledge` 知识条目引用），#12 按 `parts` 拆头发/指甲；`composite` 段落放置综合分标准。全部 `test_only_unreviewed`，不构成诊断。
- 新增 `service/engines/v3_report.py`（纯代码）：`enrich_questionnaire_results()` 给每条结果挂 `interpretation`（阅读要点、2–3 条建议、知识依据标题，标题来自 `nutrition.json`）；`composite_score()` 按等级折算综合关注分。
- 综合关注分 `composite_v1`：低 100 / 中 60 / 高 30，等权平均，`weights` 可逐题覆盖；**运动量题 #19/#22 不计入**（其等级表示活动量而非风险），未评分题不补 0，无参与题返回 `None` 并由调用方保留未计分说明；分档 85+ 良好、70–84 一般、<70 需关注。免责声明拼入 `reason`。
- 报告接线（`formal_profile.finalize_formal_report`）：v3 分支改为 `enrich_questionnaire_results(report_results(...))`、`nutritionScore = composite_score(...)`、`dimensionRiskMap = []`；非 v3 仍走原“未配置评分公式”分支。
- 前端 `testbench/index.html`：`v3ReportHtml` 增加综合分卡片、逐题解读、建议列表与知识依据；新增 `.rpt-score` / `.rpt-advice` 样式。
- 新增 `tests_py/test_v3_report.py`（8 项）：全部计分题有解读与依据、#12 分维度挂载、未评分/未知题不挂、等级折算与分档、运动量题排除、拆分题平均与缺项跳过、无参与题返回 None、报告端到端（`dimensionRiskMap` 为空且综合分为 scored）。
- 验证：`.\.venv\Scripts\python.exe -m pytest tests_py -q` **92 passed in 3.63s**；HTML 主脚本提取后 `node --check` 通过；真实报告核对：`dimensionRiskMap=0`、综合分 30/100 需关注（眼高+睡眠高+关节高，运动不计入）、四条结果均有解读与建议。
- 未做：未重启服务、未做浏览器视觉验收；`NutritionScoreSchema` 允许 `not_scored` 以外仅 `scored`，无参与题的 `not_scored` 分支未过 schema 校验（`validate_report` 当前无调用方）。
- 下一步：业务确认三级文案与分值点（100/60/30）是否符合预期；确认小程序侧读取 `nutritionScore.value` / `levelLabel` 的口径。

## 2026-12-10 #24 接入粒子推荐引擎

- 新增 `service/engines/recommendation.py`（纯代码，不调用模型）：读 `recommendation-rules.json` + `particle.json` + `profile.dimensionScores`，按 needKey→dimensionIds 取最高等级，`not_scored` 不计；无计分题的维度（nutrition/aging/baseline）用 `need_*` 兜底。
- 安全门 5 类动作：`excludeRiskTags`、`excludeAllergens`（过敏按类别归一：乳/蛋/鱼/虾蟹/大豆/酵母/菊科/藻类，含“海鲜”展开为鱼+甲壳+藻）、`addTimingNote`、`requireReview`（冠心病等心血管事件史→不给方案）、`stopAll`（肾病→阻断）。排除原因用前端既有 code（`allergen:`/`drug_interaction:`/`contraindication:`/`combination_conflict:`/`exceeds_total_daily_limit_8:`）。
- 上限与去重：单方案 ≤4 粒、≤8 粒/日；overlapGroups 组内只留优先级最高者；conflictPairs 不同时出现；timingRules 拼进 `usageTiming`。每条规则只落一个候选，避免同维度堆叠。
- 接线：`finalize_formal_report` 在 v3 分支调用引擎，结果经 `build_report_shell(recommendation_result=...)` 写入 `recommendations` / `particleClaims` / `excludedCandidates`，非空 `note` 写入 `recommendationNote`。前端“营养方案” tab 已有渲染逻辑，无需改页面。
- 数据修正：粒子 `particleId` 原按 Excel 编号（缺 4 号）导致规则引用与商品错位，现改为连续 `P-001`–`P-020`，新增 `sourceNumber` 保留 Excel 行号；规则引用同步修正（眼部/皮肤/饮食三条）。移除 `R-ACT-01`：#19/#22 的 level 是“活动量”不是健康关注度，不能直接触发推荐。华法林门不再连带排除 GABA（原来误把 `conflict_melatonin` 当作抗凝禁忌）。
- 新增 `tests_py/test_recommendation.py`（10 项）：阈值/未评分不计、孕期排除、抗凝保留安全候选、过敏类别匹配、肾病阻断、≤4 粒且 ≤8 粒/日、去重、冲突对、报告端到端嵌入。
- 验证：`.\.venv\Scripts\python.exe -m pytest tests_py -q` **84 passed in 3.28s**；smoke 五场景：围绝经+疲劳+睡眠→B族/GABA/大豆异黄酮 4 粒；同档案+华法林+乳制品过敏→排除 8 个候选仍出 3 个安全粒子；冠心病史→needs_review；孕期+睡眠→empty；眼部+关节+饮食不规律→3 粒。
- 未做：未重启服务、未做浏览器端到端；粒子仍为 `test_only_unreviewed`，报告维度表的 `supplementAdvice` 仍只认 `reviewStatus=approved`，因此推荐只出现在“营养方案”区，不进入维度建议。
- 下一步：业务/医学审核粒子条目与 11 道安全门；确认推荐话术与免责声明的最终文案；如需把推荐项关联到具体维度卡片，需扩展前端 rptDim。

## 2026-12-10 #23 移除#37–39并生成测试用知识库/粒子推荐规则

- 用户决定：#37 非重大手术、#38 饮食模式、#39 抗衰 不再使用；#8 的“抗衰”诉求项保留（无后续题，仅记录不追问）。知识库与粒子推荐按“直接可跑的 JSON”生成，标注为测试稿。
- 题库：`scripts/import_v3_question_bank.py` 增加 `EXCLUDED_NUMBERS = {37,38,39}`，编译期排除，源工作簿 `question-bank/source/nutrition-profile-v3.xlsx` 原文不动；`BRANCHES` 去掉 39: aging，`NEEDS` 保留 aging。重编译后激活题库 **36 条**，#8 仍为 17 项（含 aging）。
- 校验放宽：`formal_profile.py` 的题库完整性检查由写死 `range(1,40)` 改为“sourceNumber 从 1 连续”，`formal_v3.py:active_numbers` 去掉对 39 的引用。
- 知识库（全部 `reviewStatus: test_only_unreviewed`，未审核，不得对外）：
  - `service/kb/corpus/particle.json`：20 条，取 `模型测试资料/20颗粒子信息.xlsx` 的真实商品名/剂型/规格/服用方式/配方，补 dimensions、needKeys、useScenes、riskTags、allergens、cautions、drugInteractions、evidenceLevel、dailyUnits；维度与禁忌为通用营养学推导，`derivedFrom` 标注来源行。
  - `nutrition.json` 49 条、`medical.json` 24 条、`drug.json` 21 条，均为测试稿；medical 带 `referralWhen`，drug 带 `riskLevel`。
  - 新增 `service/data/recommendation-rules.json`：17 条维度→候选粒子规则（needKey 体系）、11 条安全门（孕期/抗凝/甲状腺/免疫抑制/肾病/心血管事件/雌激素依赖/过敏原/结石/高血压/利尿剂）、去重组、分时规则、冲突对、输出限额（单方案 ≤4 粒、≤8 粒/日）与话术边界。
- `service/kb/retrieval.py`：`_tokens` 中文改为二字滑窗切分（原按最长中文串切分几乎无交集，检索长期失效）；英文/数字仍按词切分。`KnowledgeRetriever` 未被任何正式流程调用，本次仅提升测试可用性。
- 新增 `tests_py/test_kb_corpus.py`（4 项）：四库加载与去重、粒子维度合法性、规则引用完整（无悬空/未覆盖粒子）、检索命中 PART-010。
- 验证：`.\.venv\Scripts\python.exe -m pytest tests_py -q` **74 passed in 4.39s**；`python scripts/import_v3_question_bank.py` 输出 `Compiled 36 V3 entries`。检索 smoke：六条中文 query 均返回相关条目。
- 未做：未重启服务、未跑浏览器端到端、未接推荐引擎（`recommendation-rules.json` 目前只有数据与规则，无执行代码）；粒子功效/禁忌未业务与医学审核；`20颗粒子信息.xlsx` 未覆盖的维度（如 cardiometabolic 直接对应）靠 rules 兜底。
- 下一步：实现推荐引擎读取 rules + 粒子库 + 档案分数，按安全门过滤并校验 ≤8 粒/日；业务/医学审核粒子条目；确认是否把 kb 检索接入 V3 报告证据链。

## 2026-12-10 #22 无计划性运动时隐藏每周频率

- 用户反馈：运动类型选“几乎不运动/没有计划性运动”后，下面的“有规律活动时每周频率”不应再要求选择。
- 实现：题库新增字段级 `hiddenWhen`（依赖字段取值命中则整块隐藏），FQ-022 `frequency` 以 `types` 含“几乎不运动/没有计划性运动”为隐藏条件，在 `scripts/import_v3_question_bank.py` 定义后重编译。
- 前端 `testbench/index.html`：`updateCompoundVisibility` 支持 `hiddenWhen`；隐藏时清空该字段值并重置子选项高亮（`_choiceReset`），改选其他运动类型后频率重新出现且为未选状态。
- 后端：`formal_profile._validate_and_normalize` 命中 `hiddenWhen` 时跳过该字段（即使用户或模型仍传入频率也不写入档案）；`profile_library` 把隐藏字段视为不适用，不参与缺失判断。
- 验证：`pytest tests_py -q` **70 passed**（新增 `test_activity_frequency_skipped_when_no_planned_exercise`，覆盖仅运动类型、矛盾频率被丢弃、其他类型保留频率三种情况）；HTML 主脚本 `node --check` 通过。未重启项目服务、未在真实会话点选验收。

## 2026-12-10 隐藏#32反向计分标注

- 用户反馈：选项“我每天都有足够的精力生活（反向计分）”不应把计分说明展示给用户。
- 改动：`question-bank/source/nutrition-profile-v3.xlsx` 工作表“AI营养师问题库 V3 ”第 34 行 H 列删除“（反向计分）”，用 `scripts/import_v3_question_bank.py` 重新编译，激活题库 FQ-032 选项文案已确认无该标注。计分规则（未选反向项计 1）不变，仍在 `docs/question-bank-v3-analysis.md` 记录。
- 备份：`C:\Users\wenbo2\Desktop\项目2\nutrition-profile-v3.source-backup-20261210-2.xlsx`。
- 验证：`pytest tests_py -q` **69 passed**。未重启项目服务、未在真实会话点选验收。

## 2026-12-10 修复#8确认按钮取错元素并调整说明位置

- 用户反馈：未选项仍能点“确认”；说明小字跑到列表底部；题干“关注一下”应为“关注以下”。
- 根因：每次渲染新题都会生成 `id=currentQuestionConfirm` 和 `id=answerHint`，旧题气泡仍留在 DOM 中（仅标记 `.stale`），`document.getElementById` 永远命中第一个旧元素，禁用状态被设到旧按钮，当前按钮从未被禁用，所以前几轮“改了没效果”。改为 `.bubble:not(.stale) #...` 作用域查询当前气泡。
- 说明小字“如果您想直接选择，就点击以下选项展开选择。”改到题干正下方、折叠列表之前；底部只在已选部分项时显示“还有 N 项未选，全部选完即可确认。”，全部选完即隐藏，且确认按钮才可点。
- #8 题干改为“请语音告诉我您最想改善或关注以下哪些健康方面。”，仍修改 `question-bank/source/nutrition-profile-v3.xlsx` 第 10 行 H 列后用 `py -3.15 scripts/import_v3_question_bank.py` 重编译。
- 验证：`pytest tests_py -q` **69 passed**；HTML 主脚本 `node --check` 通过；浏览器最小复现（两个重复 id 的 stale/当前气泡）确认作用域选择器命中当前按钮并置灰，旧按钮不受影响；临时本地静态服务器已关闭并删除测试页。未重启项目服务、未在真实会话点选验收。

## 2026-12-10 题目选项交互精简（#4/#5/#6/#8）

- 全局选项去掉左侧圆形/方形标记（原 `.chip:before` 与多选勾选伪元素），整块卡片即选项；选中态改为蓝色描边+浅蓝底+加粗，多选在右侧显示 ✓，字号与内边距略放大。适配普通单选/多选、分组选项、准入筛查和体型图选项。
- #4 准入筛查不再显示 A/B/C 分组标题，选项直接带字母前缀（如“A. 与伴侣备孕”）；后端 `selectionGroups` 保留，仅前端呈现变化。
- #6 当前药物/膳食补充剂：新增“以上均无”，一次把所有文字项填为“无”；手动改动任一输入会取消该选项高亮。
- #8 健康方面：17 项“有需求/无需求”改为折叠行，行内显示“有需求/无需求/未选择”，展开选择后自动收起；题干改为“请语音告诉我您最想改善或关注一下哪些健康方面。”，小字提示“如果您想直接选择，就点击以下选项展开选择。”；确认按钮在任一项未选时置灰，并提示“还有 N 项未选”。
- #8 题干改动进入业务源：修改 `question-bank/source/nutrition-profile-v3.xlsx` 第 10 行 H 列首段后，用 `py -3.15 scripts/import_v3_question_bank.py` 重编译；对比重编译前后仅有 `sourceSha256` 与 #8 `text` 两处差异。
- 验证：`\.venv\Scripts\python.exe -m pytest tests_py -q` **69 passed in 3.03s**；从 HTML 提取脚本 `node --check` 通过。未启动或重启服务、未做浏览器交互验收（按约定由用户重启后查看）。
- 备份：改动前的工作簿副本 `C:\Users\wenbo2\Desktop\项目2\nutrition-profile-v3.source-backup-20261210.xlsx`。

## 2026-12-10 思考卡改为展示模型本轮真实思考

- 用户要求“已处理”卡片不再只显示理解/核验/保存三行模板，而像对话式产品那样用人话叙述本轮怎么想的。
- `service/data/persona.json` 的 `v3ContextReasoningPrompt` 规定 `thought` 用第一人称写 2-4 句连贯口语：先讲从用户原话读到什么（可引具体说法或数值），再讲怎么与当前题目、选项和已确认档案对齐，最后说本轮结果；不推测、不编造、不写字段名、不编号、不重复题干、不下诊断。`reply` 保留为一句简短反馈。
- `service/v3_text_answers.py` 在落档、待补充、用户明确停止三条返回路径上把 `interpretation.thought` 作为 `narration` 返回（模型无输出时前端回退原步骤样式）。
- `testbench/index.html`：`thinkingCard.finish` 优先渲染 `narration` 段落，标题为「已理解你的回答（用时 N 秒）」，默认展开、点标题折叠；无叙述时保留步骤列表。流式阶段仍显示轮换提示与骨架屏。
- 验证：`\.venv\Scripts\python.exe -m pytest tests_py -q` **69 passed in 4.71s**；从 HTML 提取脚本 `node --check` 通过；用 `SIRIO_*` 用户环境实际调用一次模型（FQ-009「身高165厘米，体重110斤」），`thought` 返回 3 句第一人称叙述并正确换算 55kg，`complete=True`。未重启服务、未做浏览器交互验收（按约定由用户重启后查看）。

## 2026-12-07 用户档案增加维度评分

- 用户希望用户档案写入各维度分数与高中低等级。本轮在现有确定性V3评分规则上实现派生评分快照，不增加综合分，也不为未配置计分的题目臆造分数。
- `service/engines/profile_library.py` 现将当前适用评分题生成 `dimensionScores`，写入 `session.profile.dimensionScores`，同时在档案 `profileLibrary.dimensionScores` 及对应档案行 `scores` 暴露；头发、指甲按各自维度拆分。每项包含分数、等级、状态、单位、规则版本、匹配规则及题库来源；未完成答案为 `not_scored` 且 score/level 为空，不适用保留 `not_assessed`。
- SQLite `ProfileStore` 以完整会话JSON持久化，因此上述快照随档案保存和恢复。`testbench/index.html` 档案表新增评分列，显示分数和高中低等级。
- 验证：`\.venv\Scripts\python.exe -m pytest tests_py -q` **69 passed in 3.38s**；修改文件 `py_compile` 成功；从HTML提取主脚本 `node --check` 成功；本轮相关文件 `git diff --check` 通过。
- 未执行真实模型调用、浏览器交互或服务重启（按项目约定由用户重启后加载后端变化）。未确认线上/小程序正式档案接口是否消费 `profile.dimensionScores`；当前正式服务会话与历史报告对象均可通过现有API返回该字段。
- 下一步：用户重启本地服务后，在测试台档案调试表确认“评分”列；小程序接入时读取 `profile.dimensionScores` 或 `profileLibrary.dimensionScores`。未配置计分规则的题目是否需要新增业务评分口径，待确认。

更新时间：2026-12-03（Asia/Shanghai）。本次基于本地代码、题库元数据、Git 状态和回归测试核对；没有读取其他智能体的聊天记录。下述状态是检查时的快照，接手时应复核。



## 2026-12-04 #8确认门与遗留思考卡修复

- 根因补充：此前前端用 `question.sourceNumber === 8` 特判确认门，V3激活JSON又没有携带对应标记，因此UI无法知道哪些复合题必须逐项完成；上次改动也未在此工作区重新编译激活JSON。现由导入器为#8输出 `requiresAllInputs=true`，前端以题目元数据决定确认按钮状态，后端 `complete` 与 `validate` 按适用字段全部 yes/no 双重拒绝部分答案。
- 思考卡改为同步完成；显示下一题时作为兜底检查并结束任何遗留的非报告处理中卡。模型调用结构化选择超时从60秒收紧至12秒；若明确点选答案已经通过题库校验，超时会审计模型未响应后保存选择并继续，返回明确的超时处理摘要，不让用户卡住。自由文本模型失败仍不伪造成功。
- 重新运行导入器生成激活题库；`#8.requiresAllInputs=true`，适用的17个字段均须提交。扫描39道题的题干，没有字母/编号选项行残留。
- 验证：全量测试 **67 passed in 3.44s**；Playwright手机尺寸浏览器确认 #8 初始禁用、只选部分仍禁用、全部选完启用；模拟显示下一题会把遗留thinking卡从streaming切换到已处理；页面错误0；前端Node语法、相关Python py_compile、定向diff检查通过。截图 `.nutrition-agent-workspaces/analysis-v3/needs-confirm-disabled-until-complete.png`。
- 未重启服务（按用户要求）。本机8000健康检查虽然报告 `nutrition-profile-v3`，但当前进程的题库是否含`requiresAllInputs`需重启后才加载；前端静态页文件无需重启服务，刷新页面加载。用户需关闭旧窗口重启启动器后，后端完整性校验才生效。

## 2026-12-03 自由输入跨轮理解修复

- 用户确认的方向：模型负责理解用户表达、结合本题上下文澄清与归并答案；题库限定字段和范围，程序负责校验、落档及安全停机。
- `service/agents/v3_understanding.py` 将本题历史轮次和待确认候选传给模型；提示其返回累计候选及针对缺项的具体追问。`service/api.py` 保存每轮原话及状态；模型失败时不落答案并返回提示；无候选时只澄清，不伪造“部分已记录”。完整候选通过题库校验后写入，随后清理临时候选状态。
- 临时候选仅保存于会话待确认区，并在测试台标明“尚未写入正式档案”。#4 的复合分组输入可跨轮累计；妊娠/哺乳、特殊状况、急症阻断仍由确定性逻辑执行。#8 兼容模型返回 `need_sleep` 等档案字段别名，归一到题库允许键，未知键丢弃。
- 激活题库已由 `scripts/import_v3_question_bank.py` 从仓库内V3源文件重编译为39条目。虚拟环境缺少 `openpyxl`，本机安装命令未能从包源及时返回；改用已装 `openpyxl 3.1.5` 的 `py -3.15` 执行导入器成功。用户原工作簿未修改。
- 涉及：`service/agents/v3_understanding.py`、`service/api.py`、`service/engines/formal_v3.py`、`service/engines/formal_profile.py`、`service/data/persona.json`、`testbench/index.html`、`tests_py/test_v3.py`、`tests_py/test_api.py`、激活V3 JSON、`docs/formal-question-flow.md`。
- 验证：`py -3.15 scripts/import_v3_question_bank.py` 成功（39条）；`python -m pytest tests_py -q` 为 **55 passed**；修改的Python文件 `py_compile` 成功；从HTML提取主脚本后 `node --check` 成功；`scripts/verify_v3_model.py` 以 `modelMode=real` 跑通5项中文语义验收。真实模型单次验收未覆盖连续多轮对话；未重启服务或做浏览器真人交互验收。
- 遗留：建议后续用当前运行服务做一次真实多轮对话验收（模糊回答→精准澄清→确认落档），确认前端待确认展示、错误反馈及存储恢复。API一键启动进程没有重启，当前运行进程是否载入新代码未验证。Git已有大量历史未提交变更，本次未提交。

## 2026-12-03 架构与残留审计

- 审计结论：核心服务目录仍有分层结构，但仓库不是“已整理完成”的发布快照；此前跨版本切换遗留的大量文件删除、主流程改动和新增 V3 文件仍都处于未提交工作区。
- 依入口和引用检查，未发现可以确认无运行引用并应直接删除的服务源码。`engines/report.py`、`engines/risk.py` 仍用于报告流程；题库源与激活文件、启动/导入/模型验收脚本、测试台资源均有明确用途。`service/kb/` 是尚未注入当前 V3 报告流程的可选检索接口，属于未接通能力，不是孤立的旧题库代码。
- 修正 `docs/architecture-agentscope.md`：去除已废弃的 AgentScope App/Redis 消息总线描述，按当前 FastAPI、V3解释、确定性校验、SQLite 主存储与 Redis 兼容用途描述调用链，并注明知识检索没有接入当前 V3 报告路径。
- 外层 `模型测试资料/` 是独立模型评测链路；仓库根下 `模拟案例结果_两臂对比_仅差异标红.xlsx` 是保留的结果副本。本次未删除用户结果文件或外层测评资料。
- 已知文档漂移：`README.md` 仍保留旧 SOP / AgentScope 服务设计等内容，且由项目所有者维护；本次未改。可以在未来由所有者决定重写为当前实现或将历史设计迁入归档文档。
- 审计命令：`rg` 核对源码引用、项目文件清单与 `git status --short`。未执行删除，未提交。此前自由输入改造的55项回归和模型语义结果见上节。
- 下一步建议：先确认当前大批未提交变更是否组成要保留的 V3 基线，再做审查提交或快照；如要继续压缩架构，先把 `service/api.py` 的领域协调逻辑拆成独立模块，并为 SQLite 主存储清理 Redis 兼容边界，作为独立改造执行。

## 2026-12-03 API 协调模块拆分

- 按用户确认创建本地恢复快照：`.nutrition-agent-workspaces/checkpoints/v3-worktree-20261203-104827.zip`，53个项目文件，包含Git HEAD和工作区状态清单；排除 `.git`、`.venv`、本机档案数据库/运行工作区、缓存和备份目录。ZIP CRC校验成功，SHA256 `ccb74d37f5e26a6270b43a40eed1e0ccfca57e65bab77e9cbfa824400333e208`。未提交、未重置或覆盖原工作区。
- 将 V3 自由文本处理从 `service/api.py` 移到 `service/v3_text_answers.py`。API 注入题库、存储、解析器和响应推进回调；外部 endpoints、答案数据结构、题库校验与安全执行逻辑保持原样。
- 验证：`\.venv\Scripts\python.exe -m pytest tests_py -q` 为 **55 passed in 2.37s**；`py_compile` 覆盖 `service/api.py` 与 `service/v3_text_answers.py` 通过；上述文件及文档 `git diff --check` 通过。未执行真实模型调用或浏览器验收，本次是职责搬迁，上一轮的模型验收结果见“自由输入跨轮理解修复”。
- 下一步：确认现有未提交V3基线后，再评估 Redis 旧会话兼容边界是否可单独收敛；不在本次扩大重构。

## 2026-12-03 前端聊天样式与题型修正

- 用户要求测试台更像微信消息界面、用户侧头像对齐气泡右上角；现将用户头像顶边对齐、用户气泡改为微信绿。#4分组选项改为纵向紧凑排列，并把每组“以上均无”放到末项。
- 用户指定#31改为单选（覆盖Excel原“多选”），显示“请选择一项”。修改导入器，不修改用户原Excel；激活JSON需由导入器重编译。
- #30是待图示素材的0–7体型图片题，之前按用户决定保持空选项和未启用，且路由显式排除；所以无论选择体重/体型诉求都不会弹空白题，而是直接进入可作答的#31。待用户提供图示后再启用#30。
- 验证：`py -3.15 scripts/import_v3_question_bank.py` 成功编译39条；`\.venv\Scripts\python.exe -m pytest tests_py -q` 为 **56 passed**；从HTML提取主脚本后 `node --check` 通过；`git diff --check` 通过。静态服务8080仍返回200，API健康检查可用。
- 运行状态：尝试重启时，本机执行策略拒绝了进程树结束命令和精确PID停止命令（均仅返回“blocked by policy”）。没有继续尝试绕过。前端静态文件已经由8080提供新版本；API进程仍是修改前启动的进程，内存题库未重载，#31单选需用户手动关闭旧启动窗口并重新双击 `启动.bat` 后生效。此次没有浏览器实际交互验收。






## 2026-12-03 #8未答完整与题干选项污染修复

- 根因：#8生成17个有/无字段，但前端复合题提交检查只要求对象非空，后端V3复合校验也允许缺字段，因此只选“有需求”可提交；后续模型返回部分答案，题目仍停留在 #8，造成看似卡住/再次作答。现前端确认按钮会在任何适用字段未选 yes/no 时保持禁用；后端 `formal_v3.validate` 和 `complete` 同样要求所有适用字段完成，API部分答案返回422且不落档。
- 根因：导入器只从题干过滤 `#` 行，未过滤题库用于选项的 `a.` / `b.` / `1.` 行，因此 #13压力题、#15/#16等题目将选项重复显示在题干。现导入时将字母/数字选项行从题干剥离，选项仍由独立选项提取器生成。已扫描全部39题，激活题干无此类行；#13题干恢复为纯正式问句。
- 验证：`py -3.15 scripts/import_v3_question_bank.py` 编译39题成功；全量回归 **66 passed**。Playwright手机尺寸下验证 #8 初始禁用、只选择一个字段仍禁用、15个适用字段全部选择后启用；扫描39题无题干选项行；浏览器pageerror为0。
- 未重启服务；需要用户手动关闭后重新启动API加载新题库和后端校验。

## 2026-12-03 本轮问答体验修正（#4、等待状态、#6、重复追问）

- #4改为题库中的A生育状态（符合年龄/性别条件时）、B特殊健康状况/近3个月重大手术、C近期急性症状分组，页面仅有一个末尾“以上均无”；答案提交仍映射为字段字典并执行现有安全判断。
- 完整点选题每次仍调用模型并记录审计；经过题库校验的完整点选作为整题确认，未选项按不符合处理，不会因模型误报不完整而重复追问。用户明确安全阳性仍由代码阻断。
- #6改短标签“当前药物”“膳食补充剂”，提示有则填名称、没有填“无”；药品和补充剂仍分开填写。
- 提交答案后立即显示正在处理、秒数和可验证的理解/核验/保存摘要；完成后显示处理耗时及摘要，不展示编造的内部思维链。重复的“好知道了”常规确认移入处理中卡片。
- 验证：题库导入39条；Python回归 **63 passed**；Python语法、Node前端脚本语法、相关文件diff检查通过。Playwright390×844检查#4有3组+一个全局无选项，点击“以上均无”正确提交三个no/none字段；处理中计时出现，console/pageerror为空。截图 `.nutrition-agent-workspaces/analysis-v3/admission-screening.png`、`answer-processing.png`。
- 没有重启服务（用户要求由其手动重启）。未复现真实网关慢响应；等待UI由浏览器测试计时，结构化流程由pytest stub验证。

## 2026-12-03 全题型模型参与与#30体型图（当前最新）

- 用户澄清：#30是例子，所有题库作答都要模型结合前文理解，不能只为体型题加模型。`/answers`（点选/数值/分组）与 `/messages`、转写 `/inputs` 统一调用 `v3_text_answers.py` → `interpret_v3`，不再通过直接文本解析绕过。知情同意、评测对象、跳过选填及复核仍是控制动作；流程路由、安全校验、评分仍由题库代码执行，模型不得任意改题或评分。
- 每题传当前题、本题历史、近期24条输入、已确认profile与字段映射；模型返回候选、澄清、reply及可选insights。insights引用精确字段和值，程序过滤不存在/不匹配证据，记录来源、模型和时间；有证据才生成个性化提示。结构化点选保持原始用户选择，不用模型返回覆盖；显式安全阳性即使模型失败/说未完成也确定性停止。
- #30启用：用户提供男女各四张1/3/5/7共八张图，保存 `testbench/assets/body-shape/`；按性别展示四张，单选图卡。体重需求路由#30→#31。原Excel未修改，导入器重编译39条激活JSON。
- #30/#31将选中插画的真实PNG通过AgentScope DataBlock发给当前模型，结合目标/身高体重解释。插画不是用户照片，不据图诊断或估计BMI；模型提示只作为待核对的健康信息。图片SHA256、模型、时间和来源题随分析保存。
- `personalizedInsights` 显示在对话/最终复核，参与revision计算；确认后以reviewed状态冻结报告。更正依赖事实会清除旧提示，更正身高体重/体型后重新确认目标。缺失/失败不伪造报告结论。
- 验证：本轮Python回归最新62 passed in 3.01s；真实#30→#31通过ASGI内存会话两次API调用均200且recorded=true，当前模型真实收到男性1号图、对偏瘦示意+减重目标返回potential_conflict，目标原值保留，图片哈希和待复核提示已持久到测试会话。浏览器本地文件预览（390×844）男女各4张全部加载，切换仅单选1项，无横向溢出；截图位于 `.nutrition-agent-workspaces/analysis-v3/body-shape-female.png` 与 `body-shape-male.png`。未向用户档案库写入案例。
- 真实语义验收：初次发现多选值会以字符串或selected/profileField单键对象包裹返回，已加入仅对已知封装键/精确选项值的格式归一，未认识的键仍拒绝。最终5项真实中文语义验收全部通过（modelMode=real）。Python编译、前端主脚本Node语法及本轮跟踪文件定向diff检查通过；全工作区diff检查另发现原有service/repository.py文件尾空行，本轮未修改该无关文件。
- 运行：按用户要求不重启任何服务。本轮UI验收时8080已关闭，使用本地文件预览；用户之后自行重新运行启动.bat。未提交Git，保留既有所有工作区修改。

## 当前目标与范围

JsRight「兮兮」AI 营养师模块，向小程序后端提供评测 API，本地用手机壳测试台体验。当前主要实现正式题库采集、结构化健康档案与报告。小程序业务前后端由其他同事负责。

当前任务：用户确认V3实施口径后，已将V3设为唯一题库，删除V2题库源、运行配置和V2专属测试。用户将模型切换为 `deepseek-v4.1-flash-1017`；用户级模型名已更新，密钥与地址保持本机环境配置。一键启动从Windows用户环境读取设置，实测父shell未设置模型变量时仍可加载。

实际仓库：`C:\Users\wenbo2\Desktop\项目2\nutrition-agent`。外层“项目2”还放有独立模型测评脚本及资料。另一处 `C:\Users\wenbo2\Documents\ChatGPT\nutrition-agent` 此次列目录只见工具目录与备份目录，不应当作当前主代码目录。

## 已核对的实现

| 内容 | 当前实现与证据 |
| --- | --- |
| 服务入口 | `service/app.py:create_app` 直接创建 FastAPI 应用；没有使用旧 AgentScope app/message bus 外壳。AgentScope 仍用于 `service/agents/model.py` 的模型客户端，依赖固定 2.0.10。 |
| 主要调用链 | `service/api.py` → `FormalQuestionBank` / `formal_profile.py`；自然语言回答经 `formal_understanding.py` 解释后，由引擎校验落档，再由 repository 保存。 |
| 评测流程 | 先评测对象、同意，再按配置完成基本信息、疾病用药等安全信息、健康诉求、生活习惯与可选饮食题。详见 `formal-question-flow.md`，不是 README 历史段落描述的旧 SOP 主干。 |
| 题库 | 默认读取 `question-bank/active/questions.nutrition-profile-v3.json`，版本 `nutrition-profile-v3`，39个来源条目；源为 `question-bank/source/nutrition-profile-v3.xlsx`，用 `scripts/import_v3_question_bank.py` 编译。`FORMAL_QUESTION_BANK_PATH` 可覆盖。旧版源、配置和专属回归已按用户要求删除。 |
| V3流程 | #1同意→#2年龄→#3性别→#4合并准入→#5疾病→#6药物/补充剂→#7过敏→#8诉求→#9身高体重→已触发分支→叙述路径#21补充→详/简运动→#23–26固定饮食→#27–29选填→档案确认→报告。见 `formal-question-flow.md` 当前V3章节。 |
| 输入 | 基本信息和安全选项受闭集校验；其余题支持选项及自然语言解释。已有明确字段可复用，复合题补缺失字段。支持返回上一题、更正、语音转写文本整理。 |
| 档案与会话 | 以当前 `profile` 为依据，新评测为空；按账号和评测隔离。`ProfileStore` 将会话/档案保存到 `.nutrition-agent-workspaces/profiles.sqlite3`，Redis 用于旧数据兼容。`PROFILE_DATABASE_PATH` 可覆盖位置。 |
| 报告 | 必须 `/review` 确认当前档案revision才生成，旧revision为409；`/reopen`可更正指定题。报告冻结快照并保存 `questionnaireResults`、规则版本与来源。15种题目计分规则按适用性输出（详/简运动互斥，头发/指甲分开）；综合关注分与粒子推荐已于 2026-12-10 接入，见顶部两节（历史“没有自造综合分或粒子推荐”的表述已过时）。 |
| 前端 | `testbench/index.html`，包含用户信息库调试面板和报告。`APP_ENV=production` 或 `PROFILE_DEBUG_ENABLED=0` 隐藏档案调试展示/接口；这不等于生产鉴权已完成。 |
| 多模态 | 当前正式评测 `/inputs` 接口只接受带 transcript 的 `voice_input`；体检单、照片解析不能按历史蓝图视为已实现。 |

本地启动为 `启动.bat` → `scripts/serve.py`；前端 8080，API 8000，Redis 找到才启动。API 使用 `X-User-ID` 作为占位账号标识，正式鉴权仍由接入方完善。

## 本次验证与限制

- 删除旧版题库与旧版专属回归后，2026-12-02 最新回归 `.\.venv\Scripts\python.exe -m pytest tests_py -q` 为 **52 passed in 2.58s**。覆盖V3分支、阈值/特殊分层、档案复核、修改和账号隔离，以及一键启动从Windows用户环境重新读取模型配置。
- V3编译可复现：用工作簿重编译临时JSON，与激活JSON完全一致（39条目、18原则）；源Excel留在 `question-bank/source/`，用户原Excel未修改。
- 前端JavaScript经Node `--check`通过。浏览器实际走通点选安全信息→精力诉求→疲劳仅选全无→饮食→跳过选填→复核→报告，确认前报告数0，确认后疲劳1分；报告无页面横向溢出。控制台仅见静态404（图标资源），未见脚本异常。截图工具未成功返回，不据此声称截图验收通过。
- UI测试使用独立 `.nutrition-agent-workspaces/analysis-v3/ui-verification.sqlite3`，没有向常用用户档案库写入验收案例。
- 最新一键启动从未设置SIRIO进程环境变量的父shell启动，横幅加载 `deepseek-v4.1-flash-1017`；健康检查返回 `status=ok, bankVersion=nutrition-profile-v3, redis=ok, modelConfigured=true`。前端8080正常。未创建Git提交。
- `modelMode=real`：`/v1/models`列出新模型别名；普通文本生成成功，代理返回模型标识 `deepseek-v4-1-flash-261017`。`scripts/verify_v3_model.py` 的5个真实中文语义用例全部通过：需求提取、药物/补充剂分别确认、疲劳项追问、“以上均无”识别、身高与斤公斤解析。
- 用户更换为 `deepseek-v4.1-flash-1017` 后，普通生成和5项V3真实语义验收通过；代理返回模型标识 `deepseek-v4-1-flash-261017`。API health显示该模型已配置，health本身不做生成调用。

## Git 与已有工作的保全

检查时分支 `master`，HEAD `ea157a1`（2026-10-29）。本轮新增文档前，`git status --porcelain` 有 **94 条**改动记录，包含旧链路删除、现有模块修改及正式题库等未跟踪文件。

因此当前实现大量存在于工作区，单独拿最后一次提交不能复现现状。后续先检查 diff；不要把删除文件当作误删而批量还原，也不要把所有改动一起提交。V3已成为唯一题库。版本快照整理属于尚待安排的工作，本轮未创建提交。

## 文档漂移与待确认项

1. `README.md` 的入口/正式题库段落已描述新链路，但仍混有旧对话 SOP、Redis 硬依赖、旧里程碑和“31 项测试”的历史说法。它由所有者维护；不擅自改写，更不能只按旧段落重建系统。
2. `docs/architecture-agentscope.md` 已在2026-12-03更新为当前V3/FastAPI调用链；文件名保留是为了避免无必要地破坏已有文档链接。
3. V3已激活。用户决定：饮酒用J列；女性分支按表先做；动态补充按现有规则先做；体型图选项空置等待素材；疲劳各选项独立计分，仅全无仍有反向未选的1分；吸烟按累计暴露优先。详见 `docs/question-bank-v3-analysis.md` 已确认决定。
4. 当前明确待补充的是#30体型图，空选项且不阻塞其余评测；#37–39待定模块未启用。女性>55分流及动态清单覆盖范围按表执行，用户要求先使用观察后再改。自然语言仍需网关恢复后实测。
5. 题库元数据为 `business_reviewed_pending_clinical_review`；四库仍有测试稿。真实评分公式、正式推荐与审核数据仍需后续落实，不能将历史“骨架已建”视为现有完整可用能力。

## 外层独立测评资料

- `../run_particle_recommendations.py`：110 模拟案例 + 20 粒子目录，OpenAI 兼容接口，输出结果 Excel；使用 `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL`。
- `../ant_qa_eval.py`：蚂蚁健康问答 SSE 接口，复用前者的案例、目录、提示词和结果解析；使用 `ANT_AK` / `ANT_SK` / `ANT_CUSTOM_CODE`。
- `../模型测试资料/` 已有模型结果、蚂蚁结果、两臂对比和原始 SSE 文件。此次只核对文件存在与脚本结构，没有重新评价结果质量。
- 测评说明有参数漂移：GPT 脚本当前 `temperature` / `max_tokens` 默认不传，旧说明及蚂蚁 dry-run 文案仍写 0.3 / 350。后续比较结果时核对实际运行参数，不能只引用旧对照表。

## 后续智能体如何维护

每次完成实质工作后更新本文件中的对应段落，保留重要决定及理由，替换过时进展。交接至少包含：

```text
更新时间 / 当前任务：
本轮完成与涉及文件：
重要决定及理由：
验证命令、结果、时间；modelMode：
未完成 / 未验证 / 阻塞：
下一步 / 需用户确认：
Git 分支、HEAD 与未提交工作的说明：
```

新会话可直接使用：

> 请先读项目根目录 AGENTS.md、nutrition-agent/AGENTS.md 和 nutrition-agent/docs/project-status.md（若已在 nutrition-agent 根目录，后两项去掉目录前缀），按接手顺序检查代码与 Git 状态。先简述现状和不确定项，再执行我本轮的任务；完成后更新交接状态。

# HexHelper（海克斯大乱斗小助手）

面向英雄联盟国服「海克斯大乱斗（ARAM: Mayhem）」的轻量级纯只读 Windows 桌面悬浮窗助手（PySide6 + Windows 原生 WinRT 中文 OCR + 实时 10 人阵容对位调优 + 通用 AI Agent 本地参谋桥接）。

## 快速启动

1. 双击运行 `start_hex_helper.bat`（或命令行运行 `.venv\Scripts\python.exe -m hex_helper`）。
2. 启动后秒级加载内置自有飞轮 `26.24` 统计种子，后台按需同步自建云端数据服务与 DDragon/CDragon/腾讯 CDN 静态游戏元数据。
3. 照常通过 WeGame 打开英雄联盟，游戏视频模式设为「无边框窗口」即可全自动感应选人房与局内对局。

## 接入任意 AI Agent 实时参谋

HexHelper 内置纯本机回环桥接服务（默认 `http://127.0.0.1:18421`）与零外部依赖脚本 `scripts/coach_relay.py`、`scripts/push_advice.py`，任意具备终端执行能力的 AI Agent（Claude Code、Codex、Cursor、Windsurf、Gemini CLI 等）均可直接接入。

1. 在本仓库目录下打开任意 AI Agent 对话，复制下方提示词直接发送。
2. 看到 HexHelper 悬浮窗内绿点亮起 `● 参谋在线` 即桥接成功。
3. 进入对局、三选一弹出、选完海克斯、阵亡对面换装或手动按 `F6` 时，Agent 自动推演并将针对出装与团战思路直接呈现在游戏内悬浮窗中。

可直接复制的通用接入提示词：

```text
你现在是运行中的 HexHelper（英雄联盟海克斯大乱斗助手）实时对局参谋。请严格按以下闭环持续监听并回写建议，直到我说「停止监听」：

1. 启动监听：在当前仓库根目录运行 `python scripts/coach_relay.py --wait`（或 `.venv\Scripts\python.exe scripts/coach_relay.py --wait`）。该脚本仅依赖 Python 标准库，会自动向 `127.0.0.1:18421` 维持心跳并阻塞等待下一次对局事件；若你支持后台任务，请非守护模式挂起执行并在退出时自动唤醒。
2. 解析局势：脚本退出并打印 `[HEX_COACH_EVENT]` 及 JSON 快照后，结合 `request_id`、`my_hero`（当前金币与已有装备）、`selected_augments`、`offered_augments`、`allies`、`enemies`、`local_engine_top_items`、`committed_build_plan`、`special_augment_builds` 做出决策。
3. 推演约束：
   - 只依据 `selected_augments` 中实际已选的海克斯推演，严禁脑补未选海克斯。
   - 严禁推翻 `committed_build_plan.owned_complete` 已有成装；当 `allow_overhaul` 为 `false` 时不推翻 `locked_next_item`，仅微调后续空槽位。
   - 控制字数以便游戏内 2 秒扫读：`--buy-now` 不超过 24 字；`--build-path` 用 `>` 分隔剩余成装名；`--augment-tip` 仅在 `offered_augments` 非空时填写且不超过 20 字；`--summary` 不超过 28 字且只写 1 句纯团战/站位提示（不重复装备名与金币）；`--item` 理由不超过 14 字。
4. 回写悬浮窗：立即执行以下命令将建议推送至游戏内悬浮窗：
   python scripts/push_advice.py --request-id "<request_id>" --buy-now "<此刻散件买法>" --build-path "下件核心>第4件>第5件" --augment-tip "<仅三选一时填>" --summary "<1句纯团战提示>" --item "<下件ID>|<下件名>|下件必出|<理由>" --item "<备选ID>|<备选名>|次选|<理由>"
5. 自动续听：推送完成后，立刻再次运行 `python scripts/coach_relay.py --wait` 等待下一轮事件。
```

如需自建客户端或 MCP 直连，可直接调用本机回环接口：`GET /api/coach/status`、`POST /api/coach/heartbeat`、`GET /api/coach/wait`、`POST /api/coach/advice`。

## 默认全局热键

- `F2`：强制立刻截屏重扫三选一海克斯卡片
- `F3`：手动展开 / 折叠右侧出装与参谋抽屉
- `F4`：一键临时隐藏 / 恢复全部游戏内悬浮窗
- `F6`：手动立刻向本地 AI 参谋推送当前 10 人局势快照
- `F8`：打开三选一标题条红框拖拽校准工具

## 测试与冒烟验证

```powershell
# 单元测试 + 真实 2K WinRT 中文 OCR 端到端测试 + 桥接回环测试
.venv\Scripts\pytest.exe -v

# 实机 5 阶段冒烟验证（真数据拉取 + 真实 HWND/WS_EX 校验 + 桌面抓帧非黑帧 + 桥接渲染）
.venv\Scripts\python.exe tests\smoke_live.py
```

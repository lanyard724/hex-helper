# HexHelper（海克斯大乱斗小助手）

面向英雄联盟国服「海克斯大乱斗（ARAM: Mayhem）」的轻量级纯只读 Windows 桌面悬浮窗助手（PySide6 + Windows 原生 WinRT 中文 OCR + 实时 10 人阵容对位调优 + Antigravity 实时对话参谋桥接）。

## 快速启动

1. 双击运行 `start_hex_helper.bat`（或命令行运行 `.venv\Scripts\python.exe -m hex_helper`）。
2. 启动后秒级加载内置自有飞轮 `26.24` 统计种子，后台按需同步自建云端数据服务与 DDragon/CDragon/腾讯 CDN 静态游戏元数据。
3. 照常通过 WeGame 打开英雄联盟，游戏视频模式设为「无边框窗口」即可全自动感应选人房与局内对局。

## 接入 Antigravity 实时对话参谋

1. 另开一个 Antigravity 对话，直接发送：`开启海克斯参谋监听`（自动触发 `.agents/skills/hex-coach/SKILL.md`）。
2. 看到 HexHelper 悬浮窗内绿点亮起 `● Antigravity 参谋在线` 即桥接成功。
3. 进入对局、三选一弹出、选完海克斯、阵亡对面换装或手动按 `F6` 时，Antigravity 自动推演并将针对出装与团战思路直接呈现在游戏内悬浮窗中。

## 默认全局热键

- `F2`：强制立刻截屏重扫三选一海克斯卡片
- `F3`：手动展开 / 折叠右侧出装与参谋抽屉
- `F4`：一键临时隐藏 / 恢复全部游戏内悬浮窗
- `F6`：手动立刻向 Antigravity 参谋推送当前 10 人局势快照
- `F8`：打开三选一标题条红框拖拽校准工具

## 测试与冒烟验证

```powershell
# 单元测试 + 真实 2K WinRT 中文 OCR 端到端测试 + 桥接回环测试
.venv\Scripts\pytest.exe -v

# 实机 5 阶段冒烟验证（真数据拉取 + 真实 HWND/WS_EX 校验 + 桌面抓帧非黑帧 + 桥接渲染）
.venv\Scripts\python.exe tests\smoke_live.py
```

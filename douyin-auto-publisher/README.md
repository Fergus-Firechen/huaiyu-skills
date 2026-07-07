# douyin-auto-publisher · 抖音自动发布技能

把本地视频**一键发到抖音**，自动配文案、自动取第一帧当封面、支持定时发布，还能**在微信里发一句话远程触发**（AI 帮你写好文案 → 你回「发」→ 它就发）。发布前有人工审核门，绝不替你瞎发。

给内容创作者、带货主播、做视频号矩阵的人——把"上传+配文案+设封面"这件天天重复的事交给 AI。

---

> **平台**：目前脚本按 **Windows** 写（路径用 `C:\`、venv 在 `.venv\Scripts\`、连本机 Chrome.exe）。Mac/Linux 需自行把路径与 `Scripts/`→`bin/` 调整一下，核心逻辑通用。

## 🤖 给正在帮我安装这个技能的 AI agent

你好。如果用户把这个仓库交给你、让你装好它，**照下面做就行**（大约 5 步，边做边把每步结果告诉用户）。
**注意：第 4 步起所有 `python` 都指第 2 步建的那个 venv 解释器**（Windows 下即 `.venv\Scripts\python.exe`），别用全局 python，否则 `import patchright` 会失败。

1. **确认环境**：需要 `python`（3.10–3.12）、`git`、以及本机装了 **Chrome 浏览器**。缺哪个先让用户装。
2. **装发布引擎 social-auto-upload**（本技能当库调用它，不改它）：
   ```bash
   git clone https://github.com/dreammis/social-auto-upload
   # 建个 venv 并把它装进去（会带上 patchright、opencv 等依赖）
   uv venv .venv --python 3.12
   uv pip install --python .venv/Scripts/python.exe -e ./social-auto-upload
   uv pip install --python .venv/Scripts/python.exe openpyxl   # fab_find 用（可选功能也建议装）
   ```
   > 没有 `uv` 就用 `python -m venv` + `pip install -e`。sau 若无 `conf.py`，`cp social-auto-upload/conf.example.py social-auto-upload/conf.py`。
3. **填配置**：`cp config.example.json config.json`，把里面的路径按用户的机器填好——尤其 `video_dir`（收件夹）、`sau_root`（上一步 clone 的路径）、`chrome_profile`（给抖音用的独立 Chrome 数据目录，随便一个空目录）。字段说明见下方「配置」。
4. **首次登录**：跑 `.venv\Scripts\python.exe scripts/publish_douyin.py status`。它会自动拉起那个专用 Chrome；**让用户在弹出的窗口里扫码登录抖音创作者中心**（这一步只有人能做，你替不了）。再跑一次 status 显示「已登录」就绪。
5. **开始用**：读 `SKILL.md`，那是完整的发布工作流（定位视频→写文案→审核→发布）。以后用户说"发抖音/把XX发了"，你按 SKILL.md 走（命令里的 `python` 都用 `.venv\Scripts\python.exe`）。

装完提示用户：`config.json` 里有他的本地路径和登录态相关配置，**已被 .gitignore 排除，不会误传到公开仓库**。

---

## 它能干什么

- **本地视频 → 抖音**：CDP 接一个常驻的专用 Chrome（真浏览器、真登录态，稳），调 social-auto-upload 完成发布页所有操作。
- **自动文案**：可选接本地 FAB 产品资料库，基于真实卖点写标题/正文/话题；也支持你直接给文案。
- **自动封面**：默认抠视频第一帧当封面（OpenCV，不用装 ffmpeg，中文名不乱码），渐入黑场自动跳过。
- **定时发布**：`--schedule`，自动校验抖音的 2 小时~14 天范围。
- **两阶段 + 审核门**：`prepare`（备料截图）→ 人审 →`go`（点发布）。人不在电脑前时，把文案发回微信、你回「发」再发——**永远人点头才发**。

## 配置（config.json）

| 字段 | 说明 |
|------|------|
| `video_dir` | 收件夹：剪好的成品视频放这里 |
| `chrome_exe` | Chrome 可执行文件路径（默认 Program Files 下的标准位置） |
| `chrome_port` | 专用 Chrome 的 CDP 调试口，别和别的占用冲突（默认 9334） |
| `chrome_profile` | 专用 Chrome 的独立数据目录（存抖音登录态，随便给个空目录） |
| `sau_root` | social-auto-upload 仓库克隆到的路径 |
| `fixed_tags` | 每条必带的固定话题（如你的品牌词），数组，不带 # 号；不需要就留 `[]` |
| `fab_dir` | 本地 FAB 产品资料目录（可选）；留空则用技能目录下的 `fab/` |

## 用法

装好后，对你的 AI agent（Claude Code / 其他支持 skill 的桌面 agent）说：

- 「发抖音，把 XX 发了」→ agent 定位视频、写文案给你看、你点头、发布。
- 「把 XX 定时后天晚上 6 点半发」→ 同上，带定时。
- 远程：在微信里给你的桌面 agent 发「把 XX 发了」→ 它把文案发回微信，你回「发」→ 发布。

底层命令（agent 会自己调，你一般不用手敲）：
```bash
python scripts/publish_douyin.py status                      # 登录实检
python scripts/find_video.py "关键词"                         # 按名定位视频
python scripts/fab_find.py "关键词"                           # 查产品卖点（可选）
python scripts/publish_douyin.py prepare --file V --title T --desc D --tags a,b [--schedule "YYYY-MM-DD HH:MM"]
python scripts/publish_douyin.py go                           # 审核后点发布
```

## 依赖 & 边界

- 依赖 [social-auto-upload](https://github.com/dreammis/social-auto-upload)（发布页 DOM 操作，社区维护）。抖音改版导致失败时 `git pull` 跟上游修复。
- 抖音没有对个人开放的自动发布 API，所以走浏览器自动化 + 真登录态；量小、人审、真 Chrome，风险最低档但不为零。
- 只做「发布」。视频剪辑、跨平台分发、数据台账不在本技能内。

## License

MIT。随意使用/修改/分发，署名保留即可。

---

## 关于作者

本技能由 **生活的艺术家怀玉** 打磨并开源。

觉得好用，欢迎关注我的微信公众号「**生活的艺术家怀玉**」——我在那里聊 AI 工具、内容创作和自动化，帮普通人把重复劳动系统性地交给机器。你的一个关注，是对开源最好的鼓励 🙌

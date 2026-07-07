# -*- coding: utf-8 -*-
"""配置加载：把路径/端口/固定话题等从代码里剥出来放进 config.json，
让这套技能不写死在某一台机器上——换台电脑改 config.json 即可，脚本不动。

查找顺序：环境变量 DYPUB_CONFIG 指向的文件 > 技能根目录下的 config.json。
缺失或没填必需项时报可读错误，指向 README 的「安装」一节。
"""
import json
import os
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent

_DEFAULT = {
    "video_dir": "",                       # 收件夹：剪好的成品视频放这
    "chrome_exe": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "chrome_port": 9334,                   # 专用 Chrome 的 CDP 调试口（别和别的占用冲突）
    "chrome_profile": "",                  # 专用 Chrome 的独立 profile 目录（存抖音登录态）
    "sau_root": "",                        # social-auto-upload 仓库克隆到的路径
    "fixed_tags": [],                      # 每条必带的固定话题（如你的品牌词），不带 # 号
    "fab_dir": str(SKILL_ROOT / "fab"),    # 本地 FAB 产品资料目录（可选功能）
    "creator_home": "https://creator.douyin.com",
}


def _locate():
    env = os.environ.get("DYPUB_CONFIG")
    if env and Path(env).is_file():
        return Path(env)
    c = SKILL_ROOT / "config.json"
    return c if c.is_file() else None


def load():
    p = _locate()
    if not p:
        raise SystemExit(
            "找不到 config.json。请把 config.example.json 复制成 config.json 并填好你的路径。\n"
            "技能根目录：%s（详见 README 的「安装」一节）" % SKILL_ROOT)
    try:
        user = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise SystemExit("config.json 解析失败：%s" % e)
    cfg = dict(_DEFAULT)
    cfg.update({k: v for k, v in user.items() if v not in (None, "")})
    return cfg


def require(cfg, *keys):
    """校验必需项已填，否则给出可读错误。"""
    missing = [k for k in keys if not cfg.get(k)]
    if missing:
        raise SystemExit("config.json 缺少必填项：%s（详见 README）" % "、".join(missing))


CFG = load()

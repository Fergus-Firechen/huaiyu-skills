# -*- coding: utf-8 -*-
"""按关键词在收件夹（config 的 video_dir）里定位待发视频（发抖音 skill 第1步用）。

微信远程模式尤其依赖它：把"发那个连衣裙"确定性解析到【具体文件】，同名多条时逼停让人选，
不静默选错（文字审核看不出"名字对了但拿错文件"）。

用法：find_video.py 连衣裙
- 唯一命中 → 打印 PATH=<绝对路径>，exit 0
- 同名多条 → 列出候选（不打印 PATH，逼调用方问用户是哪条），exit 3
- 没有     → 提示，exit 2
"""
import sys
from pathlib import Path

from dycfg import CFG, require

EXTS = (".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm", ".flv", ".wmv")  # 对齐 sau 支持集


def _norm(s):
    return s.replace(" ", "").replace("　", "")  # 半/全角空格归一：让"青花瓷套装"能匹配"青花瓷 套装"


def main():
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        raise SystemExit("用法：find_video.py <关键词/款名>")
    require(CFG, "video_dir")
    VIDEO_DIR = Path(CFG["video_dir"])
    q = _norm(sys.argv[1].strip())
    if not VIDEO_DIR.is_dir():
        raise SystemExit("收件夹不存在：%s（检查 config.json 的 video_dir）" % VIDEO_DIR)
    # 只看收件夹顶层的视频文件；切片\、已发\ 等子目录天然被 is_file() 排除
    hits = [f for f in VIDEO_DIR.iterdir()
            if f.is_file() and f.suffix.lower() in EXTS and q in _norm(f.stem)]
    hits.sort(key=lambda f: f.stat().st_mtime, reverse=True)  # 新的在前
    if not hits:
        print("收件夹里没有含「%s」的视频——确认款名写法，或这款可能还没交片。" % q)
        sys.exit(2)
    if len(hits) > 1:
        print("含「%s」的视频有 %d 条，请让用户指明是哪条（新→旧）：" % (q, len(hits)))
        for f in hits:
            print("  - %s" % f.name)
        sys.exit(3)
    print("PATH=%s" % hits[0])


if __name__ == "__main__":
    main()

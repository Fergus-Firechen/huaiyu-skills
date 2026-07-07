# -*- coding: utf-8 -*-
"""抖音发布 runner（两阶段）。

架构：一个专用抖音 Chrome（CDP 调试口 + 独立 profile）常驻管登录态；
     social-auto-upload 当库调用管发布页 DOM 操作（上游仓库一行不改）；
     本脚本只做薄编排。路径/端口/固定话题等全部走 config.json（见 dycfg.py）。

子命令：
  status                    登录实检（顺带自动拉起专用 Chrome）
  prepare --file V --title T [--desc D] [--tags a,b] [--thumbnail J] [--no-cover] [--schedule "YYYY-MM-DD HH:MM"]
                            填好一切→截图→退出（标签页留在浏览器里，等人审核）
  go                        审核通过后：重挂标签页→点「发布」→确认成功→留档
  publish <同 prepare 参数>  prepare+go 一气呵成（全自动模式；跳过审核门，慎用）
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import types
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from dycfg import CFG, require

# cv2：能装真 cv2 就用真的（顺带给"抠第一帧当封面"用）；万一被本机应用控制策略拦了 DLL，
# 就塞个假模块——sau 的 login_qrcode 顶层 import cv2（仅终端二维码解码），而本方案登录走
# 真 Chrome 人工扫码、永不进二维码流程，假的也无妨。
try:
    import cv2 as _cv2
    _HAS_CV2 = True
except Exception:
    sys.modules.setdefault("cv2", types.ModuleType("cv2"))
    _cv2, _HAS_CV2 = None, False

require(CFG, "sau_root")
SAU_ROOT = CFG["sau_root"]
sys.path.insert(0, SAU_ROOT)

from patchright.async_api import async_playwright  # noqa: E402  (sau 的依赖，随 venv 安装)
from uploader.douyin_uploader.main import DouYinVideo  # noqa: E402

# ---- 专用抖音 Chrome（独立 profile、独立端口，别和别的 CDP 占用冲突）----
CHROME_PORT = int(CFG["chrome_port"])
CHROME_EXE = CFG["chrome_exe"]
CHROME_PROFILE = CFG["chrome_profile"]
CDP_URL = "http://127.0.0.1:%d" % CHROME_PORT
CREATOR_HOME = CFG["creator_home"]
UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"
PUBLISH_URL_MARKS = ("content/publish", "content/post/video")  # v1 / v2 发布页
MANAGE_URL_MARK = "creator-micro/content/manage"

STATE_DIR = Path(__file__).resolve().parent.parent / "state"
STATE_FILE = STATE_DIR / "last_prepare.json"
SCREENSHOT = STATE_DIR / "last_prepare.png"

LOGIN_WAIT_SECONDS = 300
UPLOAD_WAIT_SECONDS = 1200  # 收件夹里的成品 90-340MB，上传给足 20 分钟


def log(m):
    print(m, flush=True)


def _chrome_up():
    try:
        urllib.request.urlopen(CDP_URL + "/json", timeout=6)
        return True
    except Exception:
        return False


def ensure_chrome():
    """确认专用抖音 Chrome（config 的 chrome_port 调试口）在；没开就用 chrome_exe + 独立 profile 自动拉起。"""
    if _chrome_up():
        return True
    if os.path.exists(CHROME_EXE):
        log("  抖音专用 Chrome 没开，自动拉起中...")
        try:
            subprocess.Popen(
                [CHROME_EXE, "--remote-debugging-port=%d" % CHROME_PORT,
                 "--user-data-dir=" + CHROME_PROFILE, "--remote-allow-origins=*", CREATOR_HOME],
                creationflags=0x00000008)  # DETACHED_PROCESS：脱离本进程，常驻
        except Exception:
            pass
        time.sleep(7)
    return _chrome_up()


async def _get_context(p):
    browser = await p.chromium.connect_over_cdp(CDP_URL)
    if not browser.contexts:
        raise SystemExit("CDP 连上了但没有浏览器上下文（Chrome 可能刚启动，稍后重试）")
    return browser, browser.contexts[0]


async def _is_logged_in(page):
    """照 sau cookie_auth 的宽松判定：URL 停在 content/upload 且页面无登录标记。"""
    if "content/upload" not in page.url:
        return False
    for marker in ("手机号登录", "扫码登录"):
        if await page.get_by_text(marker).count():
            return False
    return True


async def _goto_upload_logged_in(page):
    """进上传页；未登录则提示人工在窗口里登录，轮询等待。"""
    await page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=90000)
    await page.wait_for_timeout(2500)
    if await _is_logged_in(page):
        return True
    log("!! 这个 Chrome 还没登录抖音创作者中心。")
    log("   请在弹出的【抖音专用 Chrome】窗口里扫码/手机号登录（只需一次，之后长期有效）。")
    log("   登录完成后脚本会自动继续，最多等 %d 秒..." % LOGIN_WAIT_SECONDS)
    deadline = time.monotonic() + LOGIN_WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            await page.wait_for_timeout(5000)
            if "creator-micro" not in page.url or "content/upload" not in page.url:
                await page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=90000)
                await page.wait_for_timeout(2500)
            if await _is_logged_in(page):
                log("   已检测到登录，继续。")
                return True
        except Exception:
            if page.is_closed():
                raise SystemExit("等登录期间标签页被关掉了。重新运行本命令即可。")
            await asyncio.sleep(2)  # 页面短暂不可用时避免热转
    return False


async def _cdp_set_files(ctx, page, selector, file_path):
    """用 CDP 原生 DOM.setFileInputFiles 给 file input 递【本地绝对路径】。

    connect_over_cdp 下 patchright 的 set_input_files 拒绝 >50MB（假定浏览器可能异地，
    要把文件内容走协议搬运）；本方案浏览器恒在本机，递路径让浏览器自己读，零传输无上限。
    （"拒绝 >50MB"是 patchright 1.58.2 的行为，上游升级后可复查是否已放开。）

    抛 RuntimeError（不抛 SystemExit）：重传路径的轮询 except Exception 需要能吞掉它继续等。
    """
    cdp = await ctx.new_cdp_session(page)
    try:
        doc = await cdp.send("DOM.getDocument")
        node = await cdp.send("DOM.querySelector",
                              {"nodeId": doc["root"]["nodeId"], "selector": selector})
        if not node.get("nodeId"):
            raise RuntimeError("没找到文件上传输入框（selector: %s）——页面可能改版。" % selector)
        await cdp.send("DOM.setFileInputFiles", {"files": [file_path], "nodeId": node["nodeId"]})
    finally:
        try:
            await cdp.detach()
        except Exception:
            pass  # session 已随页面挂掉时，别让 detach 的新异常盖住真实错因


def _extract_first_frame(video_path):
    """抠视频第一帧存 jpg 当封面，返回路径；cv2 不可用/读帧失败则返回 None（退回抖音自动取帧）。
    - 用 imencode+Python 写：cv2.imwrite 在 Windows 中文路径会乱码。
    - 第一帧近黑（渐入）时取约 1 秒处，避免黑封面。
    """
    if not _HAS_CV2:
        return None
    try:
        cap = _cv2.VideoCapture(video_path)
        ok, frame = cap.read()
        if ok and frame is not None and frame.mean() < 25:  # 近黑 → 换 1 秒处
            fps = cap.get(_cv2.CAP_PROP_FPS) or 30
            cap.set(_cv2.CAP_PROP_POS_FRAMES, int(fps))
            ok2, frame2 = cap.read()
            if ok2 and frame2 is not None:
                frame = frame2
        cap.release()
        if not ok or frame is None:
            return None
        if frame.mean() < 25:  # 重取后仍近黑（短视频/seek失败）→ 不出黑封面，退回抖音自动取帧
            return None
        good, buf = _cv2.imencode(".jpg", frame, [int(_cv2.IMWRITE_JPEG_QUALITY), 92])
        if not good:
            return None
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        out = STATE_DIR / "auto_cover.jpg"
        out.write_bytes(buf.tobytes())
        return str(out)
    except Exception:
        return None


def _make_uploader(meta):
    """实例化 DouYinVideo 只为复用其页面级方法；不走它的 upload()/validate（那些绑 cookie 文件）。"""
    return DouYinVideo(
        title=meta["title"],
        file_path=meta["file"],
        tags=meta["tags"],
        publish_date=0,
        account_file="UNUSED-cdp-mode",
        thumbnail_portrait_path=meta.get("thumbnail"),
        desc=meta.get("desc") or "",
    )


async def _wait_video_uploaded(ctx, page, meta):
    """照抄 sau upload() 的上传完成轮询：出现「重新上传」=传完；「上传失败」则自动重传。
    重传不用 sau 的 handle_upload_error（其 set_input_files 同样受 CDP 50MB 限制），改走 CDP 递路径。"""
    deadline = time.monotonic() + UPLOAD_WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            if await page.locator('[class^="long-card"] div:has-text("重新上传")').count():
                log("   视频上传完成。")
                return True
            if await page.locator('div.progress-div > div:has-text("上传失败")').count():
                log("   检测到上传失败，自动重传...")
                await _cdp_set_files(ctx, page, 'div.progress-div [class^="upload-btn-input"]', meta["file"])
        except Exception:
            pass
        await asyncio.sleep(2)
    raise SystemExit("等视频上传超时（%ds）——网络或文件问题，浏览器里当前状态已保留，可人工接管。" % UPLOAD_WAIT_SECONDS)


async def do_prepare(meta):
    if STATE_FILE.exists():  # 纯提示，无论如何不允许它阻断主流程
        try:
            old = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            log("!! 注意：上一条 prepare 还没 go（%s，%s），本次将覆盖它的待发状态。" % (
                Path(old.get("file", "?")).name, old.get("prepared_at", "?")))
        except Exception:
            log("!! 旧待发记录已损坏，将直接覆盖。")
    if not ensure_chrome():
        raise SystemExit(
            "拉不起专用抖音 Chrome（端口 %d）。手动启动：\n"
            '  "%s" --remote-debugging-port=%d --user-data-dir="%s" --remote-allow-origins=*\n'
            "或检查 config.json 的 chrome_exe / chrome_profile 是否正确。" % (
                CHROME_PORT, CHROME_EXE, CHROME_PORT, CHROME_PROFILE))
    async with async_playwright() as p:
        browser, ctx = await _get_context(p)
        page = await ctx.new_page()
        if not await _goto_upload_logged_in(page):
            raise SystemExit("等登录超时。登录完成后重新运行本命令即可。")

        log("2/5 上传视频：%s" % meta["file"])
        await page.wait_for_selector("div[class^='container'] input", state="attached", timeout=60000)
        try:
            await _cdp_set_files(ctx, page, "div[class^='container'] input", meta["file"])
        except RuntimeError as e:
            raise SystemExit(str(e))
        # 等进入发布页（v1/v2 两版 URL 任一）
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if any(m in page.url for m in PUBLISH_URL_MARKS):
                break
            await asyncio.sleep(0.5)
        else:
            raise SystemExit("没等到发布页出现，浏览器里当前状态已保留，可人工接管。")

        uploader = _make_uploader(meta)
        log("3/5 填标题/文案/话题...")
        await asyncio.sleep(1)
        # 上游锁定 commit(0d3f93e8) 的 fill_title_and_description 有回归：description 参数不再被打进
        # 编辑器（ae72b87 删掉了 keyboard.type(description)）。故只借它填标题+清空编辑器，
        # 正文和话题由本 runner 自己敲，键序与上游原版一致。
        await uploader.fill_title_and_description(page, meta["title"], "", [])
        editor = page.locator('div.zone-container[contenteditable="true"]').first
        await editor.click()
        desc = meta.get("desc") or meta["title"]  # 空 desc 回退为标题（与上游 upload() 惯例一致）
        await page.keyboard.type(desc)
        for tag in meta["tags"]:
            await page.keyboard.type(" #" + tag)
            await page.keyboard.press("Space")
        await page.keyboard.press("Escape")  # 收起话题下拉，避免浮层拦截后续点击
        log("4/5 等视频上传完成...")
        await _wait_video_uploaded(ctx, page, meta)
        if meta.get("thumbnail"):
            log("   设置封面（%s）：%s" % (meta.get("cover_source", "指定图"), meta["thumbnail"]))
            try:  # best-effort：封面没设成不挡发布，抖音会自动取帧
                await uploader.set_thumbnail(page)
            except Exception as e:
                log("   封面没设成（%s），跳过——抖音会自动取帧" % str(e)[:60])
                try:  # 关掉可能残留的封面弹窗，别遮挡后续声明/发布交互
                    await page.keyboard.press("Escape")
                    close = page.locator(".dy-creator-content-modal .semi-modal-close, .semi-modal-close").first
                    if await close.count() and await close.is_visible():
                        await close.click(timeout=2000)
                except Exception:
                    pass
        await uploader.set_self_declaration(page)
        if meta.get("schedule"):
            dt = datetime.strptime(meta["schedule"], "%Y-%m-%d %H:%M")
            log("   设置定时发布：%s" % dt)
            await uploader.set_schedule_time_douyin(page, dt)

        log("5/5 截图存档，留给人审核。")
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(SCREENSHOT), full_page=True)
        meta["prepared_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        meta["page_url"] = page.url
        STATE_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        log("")
        log("== PREPARE 完成，未发布 ==")
        log("审核方式（二选一）：")
        log("  a) 在【抖音专用 Chrome】窗口里直接看（可顺手改可见范围等设置）")
        log("  b) 看截图：%s" % SCREENSHOT)
        log("确认无误后运行 go 子命令点发布。")
        # 只断开 CDP，不关用户浏览器；标签页留着
    return 0


async def do_go():
    if not STATE_FILE.exists():
        raise SystemExit("没有待发布的 prepare 记录（state/last_prepare.json 不存在）。先跑 prepare。")
    meta = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    if not _chrome_up():
        raise SystemExit("抖音专用 Chrome 不在了——prepare 的草稿标签页已丢失，请重新 prepare。")
    async with async_playwright() as p:
        browser, ctx = await _get_context(p)
        page = None
        for pg in ctx.pages:  # 优先精确匹配 prepare 存下的 URL，防止用户手开的发布页被误点
            if pg.url == meta.get("page_url"):
                page = pg
                break
        if page is None:
            for pg in ctx.pages:
                if any(m in pg.url for m in PUBLISH_URL_MARKS):
                    page = pg  # 兜底：取最后一个匹配的（多开时以最新为准）
        if page is None:
            raise SystemExit("浏览器里找不到发布页标签（可能被手动关了）。请重新 prepare。")
        uploader = _make_uploader(meta)
        log("点「发布」...")
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                # 照抄 sau：先移除会拦截发布按钮的新手引导/话题浮层
                await page.evaluate(
                    "() => { document.querySelectorAll('.shepherd-element, .shepherd-modal-overlay-container, [class*=\"mention-wrapper\"]').forEach(e => e.remove()); }")
                btn = page.get_by_role("button", name="发布", exact=True)
                if await btn.count():
                    await btn.click(force=True)
                await page.wait_for_url("**/creator-micro/content/manage**", timeout=3000)
                log("== 发布成功 ==")
                _archive(meta, "published")
                return 0
            except Exception:
                try:
                    await uploader.handle_auto_video_cover(page)  # 「请设置封面后再发布」兜底
                except Exception:
                    pass
                await asyncio.sleep(0.5)
        raise SystemExit("点发布后 120 秒没确认成功——去浏览器里看一眼实际状态（可能有弹窗要人工处理）。")


def _archive(meta, result):
    """F6 最小留档：<视频所在目录>\\已发\\<视频名>.json（文案+时间+结果）。"""
    try:
        video = Path(meta["file"])
        outdir = video.parent / "已发"
        outdir.mkdir(exist_ok=True)
        record = dict(meta)
        record["result"] = result
        record["published_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        (outdir / (video.stem + ".json")).write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        STATE_FILE.unlink(missing_ok=True)
        log("留档：%s" % (outdir / (video.stem + ".json")))
    except Exception as e:
        log("留档失败（不影响已完成的发布）：%s" % e)


async def do_status():
    if not ensure_chrome():
        raise SystemExit("拉不起抖音专用 Chrome。")
    async with async_playwright() as p:
        browser, ctx = await _get_context(p)
        page = await ctx.new_page()
        await page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(2500)
        ok = await _is_logged_in(page)
        await page.close()
        log("登录状态：%s" % ("已登录，可发布" if ok else "未登录——请在专用 Chrome 窗口里登录一次"))
        return 0 if ok else 2


def parse_meta(args):
    video = Path(args.file).resolve()  # CDP 递路径由浏览器进程解析，必须绝对路径
    if not video.is_file():
        raise SystemExit("视频文件不存在：%s" % video)
    tags = [t.strip() for t in (args.tags or "").replace("，", ",").replace("、", ",").split(",") if t.strip()]
    for ft in CFG.get("fixed_tags", []):  # config 里的固定话题（如品牌词），每条必带，不靠 agent 记性
        if ft and ft not in tags:
            tags.append(ft)
    if args.schedule:  # 格式/范围错误要在传视频之前就拦下，别等填完表才炸
        try:
            dt = datetime.strptime(args.schedule, "%Y-%m-%d %H:%M")
        except ValueError:
            raise SystemExit('--schedule 格式不对，应为 "YYYY-MM-DD HH:MM"，收到：%s' % args.schedule)
        # 抖音定时限"2小时后 ~ 14天内"。runner 层硬校验，不指望 agent 算术+人眼+抖音UI三重软防线。
        # 下界留 15min 上传余量：2h 是"点发布那刻"算的，而点发布在视频传完之后（传大文件要几分钟）。
        now = datetime.now()
        earliest = now + timedelta(hours=2, minutes=15)
        if dt < earliest:
            raise SystemExit("--schedule 太近：抖音要≥现在+2小时，上传还占几分钟，故请定到 %s 之后，收到 %s"
                             % (earliest.strftime("%Y-%m-%d %H:%M"), args.schedule))
        if dt > now + timedelta(days=14):
            raise SystemExit("--schedule 太远：抖音定时上限14天内（最晚 %s），收到 %s"
                             % ((now + timedelta(days=14)).strftime("%Y-%m-%d %H:%M"), args.schedule))
    title = args.title.strip()[:30]
    if not title:
        raise SystemExit("--title 不能为空（抖音端空标题也发不出去）")
    meta = {"file": str(video), "title": title, "desc": (args.desc or "").strip(),
            "tags": tags, "schedule": args.schedule}
    # 封面优先级：显式 --thumbnail > 同名-封面.jpg > 抠视频第一帧 > 不设(抖音自动取帧)
    if args.thumbnail:
        if not Path(args.thumbnail).is_file():
            raise SystemExit("封面图不存在：%s" % args.thumbnail)
        meta["thumbnail"] = args.thumbnail
    elif args.no_cover:
        pass  # 显式不要封面，交给抖音自动取帧
    else:
        auto_thumb = video.with_name(video.stem + "-封面.jpg")  # 收件夹先例：同名-封面.jpg
        if auto_thumb.is_file():
            meta["thumbnail"] = str(auto_thumb)
        else:
            frame = _extract_first_frame(str(video))  # 没有封面图 → 抠第一帧（模特+款名标题卡）
            if frame:
                meta["thumbnail"] = frame
                meta["cover_source"] = "视频第一帧"
    return meta


def main():
    ap = argparse.ArgumentParser(description="抖音发布 runner（CDP 专用 Chrome + sau 引擎）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="登录实检")
    for name in ("prepare", "publish"):
        sp = sub.add_parser(name)
        sp.add_argument("--file", required=True)
        sp.add_argument("--title", required=True)
        sp.add_argument("--desc", default="")
        sp.add_argument("--tags", default="")
        sp.add_argument("--thumbnail", default="", help="显式封面图；不给则默认抠视频第一帧")
        sp.add_argument("--no-cover", action="store_true", help="不设封面，交给抖音自动取帧")
        sp.add_argument("--schedule", default=None, help='格式 "YYYY-MM-DD HH:MM"（至少2小时后）')
    sub.add_parser("go", help="审核通过后点发布")
    args = ap.parse_args()

    if args.cmd == "status":
        sys.exit(asyncio.run(do_status()))
    elif args.cmd == "prepare":
        sys.exit(asyncio.run(do_prepare(parse_meta(args))))
    elif args.cmd == "go":
        sys.exit(asyncio.run(do_go()))
    elif args.cmd == "publish":
        asyncio.run(do_prepare(parse_meta(args)))
        sys.exit(asyncio.run(do_go()))


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""（可选功能）按关键词在本地 FAB 库里检索产品卖点信息。

FAB = Feature/Advantage/Benefit（特性/优势/利益点）。把你的产品资料表（Excel/CSV，
一行一个产品、列里有面料/工艺/卖点等）丢进 config 的 fab_dir 目录，本脚本按关键词
查出对应行（含表头对照），供 agent 基于【真实卖点】写文案，而不是凭产品名脑补。

没有 FAB 资料也不影响发布——文案可由用户直接给，或 agent 按产品名+用户口述生成。

用法：fab_find.py 连衣裙
输出：命中文件 + 工作表 + 表头:值 对照（每命中一行一段）。无命中时 exit 2。
"""
import csv
import sys
from pathlib import Path

from dycfg import CFG

FAB_DIR = Path(CFG["fab_dir"])
MAX_HITS = 8  # 防止泛词刷屏


def cells_of_xlsx(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        rows = [[("" if c is None else str(c).strip()) for c in r]
                for r in ws.iter_rows(values_only=True)]
        yield ws.title, rows
    wb.close()


def cells_of_csv(path):
    for enc in ("utf-8-sig", "gbk", "utf-8"):
        try:
            with open(path, newline="", encoding=enc) as f:
                rows = [[(c or "").strip() for c in r] for r in csv.reader(f)]
            yield "csv", rows
            return
        except UnicodeDecodeError:
            continue
    raise RuntimeError("无法解码 " + path.name)


def header_for(rows, hit_idx):
    """向上找最近的像表头的行（含'货号/款名/品名/FAB'等关键词，否则用第一行）。"""
    keys = ("货号", "款名", "品名", "名称", "FAB", "面料", "价格", "卖点")
    for i in range(hit_idx - 1, -1, -1):
        if sum(1 for c in rows[i] if any(k in c for k in keys)) >= 2:
            return rows[i]
    return rows[0] if rows else []


def main():
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        raise SystemExit("用法：fab_find.py <款名或关键词>（不能为空）")
    query = sys.argv[1].strip()
    if not FAB_DIR.is_dir():
        raise SystemExit("本地 FAB 库目录不存在：%s（可选功能——把产品资料表放进这里，"
                         "或在 config.json 设 fab_dir；没有也不影响发布）" % FAB_DIR)
    hits = 0
    for path in sorted(FAB_DIR.iterdir()):
        if path.suffix.lower() not in (".xlsx", ".xlsm", ".csv"):
            continue
        try:
            sheets = cells_of_csv(path) if path.suffix.lower() == ".csv" else cells_of_xlsx(path)
            for sheet, rows in sheets:
                for i, row in enumerate(rows):
                    if not any(query in c for c in row):
                        continue
                    hits += 1
                    if hits > MAX_HITS:
                        print("……命中超过 %d 处，就近截断（换更精确的款名重查）" % MAX_HITS)
                        return
                    header = header_for(rows, i)
                    print("═" * 8, "命中 %d：%s [%s] 第%d行" % (hits, path.name, sheet, i + 1))
                    for h, v in zip(header, row):
                        if v:
                            print("  %s: %s" % (h or "(无表头)", v))
                    extra = row[len(header):]
                    for v in extra:
                        if v:
                            print("  (无表头): %s" % v)
        except Exception as e:
            print("⚠ 读取失败 %s：%s" % (path.name, str(e)[:60]), file=sys.stderr)
    if not hits:
        print("「%s」在本地 FAB 库（%d 个文件）中无命中。可能：①款名写法不同（试短一点的关键词）②该款 FAB 还没进知识库。" %
              (query, sum(1 for p in FAB_DIR.iterdir() if p.suffix.lower() in ('.xlsx', '.xlsm', '.csv'))))
        sys.exit(2)


if __name__ == "__main__":
    main()

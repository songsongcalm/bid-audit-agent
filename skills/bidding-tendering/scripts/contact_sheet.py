#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""把同一份材料的多页图拼成一张「联络表」，逼着整组一起看。

⛔ 为什么需要这个脚本（2026-11-27 一天内第三次同类误判后立）
------------------------------------------------------------
这一天在同一个项目上错了三次，根因完全相同：**只看部分页/部分图就下结论**。

1. 社保（上午）：一份 35 页的北京市社保记录，投标挑了 7 页入册。我只打开第 1 页——
   恰好那页序号 1-7 行的姓名列是空的——就断言「姓名列全空、无法证明任何人参保」。
   实际每一页都把本人所在行用红框标了出来。
2. 业绩合同（下午）：4 份合同各 6-20 页，我看了最后一张（都是附件页）就断言
   「4 份全部缺签字盖章页、业绩可能被判无效」。用户当场纠正：签章页在合同前半部，
   招商 12/23、中信第 32 页、浦发签署页、渤海 22/42，四份全都有。
3. 图题错配（上午）：靠缩略图猜图注编号，报了三处「错配」，全部撤销。

共同点不是"不会看图"，而是**图太多、看得太碎**：逐张打开 41 张合同页成本高，
于是下意识只挑一张代表看。这个脚本把成本压到最低——一组材料出 1 张联络表，
一眼能扫完全部页，红章、红框、空白页、重复页都藏不住。

用法
----
    # 单组：把某份合同的全部页拼成一张
    $PY contact_sheet.py <图目录> --match 招商银行 --out zs.png

    # 多组：目录里有多份材料，按公共前缀自动分组，每份出一张
    $PY contact_sheet.py <图目录> --auto --outdir sheets/

    # 调密度：列数与单页宽度
    $PY contact_sheet.py <图目录> --match 中信 --cols 5 --width 300

输出每页左上角标注原文件名前 3 位，便于回查原图。
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("需要 Pillow：$PY -m pip install pillow（本机默认解释器已带）")


def collect(d: pathlib.Path, match: str | None) -> list[pathlib.Path]:
    exts = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
    files = [f for f in d.iterdir() if f.suffix.lower() in exts]
    if match:
        files = [f for f in files if match in f.name]
    # 文件名以数字开头时按数字排，否则按名称排 —— 保证页序与原件一致
    def key(f: pathlib.Path):
        m = re.match(r"^(\d+)", f.stem)
        return (0, int(m.group(1))) if m else (1, f.stem)
    return sorted(files, key=key)


def group_by_prefix(files: list[pathlib.Path]) -> dict[str, list[pathlib.Path]]:
    """按「去掉序号后剩下的名字」分组，同一份材料的页归到一起。"""
    groups: dict[str, list[pathlib.Path]] = {}
    for f in files:
        name = re.sub(r"^\d+[_\-.]?", "", f.stem)
        groups.setdefault(name, []).append(f)
    return groups


def sheet(files: list[pathlib.Path], out: pathlib.Path, cols: int, width: int) -> tuple[int, int]:
    ims = []
    for f in files:
        try:
            im = Image.open(f).convert("RGB")
        except Exception as e:
            print(f"  跳过 {f.name}: {e}")
            continue
        h = max(1, int(im.height * width / im.width))
        ims.append((f.stem[:3], im.resize((width, h))))
    if not ims:
        raise SystemExit("没有可用图片")
    cols = max(1, min(cols, len(ims)))
    rows = (len(ims) + cols - 1) // cols
    cell_h = max(i.height for _, i in ims) + 26
    canvas = Image.new("RGB", (cols * width, rows * cell_h), "white")
    dr = ImageDraw.Draw(canvas)
    for k, (tag, im) in enumerate(ims):
        r, c = divmod(k, cols)
        x, y = c * width, r * cell_h
        dr.rectangle([x, y, x + width - 1, y + cell_h - 1], outline="#dddddd")
        dr.text((x + 5, y + 5), tag, fill="#cc0000")
        canvas.paste(im, (x, y + 22))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return len(ims), canvas.size


def main() -> None:
    ap = argparse.ArgumentParser(description="多页材料拼成一张联络表，整组一起看")
    ap.add_argument("dir", help="图片目录（通常是 _bidcheck_ocr 或 _tmp/img）")
    ap.add_argument("--match", default=None, help="只拼文件名含该关键词的图")
    ap.add_argument("--auto", action="store_true", help="按公共前缀自动分组，每组出一张")
    ap.add_argument("--cols", type=int, default=4)
    ap.add_argument("--width", type=int, default=360, help="单页宽度像素")
    ap.add_argument("--out", default=None, help="单组输出路径")
    ap.add_argument("--outdir", default="sheets", help="多组输出目录")
    a = ap.parse_args()

    d = pathlib.Path(a.dir)
    if not d.is_dir():
        sys.exit(f"目录不存在：{d}")

    files = collect(d, a.match)
    if not files:
        sys.exit(f"没有匹配的图片（match={a.match}）")

    if a.auto:
        groups = group_by_prefix(files)
        outdir = pathlib.Path(a.outdir)
        print(f"自动分组：{len(groups)} 组")
        for name, fs in groups.items():
            safe = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", name)[:40]
            out = outdir / f"{safe}.png"
            n, size = sheet(fs, out, a.cols, a.width)
            print(f"  {name[:36]:38s} {n:3d} 页 -> {out}  {size[0]}x{size[1]}")
    else:
        out = pathlib.Path(a.out or "sheet.png")
        n, size = sheet(files, out, a.cols, a.width)
        print(f"{n} 页 -> {out}  {size[0]}x{size[1]}")
        print("⛔ 这一张里看得见每一页；下结论前必须每一页都扫过（重点找红章、红框、空白页）")


if __name__ == "__main__":
    main()

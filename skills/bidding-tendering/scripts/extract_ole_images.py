#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""从 OLE2 老格式（.doc / .wps）里按文件签名切出内嵌图片。

为什么（2026-11-30 王高强-信息.wps 实测）：
  .wps / .doc 是 OLE2 复合文档。`textutil -convert docx` 只带走文字，**图片整批丢失**；
  `textutil -convert txt` 更是纯文本。图片实体在流里就是完整的 PNG/JPEG 字节串，
  直接按签名扫最稳，不需要 olefile 也不需要理解 OLE 目录结构。

⛔ 两个坑（都真实踩过，直接导致漏件）：
  ① JPEG 不能「取第一个 FFD9 就截断」——EXIF 缩略图内部也有 FFD9，
     按第一个截断拿到的是 160×120 缩略图，大图解析失败被丢弃 →
     王高强身份证正反面就是这么漏的，报告写成「无身份证扫描件」，实际两张都在。
     正确做法：从每个 FFD8FF 起点，遍历其后**所有** FFD9 位置逐个交给 PIL 打开，
     第一个能打开且尺寸最大的即完整大图。
  ② PNG 必须读到 IEND 块结束（含 4 字节 CRC），不能按长度猜。

用法：
  PY=~/.workbuddy/binaries/python/envs/default/bin/python
  $PY extract_ole_images.py 王高强-信息.wps -o /tmp/wgq
  → 逐张打印 序号/格式/尺寸/落盘路径，末尾给统计与「疑似缩略图」标记
  退出码：0=至少切出 1 张；1=一张没切出（可能不是 OLE2，或图片是 EMF/WMF 矢量）

边界：只负责「把图从容器里拿出来」；**是哪张证件、有没有过期，必须人眼看**
（personnel-evidence.md §4.1：OCR 只定位，结论看原图）。
"""
import argparse
import hashlib
import io
import os
import sys

PNG_SIG = b"\x89PNG\r\n\x1a\n"
JPEG_SIG = b"\xff\xd8\xff"
IEND = b"IEND"
MIN_BYTES = 1024          # 小于 1KB 的一律当噪声
THUMB_SIDE = 200          # 任一边 <200px 记为疑似缩略图，提示人工确认


def find_pngs(buf):
    """按 PNG 签名 + IEND 结束切图。返回 [(start, end_exclusive)]"""
    out = []
    pos = 0
    while True:
        s = buf.find(PNG_SIG, pos)
        if s < 0:
            break
        e = buf.find(IEND, s)
        if e < 0:
            break
        end = e + len(IEND) + 4          # IEND 数据长度 0，后面仅 CRC 4 字节
        if end - s >= MIN_BYTES:
            out.append((s, end))
        pos = end
    return out


def find_jpegs(buf, max_span=24 * 1024 * 1024):
    """按 FFD8FF 起点 + 遍历所有 FFD9 找第一个 PIL 能打开的完整图。

    不能只取第一个 FFD9：EXIF 缩略图内部自带 FFD9，会截出缩略图。
    """
    try:
        from PIL import Image
    except ImportError:
        Image = None

    out = []
    pos = 0
    limit = min(len(buf), max_span)
    while True:
        s = buf.find(JPEG_SIG, pos)
        if s < 0 or s > limit:
            break
        e = s + 3
        best = None
        tries = 0
        while tries < 64:                      # 单张最多试 64 个 FFD9 位置，防病态文件拖死
            e = buf.find(b"\xff\xd9", e)
            if e < 0:
                break
            end = e + 2
            if end - s < MIN_BYTES:
                e = end
                continue
            if Image is None:
                best = end
                break
            try:
                im = Image.open(io.BytesIO(buf[s:end]))
                im.load()
                if best is None or (im.size[0] * im.size[1]) > best[2]:
                    best = (end, im.size, im.size[0] * im.size[1])
            except Exception:
                pass
            tries += 1
            e = end
        if best is not None:
            end = best[0] if isinstance(best, tuple) else best
            out.append((s, end))
            pos = end
        else:
            pos = s + 3
    return out


def name_for(buf, s, e, idx, fmt):
    h = hashlib.md5(buf[s:e]).hexdigest()[:8]
    ext = "png" if fmt == "PNG" else "jpg"
    return "img_%02d_%s.%s" % (idx, h, ext)


def main():
    ap = argparse.ArgumentParser(description="从 .doc/.wps（OLE2）按签名切出内嵌图片")
    ap.add_argument("src", help=".doc / .wps 文件")
    ap.add_argument("-o", "--outdir", default="./ole_images", help="输出目录")
    ap.add_argument("--min-side", type=int, default=0,
                    help="只导出任一边 >= 该像素值的图（默认 0=全导）")
    args = ap.parse_args()

    if not os.path.isfile(args.src):
        print("✗ 文件不存在：%s" % args.src)
        return 2
    with open(args.src, "rb") as f:
        buf = f.read()
    if not buf.startswith(b"\xd0\xcf\x11\xe0"):
        print("⚠ 文件头不是 OLE2（D0CF11E0），仍按签名继续扫：%s" % args.src)

    try:
        from PIL import Image
    except ImportError:
        print("✗ 缺 Pillow：用 %s 解释器" % sys.executable)
        return 2

    spans = [(s, e, "PNG") for s, e in find_pngs(buf)]
    spans += [(s, e, "JPEG") for s, e in find_jpegs(buf)]
    spans.sort(key=lambda x: x[0])

    os.makedirs(args.outdir, exist_ok=True)
    seen = set()
    rows = []
    for s, e, fmt in spans:
        digest = hashlib.md5(buf[s:e]).hexdigest()
        if digest in seen:                     # 同一实体常被引用多次
            continue
        seen.add(digest)
        try:
            im = Image.open(io.BytesIO(buf[s:e]))
            w, h = im.size
            real = im.format or fmt
        except Exception as ex:
            print("  ! 跳过 %s @%d-%d：%s" % (fmt, s, e, type(ex).__name__))
            continue
        if args.min_side and min(w, h) < args.min_side:
            continue
        idx = len(rows) + 1
        path = os.path.join(args.outdir, name_for(buf, s, e, idx, fmt))
        with open(path, "wb") as f:
            f.write(buf[s:e])
        rows.append((idx, real, w, h, len(buf[s:e]), path))

    if not rows:
        print("✗ 一张也没切出来。可能原因：图片是 EMF/WMF 矢量（老 .doc 常见），"
              "或文档本身没图；可先 textutil -convert docx 再查 word/media。")
        return 1

    print("共切出 %d 张（源自 %d 个候选区段）：" % (len(rows), len(spans)))
    for idx, real, w, h, n, path in rows:
        flag = "  ⚠ 疑似缩略图/图标，需人工确认" if min(w, h) < THUMB_SIDE else ""
        print("  %2d. %-4s %4d×%-4d %7d B  %s%s" % (idx, real, w, h, n, path, flag))
    print("\n⛔ 只切图不认内容：哪张是身份证正面/反面、有没有过期，必须打开原图看"
          "（personnel-evidence.md §4.1）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

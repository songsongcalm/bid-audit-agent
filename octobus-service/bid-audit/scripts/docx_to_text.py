#!/usr/bin/env python3
"""纯标准库 docx → 文本（段落 + 表格行 | 分隔），供 OctoBus 能力服务包处理 .docx 输入。"""
import sys
import zipfile
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def para_text(p):
    return "".join(t.text or "" for t in p.iter(W + "t")).strip()


def extract(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(W + "body")
    out = []
    if body is None:
        return ""
    for el in body:
        if el.tag == W + "p":
            txt = para_text(el)
            if txt:
                out.append(txt)
        elif el.tag == W + "tbl":
            for tr in el.iter(W + "tr"):
                cells = []
                for tc in tr.findall(W + "tc"):
                    cells.append(" ".join(para_text(p) for p in tc.findall(W + "p")).strip())
                line = "| " + " | ".join(cells) + " |"
                if line.strip(" |"):
                    out.append(line)
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: docx_to_text.py <file.docx>")
    sys.stdout.write(extract(sys.argv[1]))

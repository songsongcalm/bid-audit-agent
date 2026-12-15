#!/bin/bash
# =============================================================================
# 标书审核客户端公共库（bid-audit-common.sh）
# 由 bid-audit-quick.sh（快审）与 bid-audit-full.sh（全量审核）共同 source。
# 职责：参数解析 → 文件识别 → 格式转换 → 上传 → 清理（服务器侧动作由各脚本自己实现）
# =============================================================================

# ---------- 参数解析 ----------
# 用法（在 source 之前先调用 common_parse "$@"）
common_parse() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --scope) SCOPE="$2"; shift 2 ;;
      --client) CLIENT_NAME="$2"; shift 2 ;;
      --base-date) BASE_DATE="$2"; shift 2 ;;
      --keep) KEEP=1; shift ;;
      --src) SRC="$2"; shift 2 ;;
      --out) OUT="$2"; shift 2 ;;
      -h|--help) common_help; exit 0 ;;
      *) [ -z "${SRC:-}" ] && SRC="$1" || { [ -z "${OUT:-}" ] && OUT="$1" || { echo "参数过多：$1"; exit 1; }; }; shift ;;
    esac
  done
}

common_help() {
  sed -n '2,26p' "${BASH_SOURCE[1]}" 2>/dev/null || true
}

# ---------- 通用初始化 ----------
common_init() {
  MODE="${MODE:-full}"
  SRC="${SRC:-$HOME/Desktop}"
  OUT="${OUT:-$HOME/Desktop}"
  SCOPE="${SCOPE:-本次仅技术部分：商务报价、资格文件、人员材料未提供（未提供部分写「本次未提供-不在审查范围」，不得臆造缺失结论）}"
  CLIENT_NAME="${CLIENT_NAME:-}"
  BASE_DATE="${BASE_DATE:-}"
  KEEP="${KEEP:-0}"
  HOST="${BID_AUDIT_HOST:-root@60.205.190.4}"
  SSH_KEY="${BID_AUDIT_SSH_KEY:-}"
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  WS=/opt/agent-compose-data/bid-audit-agent/workspace
  OUTDIR=/opt/bid-audit/output
  TMP="$(mktemp -d)"
  # SSH 连接复用 + 保活：整轮只在第一个 scp/ssh 提示一次口令；长任务等待期间每 30 秒发保活包，避免空闲超时断连
  SSH_OPTS="-o ControlMaster=auto -o ControlPersist=30 -o ControlPath=$TMP/ssh.sock -o ServerAliveInterval=30 -o ServerAliveCountMax=40 -o ConnectTimeout=20"
  [ -n "$SSH_KEY" ] && SSH_OPTS="$SSH_OPTS -i $SSH_KEY -o IdentitiesOnly=yes"
  trap 'common_ssh_close; rm -rf "$TMP"' EXIT
}

# 先建立一条主连接（只提示一次口令），后续 scp/ssh 全部复用；macOS 的 scp 自身不会建 ControlMaster
common_ssh_open() {
  [ -S "$TMP/ssh.sock" ] && return 0
  echo "▶ 建立 SSH 连接（只需输入一次服务器密码）..."
  ssh $SSH_OPTS -o ControlMaster=yes -N -f "$HOST" || return 1
  [ -S "$TMP/ssh.sock" ]
}

common_ssh_close() {
  [ -S "$TMP/ssh.sock" ] && ssh $SSH_OPTS -O exit "$HOST" >/dev/null 2>&1 || true
}

# 检查复用主连接是否还活着；断了就重建（长时间等待后 mux 连接可能失效，服务器上已完成的产物不受影响）。
# 注意：脚本里 $变量 后面紧跟中文时一律写 ${变量}——macOS 自带 bash 3.2 在 UTF-8 locale 下会把紧跟的全角括号
# 当成变量名的一部分，报 "f?: unbound variable" 并让 set -u 退出。
common_ssh_ready() {
  ssh $SSH_OPTS -O check "$HOST" >/dev/null 2>&1 && return 0
  echo "   ⚠️ SSH 主连接已断开，正在重连（如提示口令请再输入一次）..."
  rm -f "$TMP/ssh.sock"
  common_ssh_open
}

# ---------- 文件识别 ----------
common_pick_files() {
  pick_prefix() { ls -1 "$SRC"/$1.* 2>/dev/null | grep -v '~\$' | head -1; }
  pick_keyword() { ls -1t "$SRC"/* 2>/dev/null | grep -v '/~\$' | grep -Ei "$1" | head -1; }
  BID=$(pick_prefix bid)
  [ -z "$BID" ] && BID=$(pick_keyword '投标|应答|标书|技术标|商务标')
  TENDER=$(pick_prefix tender)
  [ -z "$TENDER" ] && TENDER=$(pick_keyword '招标|采购|需求|招标文件')
  if [ -z "$BID" ] || [ -z "$TENDER" ]; then
    echo ""
    echo "❌ 没找到文件。请把两个文件放到 ${SRC}，并改名为："
    echo "     bid.xxx     ← 投标文件（投标方写的）"
    echo "     tender.xxx  ← 招标文件（招标方发的）"
    echo "   xxx 是占位符，表示任意扩展名，例如 bid.docx / tender.docx"
    ls -1 "$SRC" 2>/dev/null | sed 's/^/     /' | head -20
    exit 1
  fi
  [ "$BID" = "$TENDER" ] && { echo "❌ 投标文件和招标文件识别成同一个文件：$BID"; exit 1; }
  echo ""
  echo "▶ 角色确认（请核对！搞反会导致审核结论错误）"
  echo "   投标文件 → $BID ($(du -h "$BID" | cut -f1))"
  echo "   招标文件 → $TENDER ($(du -h "$TENDER" | cut -f1))"
}

# ---------- 格式转换 ----------
common_prepare() {
  if ! command -v python3 >/dev/null 2>&1; then
    echo "❌ 需要 python3（文本/docx/pdf 转换用）"; exit 1
  fi
  cat > "$TMP/docx2txt.py" <<'PYEOF'
import sys, zipfile
from xml.etree import ElementTree as ET
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
def para_text(p):
    return "".join(t.text or "" for t in p.iter(W + "t")).strip()
def extract(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(W + "body")
    if body is None:
        return ""
    out = []
    for el in body:
        if el.tag == W + "p":
            t = para_text(el)
            if t:
                out.append(t)
        elif el.tag == W + "tbl":
            for tr in el.iter(W + "tr"):
                cells = [" ".join(para_text(p) for p in tc.findall(W + "p")).strip()
                         for tc in tr.findall(W + "tc")]
                line = "| " + " | ".join(cells) + " |"
                if line.strip(" |"):
                    out.append(line)
    return "\n".join(out)
sys.stdout.write(extract(sys.argv[1]))
PYEOF

  common_to_txt() {
    local src="$1" dst="$2" ext
    ext=$(printf '%s' "$src" | tr '[:upper:]' '[:lower:]' | sed 's/.*\.//')
    case "$ext" in
      txt|md) cp "$src" "$dst" ;;
      docx) python3 "$TMP/docx2txt.py" "$src" > "$dst" ;;
      doc|rtf|rtfd|html|htm|webarchive)
        if command -v textutil >/dev/null 2>&1; then
          textutil -convert txt -stdout "$src" > "$dst"
        elif command -v soffice >/dev/null 2>&1; then
          soffice --headless --convert-to txt --outdir "$TMP/conv" "$src" >/dev/null 2>&1
          mv "$TMP/conv/$(basename "${src%.*}").txt" "$dst"
        else
          echo "❌ .$ext 转换需要 macOS 的 textutil 或 Linux 的 LibreOffice"; exit 1
        fi ;;
      pdf)
        if command -v pdftotext >/dev/null 2>&1; then
          pdftotext -layout "$src" "$dst"
        else
          python3 - "$src" "$dst" <<'PYEOF'
import sys
try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        sys.exit("NO_PYMUPDF")
d = fitz.open(sys.argv[1])
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(p.get_text() for p in d))
d.close()
PYEOF
          if [ $? -ne 0 ]; then
            echo "❌ PDF 转换需要 pdftotext 或 python3 的 pymupdf（pip3 install pymupdf）"; exit 1
          fi
        fi ;;
      *) echo "❌ 不支持的文件类型：$src"; exit 1 ;;
    esac
  }

  common_to_docx() {
    local src="$1" dst="$2" ext
    ext=$(printf '%s' "$src" | tr '[:upper:]' '[:lower:]' | sed 's/.*\.//')
    case "$ext" in
      docx) cp "$src" "$dst" ;;
      doc|rtf|rtfd|html|htm|txt|md)
        if command -v textutil >/dev/null 2>&1; then
          textutil -convert docx -output "$dst" "$src" >/dev/null 2>&1
        elif command -v soffice >/dev/null 2>&1; then
          soffice --headless --convert-to docx --outdir "$TMP/conv" "$src" >/dev/null 2>&1
          mv "$TMP/conv/$(basename "${src%.*}").docx" "$dst"
        else
          echo "❌ .$ext 转 docx 需要 macOS 的 textutil 或 Linux 的 LibreOffice"; exit 1
        fi ;;
      *) echo "❌ 不支持的文件类型：$src"; exit 1 ;;
    esac
  }

  common_to_txt "$BID" "$TMP/bid_review.txt"
  common_to_txt "$TENDER" "$TMP/tender_ref.txt"
  BID_ENGINE_NAME=bid_original.pdf
  case "${BID##*.}" in
    pdf|PDF) ;;
    *) common_to_docx "$BID" "$TMP/bid_original.docx"; BID_ENGINE_NAME=bid_original.docx ;;
  esac
  TENDER_ENGINE_NAME=""
  case "${TENDER##*.}" in
    docx|DOCX) cp "$TENDER" "$TMP/tender_original.docx"; TENDER_ENGINE_NAME=tender_original.docx ;;
  esac
  echo ""
  echo "▶ 输入准备完成"
  wc -c "$TMP/bid_review.txt" "$TMP/tender_ref.txt"
}

# ---------- 上传 ----------
common_upload() {  # $1 = full|quick
  echo ""
  common_ssh_open || { echo "❌ SSH 连接失败"; exit 1; }
  echo "▶ 上传到服务器 ..."
  scp $SSH_OPTS -q "$TMP/bid_review.txt" "$HOST:$WS/bid_review.txt" || { echo "❌ 上传失败"; exit 1; }
  scp $SSH_OPTS -q "$TMP/tender_ref.txt" "$HOST:$WS/tender_ref.txt" || { echo "❌ 上传失败"; exit 1; }
  if [ "$1" = "full" ]; then
    scp $SSH_OPTS -q "$TMP/$BID_ENGINE_NAME" "$HOST:$WS/$BID_ENGINE_NAME" || { echo "❌ 上传失败"; exit 1; }
    [ -n "$TENDER_ENGINE_NAME" ] && scp $SSH_OPTS -q "$TMP/$TENDER_ENGINE_NAME" "$HOST:$WS/$TENDER_ENGINE_NAME"
  fi
  echo "   ✔ 已上传"
}

# ---------- 清理（真实标书不留存服务器）----------
common_cleanup() {
  [ "${KEEP:-0}" -eq 1 ] && return 0
  echo ""
  echo "▶ 清理服务器上的源文件（真实标书不留存）..."
  common_ssh_ready || { echo "   ⚠️ SSH 连接不可用，清理未执行（服务器上的源文件仍在，可稍后手动清理）"; return 0; }
  ssh $SSH_OPTS "$HOST" "rm -f $WS/bid_review.txt $WS/tender_ref.txt $WS/bid_original.docx $WS/bid_original.pdf $WS/tender_original.docx $WS/审核底稿.md $WS/审核底稿.manual.md $WS/审核结论.md $WS/bid_audit_allow_skip.txt $WS/bid_audit_stage1_inner.sh; for d in \$(ls -1t /opt/agent-compose-data/sandboxes 2>/dev/null | head -4); do docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 --file /data/bid-audit-agent/agent-compose.yml rm --force \$d >/dev/null 2>&1 || true; done" 2>/dev/null || true
}

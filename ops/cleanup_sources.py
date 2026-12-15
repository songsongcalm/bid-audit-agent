#!/usr/bin/env python3
"""清理服务端留存的标书源文件，只保留审核报告 / 日志 / 运行所需样例。

默认 dry-run；加 --apply 才真正删除。

清理范围（仅顶层文件，不递归进 skill/ 等目录）：
  1. 项目 workspace 模板：/opt/agent-compose-data/bid-audit-agent/workspace
  2. 各次运行的沙箱副本：/opt/agent-compose-data/sandboxes/*/workspace
  3. 各次运行的工作区快照：/opt/agent-compose-data/workspaces/*/content
  4. 全量审核临时副本：/opt/bid-audit-private/real_workspace*

保留规则：
  - 审核报告类文件（*.html / *.md 且命中报告关键词）永不删除；
    若报告位于沙箱/快照/临时副本中，先复制到 /opt/bid-audit/output/archived_reports/。
  - 运行所需文件永不删除：sample_bid.txt、octobus_call.py、skill/。
  - 运行保护：若检测到任意审核任务处于 pending/running（或沙箱未结束、宿主机有
    review_bid.py 进程），本次直接跳过，不删除任何文件；无法确认运行状态时同样保守跳过。
  - --only-reviewed（默认）：只删除修改时间 <= 最近一次成功审核完成时间的源文件，
    未审核过的新上传文件保留；没有成功审核记录时不删任何文件。
  - --all：不检查审核记录，删除全部源文件（手动应急用；运行保护仍然生效）。

支持清理的源文件后缀：pdf/doc/docx/xls/xlsx/ppt/pptx/txt/csv/json/zip 等。
不会触碰：/opt/bid-audit/output（只追加归档）、/opt/bid-audit-private/real_final、
/opt/bid-audit-private/private.json、/opt/octobus-data 等。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WORKSPACE = Path("/opt/agent-compose-data/bid-audit-agent/workspace")
SANDBOXES = Path("/opt/agent-compose-data/sandboxes")
SNAPSHOTS = Path("/opt/agent-compose-data/workspaces")
PRIVATE = Path("/opt/bid-audit-private")
OUTPUT = Path("/opt/bid-audit/output")
ARCHIVE = OUTPUT / "archived_reports"

PROTECTED_NAMES = {"sample_bid.txt", "octobus_call.py", "README.md"}
PROTECTED_DIRS = {"skill"}
SOURCE_EXTS = {
    ".pdf", ".docx", ".doc", ".dot", ".xlsx", ".xlsm", ".xls", ".csv",
    ".pptx", ".ppt", ".rtf", ".odt", ".ods", ".txt", ".json", ".zip", ".7z", ".rar",
}
REPORT_HINTS = (
    "报告", "结论", "底稿", "人工专项", "人工待办", "审核进度",
    "quick_report", "audit_report", "report",
)
REPORT_EXTS = {".html", ".htm", ".md"}

DOCKER = shutil.which("docker") or "/usr/bin/docker"
AC_BASE = [
    DOCKER, "exec", "agent-compose-daemon", "agent-compose",
    "--host", "http://127.0.0.1:7410",
    "--file", "/data/bid-audit-agent/agent-compose.yml",
]
AC_CMD = AC_BASE + ["scheduler", "runs", "--limit", "20", "--json"]
RUNS_CMD = AC_BASE + ["scheduler", "runs", "--limit", "100", "--json"]
PS_CMD = AC_BASE + ["ps", "--all", "--json"]
TERMINAL_RUN_STATUSES = {
    "succeeded", "failed", "cancelled", "canceled", "error", "interrupted", "timeout",
}
TERMINAL_SANDBOX_STATUSES = {
    "stopped", "exited", "error", "failed", "cancelled", "canceled",
}


def parse_iso(ts: str) -> float | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except Exception:
        return None


def latest_success_ts() -> float | None:
    """返回最近一次成功审核的完成时间（unix 秒）；查不到返回 None。"""
    try:
        out = subprocess.check_output(AC_CMD, text=True, timeout=30, stderr=subprocess.DEVNULL)
        data = json.loads(out)
    except Exception as exc:
        print(f"[warn] 无法获取最近成功审核记录: {exc}")
        return None
    best = None
    for run in data.get("runs", []):
        if run.get("status") != "succeeded":
            continue
        ts = parse_iso(run.get("completed_at") or "") or parse_iso(run.get("started_at") or "")
        if ts and (best is None or ts > best):
            best = ts
    return best


def running_audit_guard() -> str | None:
    """检测是否有审核任务正在运行。

    返回 None 表示确认无任务运行；返回说明字符串表示应跳过清理
    （有任务运行，或无法确认状态时保守跳过）。
    """
    try:
        data = json.loads(subprocess.check_output(RUNS_CMD, text=True, timeout=30, stderr=subprocess.DEVNULL))
    except Exception as exc:
        return f"无法读取审核运行记录，保守跳过: {exc}"
    active_runs = []
    for run in data.get("runs", []) or []:
        st = (run.get("status") or "").lower()
        if st and st not in TERMINAL_RUN_STATUSES:
            active_runs.append(f"{run.get('run_id', '?')[:12]}:{st}")
    try:
        ps = json.loads(subprocess.check_output(PS_CMD, text=True, timeout=30, stderr=subprocess.DEVNULL))
    except Exception as exc:
        return f"无法读取沙箱状态，保守跳过: {exc}"
    active_sb = []
    for sb in ps.get("sandboxes") or []:
        st = (sb.get("status") or "").lower()
        if st and st not in TERMINAL_SANDBOX_STATUSES:
            sid = sb.get("sandbox_short_id") or str(sb.get("sandbox_id", ""))[:12]
            active_sb.append(f"{sid}:{st}")
    try:
        out = subprocess.run(
            ["ps", "-eo", "pid=,args="], text=True, capture_output=True, timeout=10
        ).stdout
        host_procs = [
            line.strip() for line in out.splitlines()
            if "review_bid.py" in line and "cleanup_sources.py" not in line
        ]
    except Exception:
        host_procs = []
    parts = []
    if active_runs:
        parts.append("runs=" + ",".join(active_runs))
    if active_sb:
        parts.append("sandboxes=" + ",".join(active_sb))
    if host_procs:
        parts.append("host_proc=" + "; ".join(host_procs[:3]))
    return "; ".join(parts) if parts else None


def is_report(name: str) -> bool:
    p = Path(name)
    return p.suffix.lower() in REPORT_EXTS and any(h in name.lower() for h in REPORT_HINTS)


def archive_report(src: Path, tag: str, apply: bool) -> None:
    dst_dir = ARCHIVE / tag
    dst = dst_dir / src.name
    if not apply:
        print(f"  [dry-run] 将归档报告 {src} -> {dst}")
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size == src.stat().st_size:
        return
    shutil.copy2(src, dst)


def clean_dir(directory: Path, tag: str, cutoff: float | None, apply: bool) -> tuple[int, int]:
    """清理单个目录顶层的源文件；返回 (deleted, archived)。"""
    deleted = archived = 0
    if not directory.is_dir():
        return 0, 0
    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        print(f"[warn] 无法读取 {directory}: {exc}")
        return 0, 0
    for p in entries:
        if p.is_symlink() or not p.is_file():
            continue
        name = p.name
        if name in PROTECTED_NAMES:
            continue
        if is_report(name):
            archive_report(p, tag, apply)
            archived += 1
            continue
        if p.suffix.lower() not in SOURCE_EXTS:
            continue
        mtime = p.stat().st_mtime
        if cutoff is not None and mtime > cutoff:
            continue  # 最近一次成功审核之后上传的文件：未审核，先保留
        size = p.stat().st_size
        if apply:
            try:
                p.unlink()
                deleted += 1
                print(f"  [deleted] {p} ({size} bytes)")
            except OSError as exc:
                print(f"[warn] 删除失败 {p}: {exc}")
        else:
            deleted += 1
            print(f"  [dry-run] 将删除 {p}")
    return deleted, archived


def main() -> int:
    ap = argparse.ArgumentParser(description="清理已审核的标书源文件，保留审核报告")
    ap.add_argument("--apply", action="store_true", help="真正执行删除（默认仅预览）")
    ap.add_argument("--all", action="store_true", help="不检查审核记录，删除全部源文件")
    ap.add_argument("--only-reviewed", action="store_true", help="只清理最近一次成功审核之前的源文件（默认）")
    ap.add_argument("--cutoff-ts", type=float, default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()

    guard = running_audit_guard()
    if guard:
        print(f"[skip] 存在审核任务正在运行，本次不清理任何文件（{guard}）")
        return 0

    cutoff = None
    if not args.all:
        cutoff = args.cutoff_ts
        if cutoff is None:
            cutoff = latest_success_ts()
        if cutoff is None:
            print("[skip] 无成功审核记录（或无法读取），不删除任何源文件（可手动加 --all）")
            return 0
        print(f"[info] 仅清理修改时间 <= 最近成功审核完成时间 {datetime.fromtimestamp(cutoff).isoformat()} 的源文件")

    targets: list[tuple[Path, str]] = []
    # 1) 项目 workspace 模板顶层
    targets.append((WORKSPACE, "workspace"))
    # 2) 沙箱 workspace（运行副本）
    if SANDBOXES.is_dir():
        for d in sorted(SANDBOXES.iterdir()):
            if d.is_dir() and d.name != ".lifecycle":
                targets.append((d / "workspace", f"sandbox_{d.name[:12]}"))
    # 3) daemon 保存的工作区快照
    if SNAPSHOTS.is_dir():
        for d in sorted(SNAPSHOTS.iterdir()):
            if d.is_dir():
                targets.append((d / "content", f"snapshot_{d.name[:12]}"))
    # 4) 全量审核临时工作副本
    if PRIVATE.is_dir():
        for d in sorted(PRIVATE.iterdir()):
            if d.is_dir() and d.name.startswith("real_workspace"):
                targets.append((d, f"private_{d.name}"))

    total_deleted = total_archived = 0
    for d, tag in targets:
        if not d.is_dir():
            continue
        print(f"[scan] {d}")
        nd, na = clean_dir(d, tag, cutoff, args.apply)
        total_deleted += nd
        total_archived += na

    mode = "APPLIED" if args.apply else "DRY-RUN"
    print(f"[summary] mode={mode} deleted={total_deleted} archived_reports={total_archived} cutoff={'all' if args.all else 'last-success'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""依赖漏洞审计：读 uv.lock 里的版本，批量问 OSV（Google 开源漏洞库）。

只用标准库，CI/离线机器上都能跑（只要求能访问 https://api.osv.dev）。

    python -m backend.scripts.dependency_audit                 # 打印报告
    python -m backend.scripts.dependency_audit --fail-on-vuln  # 有漏洞时退出码 1（给 CI 用）
    python -m backend.scripts.dependency_audit --proxy http://127.0.0.1:7890
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL = "https://api.osv.dev/v1/vulns/"
BATCH_SIZE = 500


def _lock_packages(lock_path: Path) -> list[tuple[str, str]]:
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    packages: list[tuple[str, str]] = []
    for item in data.get("package", []):
        name = item.get("name")
        version = item.get("version")
        if not name or not version:
            continue  # 本地/可编辑包没有版本号，跳过
        # uv.lock 里可能同时出现 Windows 专用包（pywin32 等），保留，审计宁可多问
        packages.append((name, version))
    unique = sorted(dict.fromkeys(packages))
    return unique


def _post(url: str, payload: dict[str, Any], proxy: str | None) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}) if proxy else urllib.request.ProxyHandler({})
    )
    with opener.open(request, timeout=60) as response:  # noqa: S310 - 固定 https 端点
        return json.loads(response.read().decode("utf-8"))


def _get(url: str, proxy: str | None) -> dict[str, Any]:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}) if proxy else urllib.request.ProxyHandler({})
    )
    with opener.open(url, timeout=60) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def _severity(vuln: dict[str, Any]) -> str:
    for entry in vuln.get("severity") or []:
        score = str(entry.get("score", ""))
        if score:
            return score.split("/")[0][:20]
    for entry in vuln.get("database_specific", {}).get("severity") or []:
        if isinstance(entry, str):
            return entry
    return "-"


def _fixed_versions(vuln: dict[str, Any], package: str) -> str:
    fixed: set[str] = set()
    for affected in vuln.get("affected") or []:
        ranges = affected.get("ranges") or []
        for item in ranges:
            for event in item.get("events") or []:
                if event.get("fixed"):
                    fixed.add(str(event["fixed"]))
    return ", ".join(sorted(fixed)) if fixed else "-"


def audit(lock_path: Path, proxy: str | None) -> list[dict[str, str]]:
    packages = _lock_packages(lock_path)
    findings: list[dict[str, str]] = []
    for start in range(0, len(packages), BATCH_SIZE):
        chunk = packages[start : start + BATCH_SIZE]
        payload = {
            "queries": [
                {"package": {"name": name, "ecosystem": "PyPI"}, "version": version} for name, version in chunk
            ]
        }
        result = _post(OSV_BATCH_URL, payload, proxy)
        for (name, version), item in zip(chunk, result.get("results", []), strict=False):
            for vuln in item.get("vulns") or []:
                vuln_id = vuln.get("id", "?")
                detail = _get(OSV_VULN_URL + vuln_id, proxy)
                findings.append(
                    {
                        "package": name,
                        "version": version,
                        "id": vuln_id,
                        "severity": _severity(detail),
                        "fixed": _fixed_versions(detail, name),
                        "summary": (detail.get("summary") or detail.get("details", "")[:120]).replace("\n", " "),
                    }
                )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用 OSV 审计 Python 依赖")
    parser.add_argument("--lock", default="uv.lock", help="uv.lock 路径")
    parser.add_argument("--proxy", default=None, help="例如 http://127.0.0.1:7890")
    parser.add_argument("--fail-on-vuln", action="store_true", help="发现漏洞时退出码 1")
    args = parser.parse_args(argv)

    lock_path = Path(args.lock)
    if not lock_path.exists():
        raise SystemExit(f"找不到 {lock_path}")

    packages = _lock_packages(lock_path)
    print(f"审计 {len(packages)} 个依赖（来源：{lock_path}）")
    findings = audit(lock_path, args.proxy)
    if not findings:
        print("未发现已知漏洞。")
        return 0

    print(f"\n发现 {len(findings)} 条：\n")
    print(f"{'package':<28}{'version':<12}{'severity':<12}{'fixed':<16}id")
    for item in findings:
        print(
            f"{item['package']:<28}{item['version']:<12}{item['severity']:<12}"
            f"{item['fixed']:<16}{item['id']}"
        )
    if args.fail_on_vuln:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

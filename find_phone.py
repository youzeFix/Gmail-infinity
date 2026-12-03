#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
find_phone.py — 在局域网里找出 iQOO Neo5S 的 IP，并尝试恢复 ADB

背景: 打开 OTG 后 Type-C 口被扩展坞占用，电脑直连 USB 的 ADB 断了。
      若手机拿到了有线 IP，可以用 adb connect <ip>:5555 恢复控制。
      (前提: 之前执行过 adb tcpip 5555；或已开启『无线调试』)
"""
import socket
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")


def sh(cmd, timeout=60):
    try:
        r = subprocess.run([ADB, "shell", cmd], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:  # noqa: BLE001
        return f"[ERR {e}]"


def scan(sub="192.168.3."):
    """并发 ping 扫网段，找在线主机"""
    print(f"扫描 {sub}1-254 …")
    alive = []
    for i in range(1, 255):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.15)
        try:
            # 用 TCP connect 探 5555 (ADB) 和 80/443
            for port in (5555,):
                s2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s2.settimeout(0.2)
                r = s2.connect_ex((f"{sub}{i}", port))
                s2.close()
                if r == 0:
                    alive.append((f"{sub}{i}", port))
                    break
        finally:
            s.close()
    return alive


def main():
    print("=== 1. 已知 ARP 条目 ===")
    import re
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-NetNeighbor -AddressFamily IPv4 | "
                        "Where-Object {$_.State -ne 'Unreachable' -and "
                        "$_.IPAddress -like '192.168.3.*'} | "
                        "ForEach-Object { \"$($_.IPAddress) $($_.LinkLayerAddress)\" }"],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=60)
    for line in r.stdout.splitlines():
        if line.strip():
            print("  ", line.strip())

    print("\n=== 2. 探测 ADB 5555 端口 ===")
    found = scan()
    if found:
        for ip, port in found:
            print(f"  ✅ {ip}:{port} 开放")
            print("     尝试连接:", sh(f"connect {ip}:{port}", timeout=30))
        print("\n=== 3. adb devices ===")
        print(" ", sh("devices -l"))
    else:
        print("  (没有主机开放 5555 —— 手机未开 TCP 调试，或有线上网还没生效)")

    print("\n=== 4. 全面扫常用端口找手机 ===")
    targets = []
    for i in range(1, 255):
        ip = f"192.168.3.{i}"
        for port in (5555, 5554, 8000, 8080, 5556):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.08)
            if s.connect_ex((ip, port)) == 0:
                targets.append((ip, port))
            s.close()
    if targets:
        for ip, port in targets:
            print(f"  {ip}:{port}")
    else:
        print("  (无)")

    return 0


if __name__ == "__main__":
    sys.exit(main())

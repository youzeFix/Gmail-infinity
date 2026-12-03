#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
watch_ethernet.py — 插上 USB 转 RJ45 网卡/扩展坞时，实时抓取全部关键证据

用法:
    python watch_ethernet.py            # 监视 120 秒
    python watch_ethernet.py --seconds 300

为什么需要它:
    之前插上网线时状态栏出现「双向箭头 + 感叹号」，但框架层
    (dumpsys ethernet) 的 IP Configurations 是空的 —— 说明链路建立过
    但 DHCP 没拿到地址。这个脚本在插入瞬间抓:
      - USB 枚举出的 VID/PID (判断网卡芯片型号)
      - 内核生成的接口名 (eth0 还是 usb0 —— 决定框架认不认)
      - DHCP 尝试过程
      - vivo OTG 状态
"""
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ADB = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
       r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
       r"\platform-tools\adb.exe")


def sh(cmd, timeout=30):
    try:
        r = subprocess.run([ADB, "shell", cmd], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:  # noqa: BLE001
        return f"[ERR {e}]"


def usb_devices():
    """枚举 USB 总线上所有设备 (含 VID/PID/产品名)"""
    out = sh("for d in /sys/bus/usb/devices/*; do "
             "v=$(cat $d/idVendor 2>/dev/null); "
             "p=$(cat $d/idProduct 2>/dev/null); "
             "n=$(cat $d/product 2>/dev/null); "
             "[ -n \"$v\" ] && echo \"$(basename $d) $v:$p $n\"; done")
    return [l for l in out.splitlines() if l.strip() and " " in l]


def net_ifaces():
    return sorted(sh("ls /sys/class/net/").split())


def eth_state():
    out = sh("dumpsys ethernet")
    keep = []
    for line in out.splitlines():
        s = line.strip()
        if any(k in s for k in ("Ethernet State", "IP Address", "Interface",
                                 "Tracking", "Configurations", "LinkAddress",
                                 "DhcpClient", "DhcpResults", "ethernet",
                                 "Ethernet")):
            if s:
                keep.append(s)
    return keep


def dhcp_log():
    out = sh("logcat -d -v brief 2>/dev/null | grep -iE 'dhcp|EthernetTracker|"
             "EthernetNetworkFactory|IpClient|netd.*ether|LinkProperties' | tail -25")
    return out


def usb_state():
    out = sh("dumpsys usb")
    keys = ("host_connected", "current_functions", "power_role", "data_role",
            "source_power", "sink_power")
    res = []
    for line in out.splitlines():
        s = line.strip()
        for k in keys:
            if s.startswith(k + "=") or s == k + "=false":
                res.append(s)
                break
    return res[:12]


def snapshot(tag):
    print(f"\n───────── {tag} ─────────")
    print("  USB 设备:")
    for d in usb_devices():
        print("   ", d)
    print("  接口:", ", ".join(net_ifaces()))
    us = usb_state()
    if us:
        print("  USB 角色:", " | ".join(dict.fromkeys(us)))
    es = eth_state()
    if es:
        print("  以太网:")
        for l in es[:14]:
            print("   ", l[:130])


def main():
    secs = 120
    if "--seconds" in sys.argv:
        secs = int(sys.argv[sys.argv.index("--seconds") + 1])

    print("=" * 60)
    print(f"监视 {secs} 秒 —— 请在此期间插上 USB 转 RJ45 网卡 + 网线")
    print("=" * 60)
    print("\n[初始状态]")
    snapshot("插入前")

    print("\n[插线后请等我 20~40 秒，DHCP 才有结果]")

    baseline = set(net_ifaces())
    seen = set(baseline)
    t0 = time.time()
    last_report = 0

    while time.time() - t0 < secs:
        time.sleep(2)
        now = set(net_ifaces())
        new = now - seen
        if new:
            seen |= now
            el = int(time.time() - t0)
            print(f"\n[{el:>3}s] ⚡ 出现新接口: {sorted(new)}")
            for n in sorted(new):
                if n.startswith(("eth", "usb", "enx")):
                    mac = sh(f"cat /sys/class/net/{n}/address")
                    mtu = sh(f"cat /sys/class/net/{n}/mtu")
                    print(f"        {n}  mac={mac}  mtu={mtu}")
            snapshot(f"接口变化 @{el}s")
            dh = dhcp_log()
            if dh:
                print("  DHCP/以太网日志:")
                for l in dh.splitlines()[-12:]:
                    print("   ", l[:140])

        # 每 15 秒刷新一次 DHCP 状态（DHCP 可能成功但没新接口）
        el = int(time.time() - t0)
        if el - last_report >= 15:
            last_report = el
            dh = dhcp_log()
            newdh = [l for l in dh.splitlines() if l.strip()]
            if newdh:
                print(f"\n[{el:>3}s] DHCP 日志更新:")
                for l in newdh[-8:]:
                    print("   ", l[:140])

    print("\n" + "=" * 60)
    snapshot("结束")
    dh = dhcp_log()
    if dh:
        print("\n=== 最终 DHCP 日志 ===")
        for l in dh.splitlines()[-30:]:
            print(" ", l[:150])
    return 0


if __name__ == "__main__":
    sys.exit(main())

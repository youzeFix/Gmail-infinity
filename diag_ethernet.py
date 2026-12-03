#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diag_ethernet.py — iQOO Neo5S 有线网卡(USB 转 RJ45)能力诊断

回答三个问题：
  1. 状态栏"双向箭头 + 感叹号"从哪来
  2. 内核/框架是否真的支持 USB 网卡直连有线
  3. 之前插网线时网卡驱动到底有没有被加载过

用法:
    python diag_ethernet.py            # 静态体检
    python diag_ethernet.py --watch    # 持续监视 eth/usb 网卡出现
"""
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
        return f"[失败] {e}"


def sec(title):
    print(f"\n=== {title} ===")


def main():
    print("设备:")
    print(" ", sh("getprop ro.product.model; getprop ro.build.version.release"))

    sec("① USB gadget 模式（那两条命令控制的）")
    print("  persist.sys.usb.config =", sh("getprop persist.sys.usb.config"))
    print("  sys.usb.config         =", sh("getprop sys.usb.config"))
    print("  sys.usb.state          =", sh("getprop sys.usb.state"))
    print("  usb_networking_enabled =",
          sh("settings get global usb_networking_enabled") or "(未设置)")
    print("  当前 USB functions     =", sh("svc usb getFunctions"))

    sec("② USB host 侧（RJ45 网卡走这条路）")
    usb = sh("dumpsys usb")
    for key in ("host_connected", "audio_accessory_connected", "current_functions",
                "power_role", "data_role", "sink_power", "source_power"):
        for line in usb.splitlines():
            if key in line:
                print("  ", line.strip()[:120])
                break
    print("  usb_role 切换能力:")
    for line in usb.splitlines():
        s = line.strip()
        if s.startswith(("power_role=", "data_role=")):
            print("    ", s)

    sec("③ 以太网框架状态")
    eth = sh("dumpsys ethernet")
    for line in eth.splitlines()[:14]:
        if line.strip():
            print("  ", line.strip()[:130])
    print("  --- 接口名过滤器 (决定哪些网卡会被自动接管) ---")
    for line in eth.splitlines():
        if "interface name filter" in line:
            print("  ", line.strip())

    sec("④ 内核 USB 网卡驱动（已加载 = 之前插过网卡）")
    mods = sh("ls /sys/module/").split()
    want = [m for m in mods if any(k in m for k in
            ("cdc_ether", "r8152", "asix", "ax88179", "net1080", "usbnet",
             "rndis", "cdc_ncm", "ncm"))]
    print("  已加载:", ", ".join(want) if want else "(无)")
    print("  说明: cdc_ether/asix/ax88179/r8152/net1080 = USB 网卡芯片驱动")
    print("  接口命名惯例:")
    print("    r8152 / asix / ax88179 -> eth0   (匹配框架过滤 eth\\d ✅)")
    print("    cdc_ether (纯 ECM 网卡) -> usb0  (不匹配 eth\\d ❌)")

    sec("⑤ 现有网卡接口")
    nets = sh("ls /sys/class/net/").split()
    print("  ", ", ".join(nets))
    eth_like = [n for n in nets if n.startswith("eth") or n.startswith("usb")
                or n.startswith("enx")]
    print("  有线候选:", ", ".join(eth_like) if eth_like else "(当前无 —— 网线已拔)")

    sec("⑥ dmesg 里的 USB 网卡痕迹")
    d = sh("dmesg 2>/dev/null | grep -iE 'usb|ethernet|r8152|cdc|asix|ax88179|eth0|usb0'"
           " | tail -40")
    print(d if d else "  (shell 无权读 dmesg 或无相关记录)")

    sec("⑦ 功能特性")
    feats = sh("pm list features")
    for f in ("android.hardware.usb.host", "android.hardware.usb.accessory",
              "android.hardware.type.ethernet"):
        print(f"  {'✅' if f in feats else '❌'} {f}")

    if "--watch" in sys.argv:
        sec("监视模式：现在插上 USB 转 RJ45 网卡 + 网线")
        seen = set()
        for i in range(40):
            nets = set(sh("ls /sys/class/net/").split())
            new = nets - seen
            if new:
                seen |= new
                print(f"  [{i*3:>3}s] 新接口: {new}")
                for n in new:
                    if n.startswith(("eth", "usb", "enx")):
                        print("       ", sh(f"cat /sys/class/net/{n}/address"))
                eth = sh("dumpsys ethernet")
                for line in eth.splitlines():
                    if ("IP Configurations" in line or "eth" in line
                            or "Tracking" in line):
                        print("        ", line.strip()[:120])
            time.sleep(3)
        print("  监视结束")

    return 0


if __name__ == "__main__":
    sys.exit(main())

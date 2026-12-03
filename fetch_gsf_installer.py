#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从小米应用商店搜索并下载 谷歌服务框架 安装器 APK"""
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def fetch(url, timeout=25):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    return urllib.request.urlopen(req, timeout=timeout).read().decode(
        "utf-8", "replace")


html = fetch("https://app.mi.com/search?key=%E8%B0%B7%E6%AD%8C%E6%9C%8D%E5%8A%A1"
             "%E6%A1%86%E6%9E%B6")
apps = re.findall(r'href="(/details\?id=[^"]+)"[^>]*>([^<]+)<', html)
if not apps:
    print("搜索页无结果，前 500 字符:")
    print(html[:500])
    sys.exit(1)
for u, name in apps[:10]:
    print(name.strip(), "->", u)

# 选第一个（谷歌服务框架）
details_path, name = apps[0]
detail = fetch("https://app.mi.com" + details_path)
# 下载链接: /download/<id>
m = re.search(r'href="(/download/\d+[^"]*)"', detail)
if not m:
    # id 从 details 里取
    mid = re.search(r"id=(\d+)", details_path)
    dl = f"/download/{mid.group(1)}" if mid else None
else:
    dl = m.group(1)
if not dl:
    print("未找到下载链接")
    sys.exit(1)
print("下载链接:", dl)

apk_req = urllib.request.Request("https://app.mi.com" + dl)
apk_req.add_header("User-Agent", UA)
data = urllib.request.urlopen(apk_req, timeout=120).read()
print(f"下载大小: {len(data) // 1024} KB")
with open("tools_gms_installer.apk", "wb") as f:
    f.write(data)
print("已保存: tools_gms_installer.apk")

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 APKPure 下载 Google 服务组件 (GSF/GMS)，解包后 ADB 安装到小米"""
import io
import json
import sys
import urllib.request
import zipfile

sys.stdout.reconfigure(encoding="utf-8")

PROXY = urllib.request.ProxyHandler(
    {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"})
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0"


def fetch(url, timeout=120):
    opener = urllib.request.build_opener(PROXY)
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    return opener.open(req, timeout=timeout).read()


targets = [
    ("com.google.android.gsf", "gsf"),
    ("com.google.android.gms", "gms"),
]
for pkg, short in targets:
    url = f"https://d.apkpure.com/b/XAPK/{pkg}?version=latest"
    print(f"下载 {pkg} ...")
    try:
        data = fetch(url)
        print(f"  {len(data) // 1024} KB, magic: {data[:4]}")
        name = f"tools\\{short}.xapk"
        with open(name, "wb") as f:
            f.write(data)
        # XAPK/APKM = zip，列出内容
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
            names = zf.namelist()
            print(f"  包内容 ({len(names)}): {[n for n in names if n.endswith('.apk')][:8]}")
            with open(f"tools\\{short}.namelist.json", "w") as f:
                json.dump(names, f)
        except Exception as e:
            print(f"  非 zip 包: {e}")
    except Exception as e:
        print(f"  失败: {e}")

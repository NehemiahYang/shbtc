#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nextgen.html 안의 <script> 를 esprima 로 문법 검사합니다 (배포 전 확인용)."""
import os
import re
import sys

import esprima

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = os.path.join(BASE, "nextgen.html")

html = open(HTML, encoding="utf-8").read()
s0 = html.index("<script>") + len("<script>")
s1 = html.index("</script>", s0)
js = html[s0:s1]
# 줄 번호를 맞추기 위해 앞부분을 같은 줄 수만큼 개행으로 채웁니다.
prefix = "\n" * html[:s0].count("\n")
try:
    esprima.parseScript(prefix + js)
    print("JS 문법 OK (%d lines)" % js.count("\n"))
except Exception as exc:  # noqa: BLE001
    print("JS 문법 오류:", exc)
    line = getattr(exc, "lineNumber", 0) or 0
    lines = (prefix + js).split("\n")
    if line:
        for i in range(max(1, line - 3), min(len(lines), line + 2) + 1):
            print("%5d %s" % (i, lines[i - 1]))
    sys.exit(1)

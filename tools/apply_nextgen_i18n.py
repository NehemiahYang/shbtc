#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""가족 성경 탐험(/nextgen) 영문 사전 빌드 도구.

하는 일
  1) tools/i18n/nextgen_*.json 을 하나로 합칩니다 (키가 겹치면 값이 같은지 확인).
  2) nextgen.html 의 I18N 사전 블록(/* I18N-BEGIN */ … /* I18N-END */)을 다시 씁니다.
  3) <script> 안의 한국어 문자열 리터럴을 H('…') 로 감쌉니다 (이미 감싼 것은 건너뜀).
     – H() 는 영어 화면일 때만 사전으로 바꾸므로, 한국어 화면 글자는 그대로입니다.

  python3 tools/apply_nextgen_i18n.py            # 적용
  python3 tools/apply_nextgen_i18n.py --dry-run  # 바뀔 개수만 확인
"""
import glob
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = os.path.join(BASE, "nextgen.html")
HANGUL = re.compile(r"[\uac00-\ud7a3]")

# 이 리터럴들은 화면 글이 아니라 코드가 쓰는 값이라 감싸지 않습니다.
SKIP_LITERALS = {
    "명", "개", "위", "말씀", "가족", "조용히", "가족 ",
    "\\n",
}


def load_pairs():
    pairs = {}
    for path in sorted(glob.glob(os.path.join(BASE, "tools", "i18n", "nextgen_*.json"))):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            if k.startswith("_"):
                continue
            if k in pairs and pairs[k] != v:
                raise SystemExit("duplicate key with different value: %r" % k)
            pairs[k] = v
    return pairs


def js_str(s):
    return json.dumps(s, ensure_ascii=False)


def i18n_block(pairs):
    lines = ["  var I18N = {"]
    for k in sorted(pairs):
        lines.append("    %s: %s," % (js_str(k), js_str(pairs[k])))
    lines.append("  };")
    return "\n".join(lines)


def wrap_literals(js, pairs, dry=False):
    """<script> 본문에서 한국어가 든 '…' 리터럴을 H('…') 로 감쌉니다."""
    out = []
    i = 0
    wrapped = 0
    n = len(js)
    while i < n:
        c = js[i]
        # 주석·정규식은 건드리지 않습니다: // 줄 주석은 줄 끝까지, /* */ 는 닫힘까지 복사
        if c == "/" and js.startswith("//", i):
            j = js.find("\n", i)
            j = n if j < 0 else j
            out.append(js[i:j])
            i = j
            continue
        if c == "/" and js.startswith("/*", i):
            j = js.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(js[i:j])
            i = j
            continue
        if c == "'":
            # 리터럴 하나를 통째로 읽습니다 (이스케이프 고려)
            j = i + 1
            buf = []
            ok = True
            while j < n:
                ch = js[j]
                if ch == "\\":
                    buf.append(js[j:j + 2])
                    j += 2
                    continue
                if ch == "'":
                    break
                if ch == "\n":
                    ok = False
                    break
                buf.append(ch)
                j += 1
            if not ok or j >= n:
                out.append(c)
                i += 1
                continue
            body = "".join(buf)
            closing = j + 1
            before = "".join(out)[-3:]
            after = js[closing:closing + 2].lstrip()
            already = before.endswith("H(") or before.endswith("T(")
            is_key = after.startswith(":")      # { '키': 값 } 의 키는 감싸면 문법 오류
            if HANGUL.search(body) and not already and not is_key and body.strip() not in SKIP_LITERALS:
                out.append("H(%s)" % js[i:closing])
                wrapped += 1
            else:
                out.append(js[i:closing])
            i = closing
            continue
        out.append(c)
        i += 1
    return "".join(out), wrapped


def main():
    dry = "--dry-run" in sys.argv
    pairs = load_pairs()
    html = open(HTML, encoding="utf-8").read()

    # 1) 사전 블록 다시 쓰기
    block = i18n_block(pairs)
    new_html, count = re.subn(
        r"  var I18N = \{[\s\S]*?  /\* I18N-END \*/",
        block + "\n  /* I18N-BEGIN */\n  /* I18N-END */",
        html,
        count=1,
    )
    if count != 1:
        raise SystemExit("I18N 마커를 찾지 못했습니다")
    html = new_html

    # 2) script 본문의 한국어 리터럴 감싸기 (사전 블록은 제외)
    s0 = html.index("<script>") + len("<script>")
    s1 = html.index("</script>", s0)
    js = html[s0:s1]
    b0 = js.index("  var I18N = {")
    b1 = js.index("  /* I18N-END */") + len("  /* I18N-END */")
    head_js, tail_js = js[:b0], js[b1:]
    new_head, w1 = wrap_literals(head_js, pairs)
    new_tail, w2 = wrap_literals(tail_js, pairs)
    html = html[:s0] + new_head + js[b0:b1] + new_tail + html[s1:]
    wrapped = w1 + w2

    print("사전 항목 %d개 · 새로 감싼 리터럴 %d개" % (len(pairs), wrapped))
    if not dry:
        open(HTML, "w", encoding="utf-8").write(html)
        print("nextgen.html 에 적용했습니다")


if __name__ == "__main__":
    main()

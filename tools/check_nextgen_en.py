#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""가족 성경 탐험(/nextgen) 영어 화면 점검 — 로컬 헤드리스 크로미움(390×844).

· 라이브(또는 지정 주소)를 폰 크기로 열고, EN 으로 바꾼 뒤 화면을 차례로 다니며
  화면에 남은 한국어 글자와 JS 오류를 모아 출력합니다.
· 스크린샷은 OUT 폴더에 저장합니다.

  LD_LIBRARY_PATH=/workspace/.libs/root/usr/lib/x86_64-linux-gnu \
  python3 tools/check_nextgen_en.py [--base URL] [--shots DIR] [--play]
"""
import argparse
import os
import re
import sys

from playwright.sync_api import sync_playwright

HANGUL = re.compile(r"[\uac00-\ud7a3]")

# 화면에 남은 한국어를 모으는 함수 (보이는 글자만)
SCAN_JS = r"""
() => {
  const out = [];
  const seen = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
  let n;
  while ((n = walker.nextNode())) {
    const el = n.parentElement;
    if (!el) continue;
    const tag = el.tagName;
    if (tag === 'SCRIPT' || tag === 'STYLE') continue;
    const txt = (n.nodeValue || '').trim();
    if (!txt || !/[\uac00-\ud7a3]/.test(txt)) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || el.offsetParent === null) continue;
    const key = txt;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ text: txt, tag: tag, cls: (el.className || '').toString().slice(0, 40) });
  }
  return out;
}
"""


def scan(page, label, results):
    items = page.evaluate(SCAN_JS)
    if items:
        results.append((label, items))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default='https://shbtc-app.onrender.com')
    ap.add_argument('--shots', default='')
    ap.add_argument('--play', action='store_true', help='검증용 임시 가정으로 실제 게임까지 진행')
    ap.add_argument('--phone', default='01099997777')
    ap.add_argument('--name', default='Zion')
    ap.add_argument('--code', default='7777')
    args = ap.parse_args()

    errors = []
    results = []
    shots = args.shots
    if shots:
        os.makedirs(shots, exist_ok=True)

    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=2,
                            is_mobile=True, has_touch=True, locale='en-US')
        page = ctx.new_page()
        page.on('console', lambda m: errors.append(('console:' + m.type, m.text)) if m.type == 'error' else None)
        page.on('pageerror', lambda e: errors.append(('pageerror', str(e))))

        page.goto(args.base + '/nextgen?nolog=1', wait_until='networkidle')
        # EN 으로 전환 (KO 상태였더라도)
        try:
            page.evaluate("localStorage.setItem('shbtc.lang','en')")
            page.reload(wait_until='networkidle')
        except Exception as exc:  # noqa: BLE001
            print('lang switch failed:', exc)
        page.wait_for_timeout(700)
        scan(page, 'start(EN)', results)
        if shots:
            page.screenshot(path=os.path.join(shots, 'nextgen_en_start.png'), full_page=False)

        if args.play:
            page.fill('#fName', args.name)
            page.fill('#fPhone', args.phone)
            page.fill('#fCode', args.code)
            page.click('#startBtn')
            page.wait_for_timeout(1600)
            scan(page, 'home(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_home.png'))

            # 주일 성경탐험 → 퀴즈
            page.click('[data-tab="sunday"]')
            page.wait_for_timeout(700)
            scan(page, 'sunday(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_games.png'))

            page.click('[data-course="quiz"]')
            page.wait_for_timeout(700)
            scan(page, 'quiz(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_quiz.png'))
            # 보기 하나 눌러 피드백 문구까지
            page.click('#opts .opt')
            page.wait_for_timeout(600)
            scan(page, 'quiz-feedback(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_quiz_fb.png'))

            page.click('#btnBack')
            page.wait_for_timeout(500)
            page.click('[data-course="puzzle"]')
            page.wait_for_timeout(700)
            scan(page, 'puzzle(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_puzzle.png'))
            page.click('#btnBack')
            page.wait_for_timeout(400)

            page.click('[data-course="buddy"]')
            page.wait_for_timeout(700)
            scan(page, 'buddy(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_buddy.png'))
            page.click('#btnBack')
            page.wait_for_timeout(400)

            # 주중 성경탐험
            page.click('[data-tab="week"]')
            page.wait_for_timeout(700)
            scan(page, 'week(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_week.png'))

            # MY 달란트
            page.click('[data-tab="talent"]')
            page.wait_for_timeout(900)
            scan(page, 'talent(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_talent.png'))

            # 진행 가이드
            page.click('[data-tab="guide"]')
            page.wait_for_timeout(700)
            scan(page, 'guide(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_guide.png'))

            # 설정 시트
            page.click('#btnSettings')
            page.wait_for_timeout(400)
            scan(page, 'settings(EN)', results)
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_en_settings.png'))
            page.click('#btnCloseSheet')
            page.wait_for_timeout(300)

            # 홈으로 돌아와 오늘의 탐험
            page.click('[data-tab="home"]')
            page.wait_for_timeout(600)
            scan(page, 'home-again(EN)', results)

            # 언어를 다시 KO 로 돌려 한국어 화면이 온전한지
            page.evaluate("localStorage.setItem('shbtc.lang','ko')")
            page.reload(wait_until='networkidle')
            page.wait_for_timeout(900)
            res_ko = page.evaluate("() => document.body.innerText.slice(0, 400)")
            if shots:
                page.screenshot(path=os.path.join(shots, 'nextgen_ko_after.png'))
            print('--- KO 화면 첫 400자 ---')
            print(res_ko)

        print('--- JS 오류 ---')
        if not errors:
            print('(없음)')
        for kind, msg in errors:
            print(kind, msg[:300])

        print('--- 남은 한국어 (EN 화면) ---')
        if not results:
            print('(없음)')
        for label, items in results:
            print('[%s]' % label)
            for it in items:
                print('   -', it['text'][:120], '|', it['tag'], it['cls'])
        b.close()


if __name__ == '__main__':
    main()

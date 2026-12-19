#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""성현벧엘교회 교인 소통 앱 - 백엔드 (Flask + SQLite)

- 데이터는 DATA_DIR(없으면 현재 디렉터리) 안의 church.sqlite3 에 저장합니다.
- 모든 공개 데이터는 /api/load 로, 사람별 데이터는 토큰 인증을 거친 라우트로 나갑니다.
- 비로그인 방문자(guest)는 브라우저마다 하나씩 발급되는 익명 키(X-Guest 헤더·shbtc_guest 쿠키)로
  은혜/아멘·기도요청 반응의 중복을 막습니다. 댓글과 교인 게시판은 로그인한 교인만 씁니다.
- 비밀 값은 코드가 아니라 환경변수로만 받습니다 (공개 저장소에 값을 두지 않습니다).
    PASTOR_INIT_PASSWORD : 담임목사 계정의 첫 비밀번호. 없으면 알려진 기본 비밀번호를 만들지 않습니다.
    PASTOR_SIGNUP_CODE   : 담임목사 회원가입 확인 코드. 없으면 담임목사 가입을 막습니다.
"""

import os
import re
import json
import hashlib
import secrets
import sqlite3
import datetime
import time
import urllib.parse
import urllib.request
import threading
from html import unescape as html_unescape

from flask import Flask, g, jsonify, request, send_from_directory, Response, redirect

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False

KST = datetime.timezone(datetime.timedelta(hours=9))
# 담임목사 기본 계정 아이디 (아이디는 비밀 값이 아닙니다)
PASTOR_USERNAME = (os.environ.get("PASTOR_INIT_USERNAME") or "yanghw").strip()
# 담임목사 가입 확인 코드 — 환경변수 PASTOR_SIGNUP_CODE 에서만 읽습니다. 비어 있으면 담임목사 가입을 막습니다.
PASTOR_CODE = (os.environ.get("PASTOR_SIGNUP_CODE") or "").strip()
# 담임목사 첫 비밀번호 — 환경변수 PASTOR_INIT_PASSWORD 에서만 읽습니다. 비어 있으면 알려진 비밀번호를 만들지 않습니다.
PASTOR_INIT_PASSWORD = (os.environ.get("PASTOR_INIT_PASSWORD") or "").strip()
TALENT_RULES = [
    {"key": "visit", "label": "매일 방문", "amount": 10},
    {"key": "medit", "label": "말씀 묵상", "amount": 10},
    {"key": "comment", "label": "의견·댓글", "amount": 10},
    {"key": "share", "label": "말씀 공유", "amount": 5},
    {"key": "post", "label": "게시판 글쓰기", "amount": 20},
    {"key": "invite", "label": "앱 초대", "amount": 5},
]
RULE_LABEL = {r["key"]: r["label"] for r in TALENT_RULES}
RULE_AMOUNT = {r["key"]: r["amount"] for r in TALENT_RULES}

# 말씀 묵상 카드(3:4) — 담임목사가 올린 카드 이미지가 없는 날에도 미리 준비한 그림을 보여 줄 날짜.
# 지금은 2026-12-11(고린도후서 11장 1~10절) 한 장만 들어 있습니다.
SERMON_CARD_FALLBACK = {"2026-12-11": "sermon-card-20261211.jpg"}
# 미니앱 판은 파일을 상대 경로로(api/..., 파일 이름) 내려 줍니다. 웹 판은 루트 경로(/api/...)로 내려 줍니다.
RELATIVE_ASSET_URLS = False

CHURCH = {
    "name": "성현벧엘교회",
    "english": "SUNG HYUN BETHEL CHURCH",
    "address": "서울 관악구 구암5길 6",
    "pastor": "양희원 담임목사",
    "phone": "070-4035-9158",
    "tagline": "매일 새벽 말씀으로 함께 걷는 믿음의 공동체",
    "motto": "2027 표어 · \u201c믿음으로 사는 삶\u201d",
    "dawn": "새벽기도회 오전 6시",
    "version": "1.5.4",
}


# ---------------------------------------------------------------- english (KO → EN)
#
# 영어(EN) 화면에 필요한 번역입니다.
#  · 글은 Google 번역의 공개 엔드포인트(clients5 · dict-chrome-ex)에 여러 개를 묶어 보내고,
#    그 경로가 막히면 MyMemory 무료 번역으로 한 번 더 시도합니다. (둘 다 열쇠가 필요 없는 경로)
#  · 성경 본문은 가능하면 영어 성경(bible-api.com · World English Bible, 공개역)에서 바로 받아
#    기계 번역보다 정확한 문장을 씁니다. 실패하면 번역으로 대신합니다.
#  · 성공한 번역만 DB(translations 표)에 남겨 다시 부르지 않습니다.
#  · 네트워크가 막히거나 실패하면 원문을 그대로 내려보내 화면이 비지 않게 합니다.

TRANS_BATCH_URL = "https://clients5.google.com/translate_a/t?client=dict-chrome-ex&sl=ko&tl=en"
TRANS_MEMORY_URL = "https://api.mymemory.translated.net/get"
TRANS_BIBLE_URL = "https://bible-api.com/"
TRANS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
TRANS_CHUNK_CHARS = 1500
TRANS_CHUNK_ITEMS = 8
TRANS_COOLDOWN_SEC = 180
_TRANS_STATE = {"fails": 0, "until": 0.0}
_TRANS_LOCK = threading.Lock()
_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")

CHURCH_EN = {
    "name": "Sung Hyun Bethel Church",
    "english": "SUNG HYUN BETHEL CHURCH",
    "address": "6 Guam 5-gil, Gwanak-gu, Seoul, Korea",
    "pastor": "Rev. Hee-won Yang",
    "phone": "070-4035-9158",
    "tagline": "A community of faith walking together through the daily dawn Word",
    "motto": "2027 Motto \u00b7 \u201cA Life Lived by Faith\u201d",
    "dawn": "Dawn Prayer 6:00 AM",
    "version": "1.5.4",
}

# 사람 이름 — 담임목사님은 영어 표기를 함께 둡니다(교인 이름은 그대로).
NAME_EN = {
    "양희원": "Hee-won Yang",
}

POSITION_EN = {
    "담임목사": "Senior Pastor",
    "목사": "Pastor",
    "강도사": "Licentiate",
    "전도사": "Evangelist",
    "장로": "Elder",
    "권사": "Deaconess",
    "안수집사": "Ordained Deacon",
    "집사": "Deacon",
    "성도": "Member",
}

# 성경 66권 (한국어 이름 → 영어 이름)
BIBLE_BOOKS = {
    "창세기": "Genesis", "출애굽기": "Exodus", "레위기": "Leviticus", "민수기": "Numbers",
    "신명기": "Deuteronomy", "여호수아": "Joshua", "사사기": "Judges", "룻기": "Ruth",
    "사무엘상": "1 Samuel", "사무엘하": "2 Samuel", "열왕기상": "1 Kings", "열왕기하": "2 Kings",
    "역대상": "1 Chronicles", "역대하": "2 Chronicles", "에스라": "Ezra", "느헤미야": "Nehemiah",
    "에스더": "Esther", "욥기": "Job", "시편": "Psalms", "잠언": "Proverbs",
    "전도서": "Ecclesiastes", "아가": "Song of Songs", "이사야": "Isaiah", "예레미야": "Jeremiah",
    "예레미야애가": "Lamentations", "에스겔": "Ezekiel", "다니엘": "Daniel", "호세아": "Hosea",
    "요엘": "Joel", "아모스": "Amos", "오바댜": "Obadiah", "요나": "Jonah", "미가": "Micah",
    "나훔": "Nahum", "하박국": "Habakkuk", "스바냐": "Zephaniah", "학개": "Haggai",
    "스가랴": "Zechariah", "말라기": "Malachi",
    "마태복음": "Matthew", "마가복음": "Mark", "누가복음": "Luke", "요한복음": "John",
    "사도행전": "Acts", "로마서": "Romans", "고린도전서": "1 Corinthians",
    "고린도후서": "2 Corinthians", "갈라디아서": "Galatians", "에베소서": "Ephesians",
    "빌립보서": "Philippians", "골로새서": "Colossians", "데살로니가전서": "1 Thessalonians",
    "데살로니가후서": "2 Thessalonians", "디모데전서": "1 Timothy", "디모데후서": "2 Timothy",
    "디도서": "Titus", "빌레몬서": "Philemon", "히브리서": "Hebrews", "야고보서": "James",
    "베드로전서": "1 Peter", "베드로후서": "2 Peter", "요한1서": "1 John", "요한2서": "2 John",
    "요한3서": "3 John", "유다서": "Jude", "요한계시록": "Revelation",
}
_BOOK_ALT = "|".join(sorted(BIBLE_BOOKS, key=len, reverse=True))
PASSAGE_RE = re.compile(
    r"(%s)\s*(\d{1,3})\s*(?:장|편)\s*(?:(\d{1,3})\s*(?:[~\u223c\-\u2013]\s*(\d{1,3}))?\s*절)?" % _BOOK_ALT
)
VERSE_TAIL_RE = re.compile(r"[(（]\s*(\d{1,3}(?:\s*[~\u223c\-\u2013]\s*\d{1,3})?)\s*절\s*[)）]\s*$")

# 이미 정확한 영어 문장을 알고 있는 구절 (설교 본문 그대로 · NIV)
#  2026-12-11 고린도후서 11장 2절
VERSE_KNOWN = {
    "2026-12-11": {
        "ref": "2",
        "text": (
            "I am jealous for you with a godly jealousy. I promised you to one husband, "
            "to Christ, so that I might present you as a pure virgin to him."
        ),
    },
}

SERMON_EN_KEYS = ("passage", "verse", "hymn", "intro_text", "message", "prayer_text", "closing_text")


def has_korean(text):
    return bool(_HANGUL_RE.search(text or ""))


def _http_get_json(url, timeout=7.0):
    req = urllib.request.Request(url, headers={"User-Agent": TRANS_UA})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8", "replace"))


def _http_post_form(url, pairs, timeout=7.0):
    data = urllib.parse.urlencode(pairs).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={"User-Agent": TRANS_UA, "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read().decode("utf-8", "replace")


def _gt_batch(texts, timeout=7.0):
    """Google 공개 번역에 여러 글을 한 번에 — 입력과 같은 순서의 번역 목록."""
    raw = _http_post_form(TRANS_BATCH_URL, [("q", t) for t in texts], timeout)
    data = json.loads(raw)
    if isinstance(data, str):
        data = [data]
    if not isinstance(data, list) or len(data) != len(texts):
        raise ValueError("unexpected translation response")
    out = []
    for item in data:
        if isinstance(item, list):
            item = "".join(str(x) for x in item if isinstance(x, str))
        out.append(str(item))
    return out


def _gapis_one(text, timeout=5.0):
    """translate.googleapis.com — 글 하나씩 번역 (clients5 가 막힌 서버에서 대비책)."""
    url = (
        "https://translate.googleapis.com/translate_a/single?client=gtx&sl=ko&tl=en&dt=t&q="
        + urllib.parse.quote(text)
    )
    req = urllib.request.Request(url, headers={"User-Agent": TRANS_UA})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        data = json.loads(res.read().decode("utf-8", "replace"))
    segs = (data[0] if isinstance(data, list) and data else []) or []
    out = "".join(str(s[0]) for s in segs if isinstance(s, list) and s and s[0])
    if not out.strip():
        raise ValueError("empty")
    return out


def _mymemory(text, timeout=7.0):
    """MyMemory 무료 번역 — 500자 제한이 있어 줄·문장 단위로 나누어 보냅니다."""
    out = []
    for line in (text or "").split("\n"):
        if not line.strip():
            out.append("")
            continue
        parts, buf = [], line
        while len(buf) > 450:
            cut = buf.rfind(". ", 0, 450)
            cut = cut + 1 if cut > 120 else 450
            parts.append(buf[:cut])
            buf = buf[cut:].lstrip()
        if buf:
            parts.append(buf)
        got = []
        for piece in parts:
            url = TRANS_MEMORY_URL + "?" + urllib.parse.urlencode({"q": piece, "langpair": "ko|en"})
            data = _http_get_json(url, timeout)
            val = ((data or {}).get("responseData") or {}).get("translatedText") or ""
            got.append(val.strip() or piece)
        out.append(" ".join(got))
    return "\n".join(out)


def translate_many(texts, timeout=7.0, budget=12.0):
    """한국어 글 목록 → [(영어 글, 성공 여부)].

    한 요청이 오래 붙잡히지 않도록 전체에 시간 한도(budget)를 둡니다.
    clients5(여러 글 한 번에) → translate.googleapis.com(글 하나씩) → MyMemory 순서로 시도하고,
    다 막히면 잠시(TRANS_COOLDOWN_SEC) 번역을 쉬어 화면이 늦어지지 않게 합니다.
    """
    texts = [(t or "") for t in texts]
    out = [(t, True) if not has_korean(t) else (t, False) for t in texts]
    todo = [i for i, t in enumerate(texts) if has_korean(t)]
    if not todo:
        return out
    with _TRANS_LOCK:
        if time.time() < _TRANS_STATE["until"]:
            return out
    deadline = time.time() + budget

    def left():
        return max(0.5, min(timeout, deadline - time.time()))

    groups, cur, size = [], [], 0
    for i in todo:
        t = texts[i]
        if cur and (len(cur) >= TRANS_CHUNK_ITEMS or size + len(t) > TRANS_CHUNK_CHARS):
            groups.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += len(t) + 8
    if cur:
        groups.append(cur)

    ok_any = False
    pending = []
    for group in groups:
        if time.time() > deadline:
            break
        try:
            got = _gt_batch([texts[i] for i in group], left())
            for i, en in zip(group, got):
                if en.strip():
                    out[i] = (en, True)
                    ok_any = True
            continue
        except Exception:
            pass
        # 두 번째 경로 — 글 하나씩
        for i in group:
            if time.time() > deadline:
                pending.append(i)
                continue
            try:
                val = _gapis_one(texts[i], left())
                out[i] = (val, True)
                ok_any = True
            except Exception:
                pending.append(i)

    # 마지막 경로 — MyMemory (짧은 글만)
    still = []
    for i in pending:
        if time.time() > deadline:
            still.append(i)
            continue
        try:
            val = _mymemory(texts[i], left())
            out[i] = (val, True)
            ok_any = True
        except Exception:
            still.append(i)

    with _TRANS_LOCK:
        if ok_any:
            _TRANS_STATE["fails"] = 0
        elif still:
            _TRANS_STATE["fails"] += 1
            wait = 60 if _TRANS_STATE["fails"] == 1 else TRANS_COOLDOWN_SEC
            _TRANS_STATE["until"] = time.time() + wait
    return out


def _src_hash(text):
    return hashlib.sha1(("ko>en|" + text).encode("utf-8")).hexdigest()


def cached_translate(con, texts):
    """번역 캐시(translations 표)를 먼저 보고, 없는 글만 번역해 채웁니다."""
    texts = [(t if isinstance(t, str) else "") for t in texts]
    res = [""] * len(texts)
    hashes = [_src_hash(t) if (t and has_korean(t)) else "" for t in texts]
    known = {}
    want = sorted({h for h in hashes if h})
    for k in range(0, len(want), 300):
        part = want[k:k + 300]
        q = "SELECT src_hash, en_text FROM translations WHERE src_hash IN (%s)" % ",".join("?" * len(part))
        for r in con.execute(q, part).fetchall():
            known[r["src_hash"]] = r["en_text"]
    miss = []
    for i, t in enumerate(texts):
        h = hashes[i]
        if not t:
            res[i] = ""
        elif not h:
            res[i] = t
        elif h in known:
            res[i] = known[h]
        else:
            miss.append(i)
    if miss:
        uniq, order = {}, []
        for i in miss:
            if hashes[i] not in uniq:
                uniq[hashes[i]] = texts[i]
                order.append(hashes[i])
        got = translate_many([uniq[h] for h in order])
        fresh = []
        for h, (en, ok) in zip(order, got):
            en = _post_fix(en)
            for i in miss:
                if hashes[i] == h:
                    res[i] = en
            if ok:
                fresh.append((h, en, iso()))
        if fresh:
            con.executemany(
                "INSERT OR REPLACE INTO translations(src_hash, en_text, created_at) VALUES(?,?,?)", fresh
            )
            con.commit()
    return res


def _post_fix(text):
    """기계 번역에 흔들리는 고유 이름을 교회에서 쓰는 영어 표기로 바로잡습니다."""
    if not text:
        return text
    fixes = [
        (r"(?:Seong\s*Hyeon|Seonghyeon|Sung\s*Hyun|Sunghyun)\s+Bethel\s+Church", "Sung Hyun Bethel Church"),
        (r"(?:Yang\s+Hee[- ]?won|Hee[- ]?won\s+Yang)", "Hee-won Yang"),
    ]
    out = text
    for pat, rep in fixes:
        out = re.sub(pat, rep, out, flags=re.I)
    return out


def hymn_en(translated, source):
    """번역된 찬송 줄의 앞머리를 'Hymn 215' 로 바로잡습니다.
    ('215장 (내 죄 속해 주신 주께)' → 'Hymn 215 (To the Lord who atoned for my sins)')"""
    out = (translated or "").strip()
    m = re.match(r"^(\d{1,3})\s*장", (source or "").strip())
    if not m:
        return out
    num = m.group(1)
    rest = re.sub(r"^(?:Chapter|Hymn|Song|No\.?)\s*#?\s*\d{0,3}\s*", "", out, flags=re.I).strip()
    rest = rest.lstrip("-–—:·").strip()
    return ("%s %s" % (num, rest)).strip()


def passage_en(text):
    """'고린도후서 11장 1~10절' → '2 Corinthians 11:1-10'. 못 알아보면 빈 문자열."""
    m = PASSAGE_RE.search(text or "")
    if not m:
        return ""
    book, chapter, v1, v2 = m.group(1), m.group(2), m.group(3), m.group(4)
    out = "%s %s" % (BIBLE_BOOKS[book], chapter)
    if v1 and v2:
        out += ":%s-%s" % (v1, v2)
    elif v1:
        out += ":%s" % v1
    return out


def split_verse(verse):
    """구절 끝의 (2절) 표기를 떼어 냅니다 → (본문, '2')."""
    v = (verse or "").strip()
    m = VERSE_TAIL_RE.search(v)
    if m:
        return v[:m.start()].strip(), m.group(1).replace(" ", "")
    return v, ""


def bible_verse(passage, ref, timeout=7.0):
    """영어 성경(WEB · 공개역)에서 그 구절을 받아 옵니다."""
    m = PASSAGE_RE.search(passage or "")
    if not m:
        return ""
    book, chapter, v1 = m.group(1), m.group(2), m.group(3)
    target = (ref or v1 or "").strip()
    if not target:
        return ""
    target = target.replace(" ", "")
    ref_en = "%s %s:%s" % (BIBLE_BOOKS[book], chapter, target)
    url = TRANS_BIBLE_URL + urllib.parse.quote(ref_en, safe=":") + "?translation=web"
    data = _http_get_json(url, timeout)
    txt = (data.get("text") or "").strip()
    return re.sub(r"\s+", " ", txt)


def sermon_en(con, row, ko):
    """말씀 한 편의 영어 칸. en_cache 에 있으면 그대로 쓰고, 없으면 번역해 저장합니다."""
    src = hashlib.sha1(json.dumps(ko, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    try:
        cache = json.loads(sermon_field(row, "en_cache") or "{}")
    except Exception:
        cache = {}
    if isinstance(cache, dict) and cache.get("src") == src and isinstance(cache.get("fields"), dict):
        return cache["fields"]

    passage_src = (ko.get("passage") or "").strip()
    verse_ko, verse_ref = split_verse(ko.get("verse"))
    known = VERSE_KNOWN.get(row["date"] or "")
    passage = passage_en(passage_src)
    verse = ""
    if known and (not verse_ref or verse_ref == known["ref"]):
        verse = known["text"]
        verse_ref = known["ref"]
    elif verse_ko:
        try:
            verse = bible_verse(passage_src, verse_ref)
        except Exception:
            verse = ""

    need = [
        passage_src if not passage else "",
        ko.get("hymn") or "",
        verse_ko if not verse else "",
        ko.get("intro_text") or "",
        ko.get("message") or "",
        ko.get("prayer_text") or "",
        ko.get("closing_text") or "",
    ]
    got = cached_translate(con, need)
    if ko.get("hymn"):
        got[1] = hymn_en(got[1], ko.get("hymn"))
    fields = {
        "passage": passage or got[0],
        "hymn": got[1],
        "verse": (verse or got[2]) + ((" (verse %s)" % verse_ref) if (verse or got[2]) and verse_ref else ""),
        "intro_text": got[3],
        "message": got[4],
        "prayer_text": got[5],
        "closing_text": got[6],
    }
    complete = all((not need[i]) or (fields[k] != need[i]) for i, k in enumerate(
        ("passage", "hymn", "verse", "intro_text", "message", "prayer_text", "closing_text")
    ))
    if complete:
        con.execute(
            "UPDATE sermons SET en_cache=? WHERE id=?",
            (json.dumps({"src": src, "fields": fields, "at": iso()}, ensure_ascii=False), row["id"]),
        )
        con.commit()
    return fields


def warm_sermon_en(con, row):
    """말씀을 저장할 때 영어 번역을 미리 만들어 둡니다(첫 EN 화면이 느리지 않게)."""
    try:
        ko = {k: (sermon_field(row, k) or "") for k in SERMON_EN_KEYS}
        if not any(ko.values()):
            return
        sermon_en(con, row, ko)
    except Exception:
        pass


def request_lang():
    """?lang=en 또는 X-Lang: en 이면 영어."""
    lang = (request.args.get("lang") or request.headers.get("X-Lang") or "").strip().lower()
    return "en" if lang.startswith("en") else "ko"


# ---------------------------------------------------------------- time / db


def now():
    return datetime.datetime.now(KST)


def iso(dt=None):
    dt = dt or now()
    return dt.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def today_str():
    return now().strftime("%Y-%m-%d")


def day_str(dt=None):
    return (dt or now()).strftime("%Y-%m-%d")


def now_kst_str():
    return now().strftime("%Y-%m-%dT%H:%M")


def kst_date_of(ts):
    """UTC ISO 시각 문자열(예: 2026-12-12T01:37:42Z)을 한국 날짜로 바꿉니다. 읽지 못하면 None."""
    s = (ts or "").strip()
    if not s:
        return None
    try:
        dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(KST).date()


def sunday_of_date(day=None):
    """그 날이 속한 주일(일요일) — 주일이면 그날, 그 밖의 날이면 다가오는 주일. 토요일이면 내일입니다."""
    day = day or now().date()
    if day.weekday() == 6:
        return day
    return day + datetime.timedelta(days=6 - day.weekday())


def data_dir():
    d = os.environ.get("DATA_DIR") or "."
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def db_path():
    return os.path.join(data_dir(), "church.sqlite3")


def get_db():
    if "db" not in g:
        con = sqlite3.connect(db_path(), timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=10000")
        g.db = con
    return g.db


@app.teardown_appcontext
def close_db(exc):
    con = g.pop("db", None)
    if con is not None:
        try:
            con.close()
        except Exception:
            pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  position TEXT NOT NULL DEFAULT '성도',
  role TEXT NOT NULL DEFAULT 'member',
  phone TEXT,
  pw_hash TEXT NOT NULL,
  pw_salt TEXT NOT NULL,
  anon_no INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sermons(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date TEXT UNIQUE NOT NULL,
  reference TEXT DEFAULT '',
  passage TEXT DEFAULT '',
  hymn TEXT DEFAULT '',
  hymn_url TEXT DEFAULT '',
  verse TEXT DEFAULT '',
  intro_text TEXT DEFAULT '',
  message TEXT DEFAULT '',
  prayer_text TEXT DEFAULT '',
  closing_text TEXT DEFAULT '',
  author_id INTEGER,
  created_at TEXT NOT NULL,
  grace_seed INTEGER DEFAULT 0,
  amen_seed INTEGER DEFAULT 0,
  publish_at TEXT DEFAULT '',
  card_image_id TEXT DEFAULT NULL
);
CREATE TABLE IF NOT EXISTS reactions(
  sermon_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(sermon_id, user_id, kind)
);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  board TEXT NOT NULL,
  category TEXT DEFAULT '',
  author_id INTEGER,
  title TEXT DEFAULT '',
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  pray_seed INTEGER DEFAULT 0,
  comment_seed INTEGER DEFAULT 0,
  image_id TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS images(
  id TEXT PRIMARY KEY,
  mime TEXT NOT NULL,
  data BLOB NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS comments(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  target TEXT NOT NULL,
  target_id INTEGER NOT NULL,
  author_id INTEGER,
  body TEXT NOT NULL,
  is_pastor INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS prayers(
  post_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(post_id, user_id)
);
CREATE TABLE IF NOT EXISTS guest_reactions(
  sermon_id INTEGER NOT NULL,
  guest_key TEXT NOT NULL,
  kind TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(sermon_id, guest_key, kind)
);
CREATE TABLE IF NOT EXISTS post_reacts(
  post_id INTEGER NOT NULL,
  actor TEXT NOT NULL,
  kind TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(post_id, actor, kind)
);
CREATE TABLE IF NOT EXISTS talents(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  label TEXT NOT NULL,
  amount INTEGER NOT NULL,
  dedupe TEXT UNIQUE,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS translations(
  src_hash TEXT PRIMARY KEY,
  en_text TEXT NOT NULL,
  created_at TEXT NOT NULL
);
-- 「와닿는 말씀 저장」 — 교인이 저장한 새벽 말씀. 그때의 날짜·본문·핵심 구절을 그대로 담아 둡니다.
CREATE TABLE IF NOT EXISTS sermon_bookmarks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  sermon_id INTEGER NOT NULL,
  sermon_date TEXT NOT NULL,
  title TEXT DEFAULT '',
  passage TEXT DEFAULT '',
  verse TEXT DEFAULT '',
  body TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sermon_bookmarks_user ON sermon_bookmarks(user_id, sermon_id);
CREATE INDEX IF NOT EXISTS idx_sermon_bookmarks_date ON sermon_bookmarks(user_id, sermon_date);
CREATE TABLE IF NOT EXISTS visit_logs(
  date TEXT NOT NULL,
  visitor_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  views INTEGER NOT NULL DEFAULT 1,
  country TEXT DEFAULT '',
  device TEXT DEFAULT '',
  os TEXT DEFAULT '',
  source TEXT DEFAULT '',
  referer TEXT DEFAULT '',
  utm_source TEXT DEFAULT '',
  PRIMARY KEY(date, visitor_id)
);
CREATE INDEX IF NOT EXISTS idx_visit_logs_date ON visit_logs(date);
CREATE INDEX IF NOT EXISTS idx_comments_target ON comments(target, target_id, created_at);
CREATE INDEX IF NOT EXISTS idx_post_reacts_post ON post_reacts(post_id, kind);
CREATE INDEX IF NOT EXISTS idx_posts_board ON posts(board, created_at);
CREATE INDEX IF NOT EXISTS idx_talents_user ON talents(user_id, created_at);
-- 주일을 준비하는 기도문 (토요일 화면) · 서로 "아멘 / 함께 기도해요" 반응
CREATE TABLE IF NOT EXISTS sunday_prayers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  author_id INTEGER,
  guest_name TEXT DEFAULT '',
  guest_key TEXT DEFAULT '',
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  -- 이 기도문이 속한 주일(YYYY-MM-DD). 토요일에 남긴 기도문은 내일 주일, 주일에 남긴 기도문은 그날 주일에 속합니다.
  sunday_date TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sunday_prayer_amens(
  prayer_id INTEGER NOT NULL,
  actor TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(prayer_id, actor)
);
CREATE INDEX IF NOT EXISTS idx_sunday_prayers_time ON sunday_prayers(created_at);
-- 스마트처치 온라인 주보(주일) — 토요일·주일 「주일 예배 준비 화면」
CREATE TABLE IF NOT EXISTS sunday_bulletins(
  sunday_date TEXT PRIMARY KEY,
  title TEXT DEFAULT '',
  passage TEXT DEFAULT '',
  sermon_title TEXT DEFAULT '',
  preacher TEXT DEFAULT '',
  key_message TEXT DEFAULT '',
  news_json TEXT DEFAULT '[]',
  source_url TEXT DEFAULT '',
  updated_at TEXT NOT NULL,
  worship_time TEXT DEFAULT '',
  worship_place TEXT DEFAULT '',
  -- 주보 1면·2면 사진의 스마트처치 S3 주소만 (JSON 목록). 사진 파일 자체는 저장하지 않습니다.
  image_urls_json TEXT NOT NULL DEFAULT '[]'
);
"""


# ---------------------------------------------------------------- passwords


def hash_pw(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000)
    return digest.hex(), salt


def check_pw(password, pw_hash, salt):
    digest, _ = hash_pw(password, salt)
    return secrets.compare_digest(digest, pw_hash)


# ---------------------------------------------------------------- seeding


def d(day_offset, hh, mm):
    """KST 시각 문자열 (오늘 기준 day_offset 일 전)."""
    base = now().replace(hour=hh, minute=mm, second=0, microsecond=0)
    return iso(base - datetime.timedelta(days=day_offset))


def demo_seed_enabled():
    """SEED_DEMO=0 으로 두면 빈 DB로 시작합니다 (실제 교회 운영용)."""
    return (os.environ.get("SEED_DEMO", "1") or "1").strip().lower() not in ("0", "false", "no", "off")


def ensure_pastor(con):
    """PASTOR_INIT_PASSWORD 가 있을 때만 담임목사 계정을 만들거나 빈 비밀번호 자리를 채웁니다.

    - 저장소에는 어떤 비밀번호도 두지 않습니다. 환경변수가 없으면 계정을 새로 만들지 않습니다.
    - 예시 데이터가 만든 담임목사 계정은 비밀번호가 비어 있어(로그인 불가) 로그인 기록이 없고,
      환경변수를 설정한 뒤 처음 요청이 들어올 때 그 값으로 한 번 채워집니다.
    - 이미 비밀번호가 있는 계정은 건드리지 않습니다 (앱에서 바꾼 비밀번호를 배포가 덮어쓰지 않도록).
    """
    if not PASTOR_INIT_PASSWORD:
        return
    if len(PASTOR_INIT_PASSWORD) < 8:
        app.logger.warning("PASTOR_INIT_PASSWORD 가 8자보다 짧아 담임목사 계정 설정을 건너뜁니다.")
        return

    row = con.execute("SELECT id, pw_hash FROM users WHERE username=?", (PASTOR_USERNAME,)).fetchone()
    if row is not None and (row["pw_hash"] or ""):
        return

    pw_hash, salt = hash_pw(PASTOR_INIT_PASSWORD)
    if row is not None:
        con.execute(
            "UPDATE users SET pw_hash=?, pw_salt=?, role='pastor', position='담임목사' WHERE id=?",
            (pw_hash, salt, row["id"]),
        )
    else:
        con.execute(
            "INSERT INTO users(username,name,position,role,phone,pw_hash,pw_salt,anon_no,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (PASTOR_USERNAME, "양희원", "담임목사", "pastor", "07040359158", pw_hash, salt, None, iso()),
        )
    con.commit()


def seed(con):
    """빈 DB면 예시 교회 데이터를 채우고, 담임목사 계정은 환경변수 값으로만 채웁니다.

    순서가 중요합니다. 담임목사 계정을 먼저 만들면(PASTOR_INIT_PASSWORD 가 설정된 경우)
    '교인 계정이 이미 있으니 예시 데이터는 넣지 않는다' 판단에 걸려 예시 데이터가
    통째로 빠지고, 첫 화면에 '오늘의 새벽 말씀이 아직 등록되지 않았습니다' 만 남습니다.
    그래서 예시 데이터 여부를 먼저 판단하고, 담임목사 계정은 마지막에 채웁니다.
    """
    has_users = con.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    if not has_users and demo_seed_enabled():
        seed_demo(con)
    ensure_pastor(con)


def seed_demo(con):
    """빈 교회를 위한 예시 데이터 (교인·오늘의 새벽 말씀·게시판·달란트)."""
    members = [
        (PASTOR_USERNAME, "양희원", "담임목사", "pastor", "07040359158", None),
        ("eunhye", "김은혜", "집사", "member", "01022113344", 1),
        ("junho", "이준호", "성도", "member", "01033128890", 2),
        ("soonja", "박순자", "권사", "member", "01044201177", 3),
        ("miran", "정미란", "집사", "member", "01055332210", 4),
        ("youngsook", "한영숙", "권사", "member", "01066774412", 5),
        ("dongjin", "최동진", "성도", "member", "01077889901", 6),
    ]
    created = iso()
    for username, name, position, role, phone, anon_no in members:
        # 담임목사 계정은 위 ensure_pastor 가 환경변수로만 만듭니다.
        # 여기서는 비밀번호를 비워 두어, PASTOR_INIT_PASSWORD 가 없으면 로그인할 수 없게 합니다.
        if role == "pastor":
            use_hash, use_salt = "", ""
        else:
            # 예시 교인 계정은 로그인용이 아니므로 추측할 수 없는 비밀번호를 둡니다.
            use_hash, use_salt = hash_pw(secrets.token_hex(16))
        if con.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            continue
        con.execute(
            "INSERT INTO users(username,name,position,role,phone,pw_hash,pw_salt,anon_no,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (username, name, position, role, phone, use_hash, use_salt, anon_no, created),
        )
    uid = {r["username"]: r["id"] for r in con.execute("SELECT id, username FROM users")}

    # 오늘의 새벽 말씀
    con.execute(
        "INSERT INTO sermons(date,reference,verse,message,author_id,created_at,grace_seed,amen_seed)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (
            today_str(),
            "시편 143편 8절",
            "아침에 나로 하여금 주의 인자한 말씀을 듣게 하소서",
            "새벽이 어두울수록 주님의 음성은 더 가까이 있습니다. 오늘도 그 음성에 귀 기울이는 하루 되세요.",
            uid["yanghw"],
            d(0, 5, 10),
            27,
            41,
        ),
    )
    sid = con.execute("SELECT id FROM sermons ORDER BY date DESC LIMIT 1").fetchone()["id"]

    sermon_comments = [
        ("eunhye", "새벽 기도회에서 이 말씀을 붙들고 기도했어요. 아침마다 인자하신 주님을 만나게 하시니 감사합니다.", 0, 6, 12),
        ("junho", "출근길에 이 구절을 소리 내어 읽었습니다. 오늘도 주님이 함께하심을 믿습니다.", 0, 6, 38),
        ("soonja", "어두운 새벽에 이 말씀을 읽으니 마음이 밝아집니다. 감사합니다, 담임목사님.", 0, 7, 5),
        ("miran", "아이들 등교 전에 함께 읽었습니다. 말씀 나눔 감사합니다.", 0, 7, 42),
    ]
    for who, body, pastor, hh, mm in sermon_comments:
        con.execute(
            "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
            ("sermon", sid, uid[who], body, pastor, d(0, hh, mm)),
        )

    # 교인 게시판
    posts = [
        (
            "community", "", "junho", "토요일 교회 대청소 함께 하실 분",
            "이번 주 토요일 오전 9시에 교회 대청소가 있습니다. 창호지 청소와 마당 정리를 함께 하면 좋겠습니다. 봉사하실 분은 댓글로 알려 주세요.",
            d(1, 19, 20), 0, 0,
        ),
        (
            "community", "", "eunhye", "새벽 기도회 후 나눈 따뜻한 죽, 감사합니다",
            "오늘 새벽 기도회를 마치고 정미란 집사님이 준비하신 호박죽을 함께 나누었습니다. 몸도 마음도 따뜻해지는 아침이었습니다. 수고하신 모든 분께 감사드립니다.",
            d(0, 7, 15), 0, 0,
        ),
        (
            "community", "", "youngsook", "12월 성탄 찬양 연습 안내",
            "성탄절 연합 찬양 연습이 매주 수요일 저녁 7시에 있습니다. 처음 참여하시는 분도 편하게 오세요. 악보는 준비해 두겠습니다.",
            d(2, 11, 40), 0, 0,
        ),
    ]
    for board, category, who, title, body, created, pray_seed, cseed in posts:
        con.execute(
            "INSERT INTO posts(board,category,author_id,title,body,created_at,pray_seed,comment_seed)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (board, category, uid[who], title, body, created, pray_seed, cseed),
        )
    first = con.execute("SELECT MAX(id) m FROM posts").fetchone()["m"] - 2
    con.execute(
        "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
        ("post", first, uid["miran"], "토요일 오전에 참석하겠습니다. 청소 도구는 제가 챙겨 가겠습니다.", 0, d(1, 20, 3)),
    )
    con.execute(
        "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
        ("post", first + 1, uid["soonja"], "정미란 집사님 덕분에 따뜻한 아침이었습니다. 감사합니다.", 0, d(0, 8, 10)),
    )

    # 익명 · 고해성사 게시판
    anon_posts = [
        (
            "confession", "eunhye",
            "믿음이 약해져 새벽 기도를 자주 놓칩니다. 이런 제가 부끄러워 주님 앞에 나아가기가 두렵습니다. 함께 기도해 주세요.",
            d(0, 5, 41), 16, 2,
        ),
        (
            "prayer", "junho",
            "어머니 수술을 앞두고 있습니다. 두려운 마음이 편안해지도록 기도 부탁드립니다.",
            d(0, 6, 22), 24, 3,
        ),
        (
            "prayer", "youngsook",
            "자녀의 진로 문제로 마음이 무겁습니다. 지혜롭게 결정할 수 있도록 기도 부탁드립니다.",
            d(0, 7, 3), 9, 1,
        ),
    ]
    created_ids = []
    for category, who, body, created, pray_seed, cseed in anon_posts:
        cur = con.execute(
            "INSERT INTO posts(board,category,author_id,title,body,created_at,pray_seed,comment_seed)"
            " VALUES(?,?,?,?,?,?,?,?)",
            ("anon", category, uid[who], "", body, created, pray_seed, cseed),
        )
        created_ids.append(cur.lastrowid)

    con.execute(
        "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
        (
            "post", created_ids[0], uid["yanghw"],
            "부끄러운 마음을 들고 나아오는 것이 바로 믿음입니다. 내일 새벽, 제가 자리를 하나 남겨두고 기다리겠습니다. 함께 기도 하겠습니다.",
            1, d(0, 6, 5),
        ),
    )
    con.execute(
        "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
        ("post", created_ids[0], uid["soonja"], "저도 새벽 기도 자리를 함께 지키겠습니다. 힘내세요.", 0, d(0, 6, 30)),
    )
    con.execute(
        "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
        ("post", created_ids[1], uid["soonja"], "저도 함께 기도합니다. 주님의 평안이 어머님께 있기를.", 0, d(0, 6, 40)),
    )
    con.execute(
        "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
        ("post", created_ids[1], uid["yanghw"], "수술 시간을 함께 기도하겠습니다. 주님께서 어머님과 가정을 감싸 주시기를 빕니다.", 1, d(0, 7, 12)),
    )

    # 달란트 내역 (데모 교인 김은혜 · 합계 120)
    talent_rows = [
        ("visit", "매일 방문", 10, d(0, 5, 32)),
        ("medit", "말씀 묵상", 10, d(0, 5, 40)),
        ("comment", "의견·댓글", 10, d(1, 9, 12)),
        ("comment", "의견·댓글", 10, d(1, 9, 30)),
        ("comment", "의견·댓글", 10, d(1, 21, 5)),
        ("share", "말씀 공유", 5, d(1, 6, 20)),
        ("post", "게시판 글쓰기", 20, d(1, 19, 20)),
        ("invite", "앱 초대", 5, d(1, 22, 2)),
        ("visit", "매일 방문", 10, d(2, 5, 28)),
        ("medit", "말씀 묵상", 10, d(2, 5, 35)),
        ("comment", "의견·댓글", 10, d(2, 18, 44)),
        ("medit", "말씀 묵상", 10, d(3, 5, 50)),
    ]
    for kind, label, amount, created in talent_rows:
        con.execute(
            "INSERT INTO talents(user_id,kind,label,amount,dedupe,created_at) VALUES(?,?,?,?,?,?)",
            (uid["eunhye"], kind, label, amount, None, created),
        )
    con.commit()


def ensure_db():
    con = get_db()
    con.executescript(SCHEMA)
    cols = {r["name"] for r in con.execute("PRAGMA table_info(sermons)").fetchall()}
    # 예전 DB에는 없던 칸을 채웁니다. passage 는 기존 reference 와 같은 뜻으로 함께 씁니다.
    for col in ("publish_at", "passage", "hymn", "hymn_url", "intro_text", "prayer_text", "closing_text"):
        if col not in cols:
            con.execute("ALTER TABLE sermons ADD COLUMN %s TEXT DEFAULT ''" % col)
    # 말씀 묵상 카드 이미지(images 테이블의 id). 기존 말씀 데이터는 그대로 두고 칸만 더합니다.
    if "card_image_id" not in cols:
        con.execute("ALTER TABLE sermons ADD COLUMN card_image_id TEXT DEFAULT NULL")
    # 영어 번역 캐시(JSON). 기존 말씀 데이터는 그대로 두고 칸만 더합니다.
    if "en_cache" not in cols:
        con.execute("ALTER TABLE sermons ADD COLUMN en_cache TEXT DEFAULT ''")
    pcols = {r["name"] for r in con.execute("PRAGMA table_info(posts)").fetchall()}
    if "image_id" not in pcols:
        con.execute("ALTER TABLE posts ADD COLUMN image_id TEXT DEFAULT ''")
    # 비로그인 방문자가 남긴 글·댓글: 적은 이름(없으면 익명)과 중복 방지용 guest 키
    if "guest_name" not in pcols:
        con.execute("ALTER TABLE posts ADD COLUMN guest_name TEXT DEFAULT ''")
    if "guest_key" not in pcols:
        con.execute("ALTER TABLE posts ADD COLUMN guest_key TEXT DEFAULT ''")
    # 기도요청 공개/비공개(잠금) — 1이면 작성자와 담임목사만 봅니다. 기존 글은 모두 공개(0)입니다.
    if "is_private" not in pcols:
        con.execute("ALTER TABLE posts ADD COLUMN is_private INTEGER DEFAULT 0")
    ccols = {r["name"] for r in con.execute("PRAGMA table_info(comments)").fetchall()}
    if "guest_name" not in ccols:
        con.execute("ALTER TABLE comments ADD COLUMN guest_name TEXT DEFAULT ''")
    if "guest_key" not in ccols:
        con.execute("ALTER TABLE comments ADD COLUMN guest_key TEXT DEFAULT ''")
    # 주보 웹진(/jubo) — 주보 사진 주소만 담는 칸. 사진 파일은 서버 디스크에 두지 않습니다.
    bcols = {r["name"] for r in con.execute("PRAGMA table_info(sunday_bulletins)").fetchall()}
    if "image_urls_json" not in bcols:
        con.execute("ALTER TABLE sunday_bulletins ADD COLUMN image_urls_json TEXT NOT NULL DEFAULT '[]'")
    # 주일을 준비하는 기도문 — 이제 해당 주일(sunday_date) 것만 보여 줍니다.
    # 기존 기도문은 지우지 않고, 적은 때(한국 날짜)를 기준으로 그 주일을 빈칸에만 채워 넣습니다(한 번만, 멱등).
    # 예: 2026-12-12(토) 10:37 에 적은 기도문 → 2026-12-13 주일 소속.
    spcols = {r["name"] for r in con.execute("PRAGMA table_info(sunday_prayers)").fetchall()}
    if "sunday_date" not in spcols:
        con.execute("ALTER TABLE sunday_prayers ADD COLUMN sunday_date TEXT NOT NULL DEFAULT ''")
    con.execute("CREATE INDEX IF NOT EXISTS idx_sunday_prayers_sunday ON sunday_prayers(sunday_date, created_at)")
    for r in con.execute(
        "SELECT id, created_at FROM sunday_prayers WHERE COALESCE(sunday_date,'')=''"
    ).fetchall():
        d_ = kst_date_of(r["created_at"]) or now().date()
        con.execute(
            "UPDATE sunday_prayers SET sunday_date=? WHERE id=? AND COALESCE(sunday_date,'')=''",
            (sunday_of_date(d_).strftime("%Y-%m-%d"), r["id"]),
        )
    con.commit()
    seed(con)


@app.before_request
def _prepare():
    ensure_db()


# ---------------------------------------------------------------- auth helpers


def client_token():
    return (request.headers.get("X-Token") or "").strip()


def current_user(con):
    token = client_token()
    if not token:
        return None
    row = con.execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?", (token,)
    ).fetchone()
    return row


def is_pastor(u):
    """담임목사 계정인지 — role='pastor' 이거나 아이디가 담임목사 아이디(yanghw)."""
    if not u:
        return False
    return (u["role"] or "") == "pastor" or (u["username"] or "") == PASTOR_USERNAME


def can_see_post(u, r):
    """이 글을 지금 보는 사람이 읽을 수 있는지 — 비공개 기도요청은 작성자와 담임목사만."""
    if not r:
        return False
    keys = r.keys()
    if not (r["is_private"] if "is_private" in keys else 0):
        return True
    if not u:
        return False
    if is_pastor(u):
        return True
    return r["author_id"] == u["id"]


def private_filter_sql(u, alias="p"):
    """목록에서 비공개 기도요청을 빼는 WHERE 조각과 값. 볼 수 있는 사람에게는 그대로 다 보입니다."""
    if is_pastor(u):
        return "1=1", ()
    if u:
        return ("(COALESCE(%s.is_private,0)=0 OR %s.author_id=?)" % (alias, alias)), (u["id"],)
    return ("COALESCE(%s.is_private,0)=0" % alias), ()


def user_public(row):
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "name": row["name"],
        "position": row["position"],
        "role": row["role"],
        "phone": row["phone"] or "",
        "is_pastor": is_pastor(row),
    }


def require_user(con):
    u = current_user(con)
    if not u:
        return None, (jsonify(ok=False, code="unauthorized", message="로그인이 필요합니다."), 401)
    return u, None


# ---------------------------------------------------------------- guest helpers
#
# 로그인하지 않은 방문자도 말씀 읽기·반응·묵상 댓글·기도요청 글쓰기를 할 수 있습니다.
# 같은 사람이 두 번 누르지 않도록 브라우저마다 익명 키를 하나 두고, 그 키로 반응을 기억합니다.
# 키는 페이지가 만든 X-Guest 헤더를 먼저 쓰고, 없으면 서버가 쿠키(shbtc_guest)로 하나 발급합니다.

GUEST_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
GUEST_COOKIE = "shbtc_guest"


def guest_key(create=False):
    for raw in (request.headers.get("X-Guest"), request.cookies.get(GUEST_COOKIE)):
        k = (raw or "").strip()
        if GUEST_KEY_RE.match(k):
            return k
    if not create:
        return ""
    k = secrets.token_urlsafe(18)
    g.new_guest = k
    return k


# ---------------------------------------------------------------- visits (순 방문자 · 방문 통계)
#
# 같은 사람이 하루에 여러 번 접속·새로고침해도 1명으로 세는 순 방문자(unique visitor) 기록입니다.
#  · 하루에 한 줄(date + visitor_id 가 UNIQUE)만 두고, 다시 오면 last_seen_at·views 만 더합니다.
#  · 방문자 구분은 브라우저마다 하나인 익명 키(X-Guest 헤더 · shbtc_guest 쿠키), 로그인한 교인은 계정입니다.
#    둘 다 없으면 접속 IP + 브라우저(User-Agent) 해시로 대신합니다.
#  · 나라·기기·운영체제·유입 경로는 그 방문자가 그날 처음 들어온 순간의 값을 남깁니다.
#  · 기존 데이터는 건드리지 않습니다. 표는 CREATE TABLE IF NOT EXISTS 로만 더해집니다.

VISIT_SESSION_GAP = 120      # 같은 방문자가 2분 안에 다시 열면 조회수(views)는 한 번만 셉니다.
VISIT_SOURCE_DAYS = 30       # 접속 나라·기기·유입 경로는 최근 30일 기준으로 묶습니다.

# 점검 도구 · 봇 · 모니터가 연 요청은 순 방문자(Today N명)·조회수에 세지 않습니다.
# 교인들이 쓰는 실제 휴대폰 브라우저와 인앱 브라우저(KAKAOTALK · NAVER · FBAN/FBAV · Instagram · Threads ·
# iPhone · Android · 일반 브라우저)는 그대로 셉니다 — 아래 목록에 그런 이름은 넣지 않습니다.
NO_VISIT_UA_RE = re.compile(
    r"curl|python-requests|python-urllib|python-httpx|httpx|urllib|wget|libwww|"
    r"go-http-client|node-fetch|axios|okhttp/|java/|apache-httpclient|guzzle|werkzeug|"
    r"bot|crawler|spider|scrapy|headless|playwright|puppeteer|selenium|phantomjs|"
    r"uptime|health|monitor|pingdom|kube-probe|render|"
    r"kakaotalk-scrap|facebookexternalhit|slackbot|telegrambot|discordbot|whatsapp|"
    # 네이버 검색 로봇(Yeti) · 다음 검색 로봇(Daumoa) … "bot" 에 걸리지 않는 이름을 따로 적어 둡니다.
    r"yeti|daumoa|"
    r"lighthouse|gtmetrix|pagespeed|ahrefs|semrush|screaming",
    re.I,
)
NO_VISIT_TRUE = ("1", "true", "yes", "on", "y")


def no_visit_request():
    """점검용 요청인지 — True 면 방문자·조회수에 남기지 않습니다.

    · X-No-Visit: 1 헤더  · ?nolog=1 주소  · User-Agent 가 봇/점검 도구/빈 값
    """
    if (request.headers.get("X-No-Visit") or "").strip().lower() in NO_VISIT_TRUE:
        return True
    if (request.args.get("nolog") or "").strip().lower() in NO_VISIT_TRUE:
        return True
    ua = (request.headers.get("User-Agent") or "").strip()
    if not ua:
        return True
    return bool(NO_VISIT_UA_RE.search(ua))

# 나라 코드 → (한글명, 영문명). 없으면 "기타 / 미확인".
COUNTRY_OTHER = ("기타 / 미확인", "Other / Unknown")
COUNTRY_NAMES = {
    "KR": ("대한민국", "South Korea"),
    "KP": ("북한", "North Korea"),
    "JP": ("일본", "Japan"),
    "CN": ("중국", "China"),
    "TW": ("대만", "Taiwan"),
    "HK": ("홍콩", "Hong Kong"),
    "MO": ("마카오", "Macao"),
    "MN": ("몽골", "Mongolia"),
    "US": ("미국", "United States"),
    "CA": ("캐나다", "Canada"),
    "MX": ("멕시코", "Mexico"),
    "BR": ("브라질", "Brazil"),
    "AR": ("아르헨티나", "Argentina"),
    "CL": ("칠레", "Chile"),
    "CO": ("콜롬비아", "Colombia"),
    "PE": ("페루", "Peru"),
    "GB": ("영국", "United Kingdom"),
    "IE": ("아일랜드", "Ireland"),
    "FR": ("프랑스", "France"),
    "DE": ("독일", "Germany"),
    "AT": ("오스트리아", "Austria"),
    "CH": ("스위스", "Switzerland"),
    "NL": ("네덜란드", "Netherlands"),
    "BE": ("벨기에", "Belgium"),
    "ES": ("스페인", "Spain"),
    "PT": ("포르투갈", "Portugal"),
    "IT": ("이탈리아", "Italy"),
    "GR": ("그리스", "Greece"),
    "SE": ("스웨덴", "Sweden"),
    "NO": ("노르웨이", "Norway"),
    "DK": ("덴마크", "Denmark"),
    "FI": ("핀란드", "Finland"),
    "PL": ("폴란드", "Poland"),
    "CZ": ("체코", "Czechia"),
    "HU": ("헝가리", "Hungary"),
    "RO": ("루마니아", "Romania"),
    "RU": ("러시아", "Russia"),
    "UA": ("우크라이나", "Ukraine"),
    "TR": ("튀르키예", "Türkiye"),
    "IL": ("이스라엘", "Israel"),
    "AE": ("아랍에미리트", "United Arab Emirates"),
    "SA": ("사우디아라비아", "Saudi Arabia"),
    "QA": ("카타르", "Qatar"),
    "KW": ("쿠웨이트", "Kuwait"),
    "EG": ("이집트", "Egypt"),
    "ZA": ("남아프리카공화국", "South Africa"),
    "NG": ("나이지리아", "Nigeria"),
    "KE": ("케냐", "Kenya"),
    "IN": ("인도", "India"),
    "PK": ("파키스탄", "Pakistan"),
    "BD": ("방글라데시", "Bangladesh"),
    "LK": ("스리랑카", "Sri Lanka"),
    "NP": ("네팔", "Nepal"),
    "TH": ("태국", "Thailand"),
    "VN": ("베트남", "Vietnam"),
    "PH": ("필리핀", "Philippines"),
    "ID": ("인도네시아", "Indonesia"),
    "MY": ("말레이시아", "Malaysia"),
    "SG": ("싱가포르", "Singapore"),
    "KH": ("캄보디아", "Cambodia"),
    "LA": ("라오스", "Laos"),
    "MM": ("미얀마", "Myanmar"),
    "UZ": ("우즈베키스탄", "Uzbekistan"),
    "KZ": ("카자흐스탄", "Kazakhstan"),
    "NZ": ("뉴질랜드", "New Zealand"),
    "AU": ("호주", "Australia"),
}


def _visit_country():
    """요청 헤더에 붙은 국가 코드(Cloudflare·Render·Vercel 등). 없으면 빈 값."""
    for name in (
        "CF-IPCountry",
        "X-Country-Code",
        "X-Vercel-IP-Country",
        "CloudFront-Viewer-Country",
        "X-AppEngine-Country",
    ):
        code = (request.headers.get(name) or "").strip().upper()
        if re.fullmatch(r"[A-Z]{2}", code) and code not in ("XX", "T1"):
            return code
    return ""


def _visit_device(ua):
    """User-Agent 로 나눈 기기: iphone · android · tablet · windows · mac · other."""
    s = (ua or "").lower()
    if "ipad" in s or "tablet" in s or ("android" in s and "mobile" not in s):
        return "tablet"
    if "iphone" in s or "ipod" in s:
        return "iphone"
    if "android" in s:
        return "android"
    if "windows" in s:
        return "windows"
    if "macintosh" in s or "mac os x" in s:
        return "mac"
    return "other"


def _visit_os(ua):
    s = (ua or "").lower()
    if "iphone" in s or "ipad" in s or "ipod" in s:
        return "ios"
    if "android" in s:
        return "android"
    if "windows" in s:
        return "windows"
    if "mac os x" in s or "macintosh" in s:
        return "macos"
    if "linux" in s:
        return "linux"
    return "other"


def _visit_source(ua, from_param, referer):
    """유입 경로: kakao · naver · facebook · instagram(스레드 포함) · direct · other.

    주소에 붙인 표시(?from=kakao, ?utm_source=naver)를 가장 믿고, 그다음 인앱 브라우저
    (카카오톡·인스타그램 등은 주소에 표시가 없어도 User-Agent 로 알 수 있음), 마지막으로 Referer 도메인을 봅니다.
    """
    raw = (from_param or "").strip().lower()
    if raw:
        if raw in ("kakao", "kakaotalk", "kakao-talk", "katalk", "카카오", "카카오톡"):
            return "kakao"
        if raw in ("naver", "네이버"):
            return "naver"
        if raw in ("facebook", "fb", "meta", "페이스북"):
            return "facebook"
        if raw in ("instagram", "insta", "ig", "threads", "인스타", "인스타그램", "스레드"):
            return "instagram"
        if raw in ("direct", "home", "직접", "직접접속"):
            return "direct"
        return "other"
    s = (ua or "").lower()
    if "kakaotalk" in s:
        return "kakao"
    if "fbav" in s or "fban" in s or "fb_iab" in s:
        return "facebook"
    if "instagram" in s or "threads" in s:
        return "instagram"
    if "naver" in s:
        return "naver"
    try:
        host = (urllib.parse.urlparse(referer or "").hostname or "").lower()
    except Exception:
        host = ""
    if host:
        if "naver" in host:
            return "naver"
        if "kakao" in host:
            return "kakao"
        if "facebook" in host:
            return "facebook"
        if "instagram" in host or "threads" in host:
            return "instagram"
        if host in ("localhost", "127.0.0.1") or host.endswith("shbtc-app.onrender.com"):
            return "direct"
        return "other"
    return "direct"


def _visit_visitor_id(con, u=None):
    # 브라우저마다 하나인 익명 키를 먼저 씁니다 — 로그인 전후로 같은 사람이 두 번 세지지 않도록.
    k = guest_key(create=True)
    if k:
        return "g:" + k
    if u:
        return "u:%d" % u["id"]
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    ua = request.headers.get("User-Agent") or ""
    return "h:" + hashlib.sha256(("shbtc-visit|" + ip + "|" + ua).encode("utf-8")).hexdigest()[:20]


def _seconds_since(stamp):
    try:
        t = datetime.datetime.fromisoformat((stamp or "").replace("Z", "+00:00"))
        return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds()
    except Exception:
        return 10 ** 6


def record_visit(con, u=None):
    """지금 들어온 방문을 순 방문자 표에 남깁니다. 실패해도 화면에는 영향이 없습니다."""
    try:
        # 점검 스크립트·봇·모니터는 사람 방문이 아니므로 세지 않습니다.
        if no_visit_request():
            return
        vid = _visit_visitor_id(con, u)
        day = today_str()
        stamp = iso()
        ua = request.headers.get("User-Agent") or ""
        from_param = (request.args.get("from") or request.args.get("utm_source") or "").strip()[:60]
        referer = (request.args.get("ref") or request.referrer or "").strip()[:400]
        row = con.execute(
            "SELECT last_seen_at FROM visit_logs WHERE date=? AND visitor_id=?", (day, vid)
        ).fetchone()
        if row is None:
            con.execute(
                "INSERT INTO visit_logs(date,visitor_id,first_seen_at,last_seen_at,views,country,device,os,source,referer,utm_source)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    day, vid, stamp, stamp, 1,
                    _visit_country(), _visit_device(ua), _visit_os(ua),
                    _visit_source(ua, from_param, referer), referer, from_param,
                ),
            )
        else:
            more = 1 if _seconds_since(row["last_seen_at"]) >= VISIT_SESSION_GAP else 0
            con.execute(
                "UPDATE visit_logs SET last_seen_at=?, views=views+? WHERE date=? AND visitor_id=?",
                (stamp, more, day, vid),
            )
        con.commit()
    except Exception:
        pass


def today_visitors(con):
    """오늘 순 방문자 수 — 화면 위쪽 'Today N명' 에 보이는 값."""
    try:
        return con.execute(
            "SELECT COUNT(DISTINCT visitor_id) c FROM visit_logs WHERE date=?", (today_str(),)
        ).fetchone()["c"]
    except Exception:
        return 0


def visit_stats(con):
    """담임목사 전용 방문 통계 — 요약 · 일별/주별/월별 · 나라/기기/유입 경로."""
    today = now().date()
    tkey = today.strftime("%Y-%m-%d")
    week_start = today - datetime.timedelta(days=today.weekday())   # 이번 주 월요일
    month_start = today.replace(day=1)

    def uniq(a, b):
        return con.execute(
            "SELECT COUNT(DISTINCT visitor_id) c FROM visit_logs WHERE date BETWEEN ? AND ?", (a, b)
        ).fetchone()["c"]

    def view_sum(a, b):
        return con.execute(
            "SELECT COALESCE(SUM(views),0) c FROM visit_logs WHERE date BETWEEN ? AND ?", (a, b)
        ).fetchone()["c"]

    summary = {
        "today": uniq(tkey, tkey),
        "week": uniq(week_start.isoformat(), tkey),
        "month": uniq(month_start.isoformat(), tkey),
        "total": con.execute("SELECT COUNT(DISTINCT visitor_id) c FROM visit_logs").fetchone()["c"],
        "views_today": view_sum(tkey, tkey),
        "views": con.execute("SELECT COALESCE(SUM(views),0) c FROM visit_logs").fetchone()["c"],
        "week_start": week_start.isoformat(),
        "month_start": month_start.isoformat(),
    }

    # 일별 — 최근 14일 (오늘 포함)
    first_day = today - datetime.timedelta(days=13)
    got = {
        r["date"]: r
        for r in con.execute(
            "SELECT date, COUNT(*) visitors, COALESCE(SUM(views),0) views FROM visit_logs"
            " WHERE date>=? AND date<=? GROUP BY date",
            (first_day.isoformat(), tkey),
        )
    }
    daily = []
    for i in range(14):
        k = (first_day + datetime.timedelta(days=i)).isoformat()
        r = got.get(k)
        daily.append({
            "key": k,
            "visitors": (r["visitors"] if r else 0),
            "views": (r["views"] if r else 0),
            "current": k == tkey,
        })

    # 주별 — 최근 8주 (월요일 시작)
    weekly = []
    for i in range(7, -1, -1):
        ws = week_start - datetime.timedelta(weeks=i)
        we = ws + datetime.timedelta(days=6)
        weekly.append({
            "key": ws.isoformat(),
            "start": ws.isoformat(),
            "end": we.isoformat(),
            "current": i == 0,
            "visitors": uniq(ws.isoformat(), we.isoformat()),
            "views": view_sum(ws.isoformat(), we.isoformat()),
        })

    # 월별 — 최근 6개월
    monthly = []
    for i in range(5, -1, -1):
        y, m = today.year, today.month - i
        while m <= 0:
            y -= 1
            m += 12
        ms = datetime.date(y, m, 1)
        me = (datetime.date(y + 1, 1, 1) if m == 12 else datetime.date(y, m + 1, 1)) - datetime.timedelta(days=1)
        monthly.append({
            "key": "%04d-%02d" % (y, m),
            "start": ms.isoformat(),
            "end": me.isoformat(),
            "current": i == 0,
            "visitors": uniq(ms.isoformat(), me.isoformat()),
            "views": view_sum(ms.isoformat(), me.isoformat()),
        })

    # 나라 · 기기 · 유입 경로 — 최근 30일 (사람 수 기준)
    since = (today - datetime.timedelta(days=VISIT_SOURCE_DAYS - 1)).isoformat()

    def grouped(col):
        return con.execute(
            "SELECT %s k, COUNT(DISTINCT visitor_id) c FROM visit_logs WHERE date>=?"
            " GROUP BY %s ORDER BY c DESC, k ASC" % (col, col),
            (since,),
        ).fetchall()

    countries = []
    for r in grouped("country"):
        code = (r["k"] or "").upper()
        ko, en = COUNTRY_NAMES.get(code, COUNTRY_OTHER)
        countries.append({"code": code, "ko": ko, "en": en, "visitors": r["c"]})
    devices = [{"key": (r["k"] or "other"), "visitors": r["c"]} for r in grouped("device")]
    sources = [{"key": (r["k"] or "other"), "visitors": r["c"]} for r in grouped("source")]

    return {
        "today": tkey,
        "summary": summary,
        "daily": daily,
        "weekly": weekly,
        "monthly": monthly,
        "countries": countries,
        "devices": devices,
        "sources": sources,
        "breakdown_days": VISIT_SOURCE_DAYS,
        "breakdown_since": since,
    }


def actor_ref(u):
    """post_reacts 에 쓰는 사람 구분값: 회원은 u:12, 비로그인은 g:키."""
    if u:
        return "u:%d" % u["id"]
    k = guest_key(create=True)
    return ("g:" + k) if k else ""


def viewer_state(con, u, gk, sermon=None):
    """지금 보고 있는 사람이 이미 누른 반응 (은혜·아멘·기도할게요·공감이 돼요) 과 저장한 말씀.

    sermon 을 넘기면 그 말씀 기준으로 은혜·아멘을 봅니다 — 날짜별로 지난 말씀을 볼 때도
    누른 표시가 그 말씀에 맞게 보입니다.
    """
    my = {"grace": [], "amen": [], "prayed": [], "sympathy": [], "saved": []}
    s = sermon if sermon is not None else published_sermon_row(con)
    if s:
        if u:
            rows = con.execute(
                "SELECT kind FROM reactions WHERE sermon_id=? AND user_id=?", (s["id"], u["id"])
            ).fetchall()
        elif gk:
            rows = con.execute(
                "SELECT kind FROM guest_reactions WHERE sermon_id=? AND guest_key=?", (s["id"], gk)
            ).fetchall()
        else:
            rows = []
        for r in rows:
            if r["kind"] in ("grace", "amen"):
                my[r["kind"]].append(s["id"])
    if u:
        # 회원의 '기도할게요'는 기존 prayers 표에, '공감이 돼요'는 post_reacts 에 있습니다.
        for r in con.execute("SELECT post_id FROM prayers WHERE user_id=?", (u["id"],)):
            my["prayed"].append(r["post_id"])
        # 「와닿는 말씀 저장」 — 저장해 둔 말씀 번호(화면의 저장 버튼 상태)
        for r in con.execute("SELECT sermon_id FROM sermon_bookmarks WHERE user_id=?", (u["id"],)):
            my["saved"].append(r["sermon_id"])
        actor = "u:%d" % u["id"]
    else:
        actor = ("g:" + gk) if gk else ""
    if actor:
        for r in con.execute("SELECT post_id, kind FROM post_reacts WHERE actor=?", (actor,)):
            if r["kind"] == "pray":
                if r["post_id"] not in my["prayed"]:
                    my["prayed"].append(r["post_id"])
            elif r["kind"] == "sympathy":
                my["sympathy"].append(r["post_id"])
    return my


def pray_count(con, post_id, seed=0):
    n = con.execute("SELECT COUNT(*) c FROM prayers WHERE post_id=?", (post_id,)).fetchone()["c"]
    n += con.execute(
        "SELECT COUNT(*) c FROM post_reacts WHERE post_id=? AND kind='pray'", (post_id,)
    ).fetchone()["c"]
    return n + (seed or 0)


def sympathy_count(con, post_id):
    return con.execute(
        "SELECT COUNT(*) c FROM post_reacts WHERE post_id=? AND kind='sympathy'", (post_id,)
    ).fetchone()["c"]


def guest_recent(con, table, gk, minutes=60):
    since = iso(now() - datetime.timedelta(minutes=minutes))
    return con.execute(
        "SELECT COUNT(*) c FROM %s WHERE guest_key=? AND created_at>=?" % table, (gk, since)
    ).fetchone()["c"]


@app.after_request
def _keep_guest_cookie(resp):
    k = g.pop("new_guest", None)
    if k:
        resp.set_cookie(GUEST_COOKIE, k, max_age=400 * 24 * 3600, samesite="Lax", httponly=True)
    return resp


# ---------------------------------------------------------------- talents


def award(con, user_id, kind, dedupe=None, cap_per_day=None):
    """달란트 적립. cap_per_day 를 넘으면 적립하지 않습니다."""
    if dedupe:
        exists = con.execute("SELECT 1 FROM talents WHERE dedupe = ?", (dedupe,)).fetchone()
        if exists:
            return 0
    if cap_per_day:
        n = con.execute(
            "SELECT COUNT(*) c FROM talents WHERE user_id=? AND kind=? AND created_at >= ?",
            (user_id, kind, quote_day_start_utc()),
        ).fetchone()["c"]
        if n >= cap_per_day:
            return 0
    amount = RULE_AMOUNT.get(kind, 0)
    label = RULE_LABEL.get(kind, kind)
    con.execute(
        "INSERT INTO talents(user_id,kind,label,amount,dedupe,created_at) VALUES(?,?,?,?,?,?)",
        (user_id, kind, label, amount, dedupe, iso()),
    )
    return amount


def quote_day_start_utc():
    start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    return iso(start)


def talent_summary(con, user_id):
    rows = con.execute(
        "SELECT kind,label,amount,created_at FROM talents WHERE user_id=? ORDER BY created_at DESC, id DESC",
        (user_id,),
    ).fetchall()
    total = sum(r["amount"] for r in rows)
    start = quote_day_start_utc()
    week_start = iso(now().replace(hour=0, minute=0, second=0, microsecond=0) - datetime.timedelta(days=6))
    week = sum(r["amount"] for r in rows if r["created_at"] >= week_start)
    today = sum(r["amount"] for r in rows if r["created_at"] >= start)
    history = [
        {"kind": r["kind"], "label": r["label"], "amount": r["amount"], "time": r["created_at"]}
        for r in rows[:40]
    ]
    return {"total": total, "week": week, "today": today, "history": history}


# ---------------------------------------------------------------- public data


def comment_payload(con, target, target_id, limit=None, lang="ko"):
    q = (
        "SELECT c.*, u.name AS name, u.position AS position, u.role AS role"
        " FROM comments c LEFT JOIN users u ON u.id = c.author_id"
        " WHERE c.target = ? AND c.target_id = ? ORDER BY c.created_at ASC, c.id ASC"
    )
    rows = con.execute(q, (target, target_id)).fetchall()
    bodies = cached_translate(con, [r["body"] for r in rows]) if (lang == "en" and rows) else None
    out = []
    for idx, r in enumerate(rows):
        keys = r.keys()
        guest_name = (r["guest_name"] or "") if "guest_name" in keys else ""
        cname = r["name"] or guest_name or "익명"
        if lang == "en":
            cname = NAME_EN.get(cname, "Anonymous" if cname == "익명" else cname)
        out.append(
            {
                "id": r["id"],
                "name": cname,
                "position": (POSITION_EN.get(r["position"] or "", r["position"] or "") if lang == "en" else (r["position"] or "")),
                "is_pastor": bool(r["is_pastor"]) or (r["role"] == "pastor"),
                "body": (bodies[idx] if bodies else r["body"]),
                "time": r["created_at"],
                "guest": not bool(r["author_id"]),
            }
        )
    if limit:
        out = out[-limit:]
    return out


def published_sermon_row(con):
    cur_kst = now_kst_str()
    return con.execute(
        "SELECT s.*, u.name AS author_name, u.position AS author_position"
        " FROM sermons s LEFT JOIN users u ON u.id = s.author_id"
        " WHERE (s.publish_at = '' OR s.publish_at IS NULL OR s.publish_at <= ?) AND s.date <= ?"
        " ORDER BY s.date DESC LIMIT 1",
        (cur_kst, today_str()),
    ).fetchone()


def sermon_field(row, key):
    """예전 스키마로 만든 row 에도 안전하게 값를 읽니다."""
    try:
        return row[key] or ""
    except (IndexError, KeyError):
        return ""


def asset_url(path):
    """화면에서 쓰는 파일·이미지 주소. 미니앱은 상대 경로, 웹은 루트 경로."""
    if not path:
        return ""
    return path.lstrip("/") if RELATIVE_ASSET_URLS else "/" + path.lstrip("/")


def sermon_card_url(row):
    """말씀 묵상 카드(3:4) 이미지 주소 — 올린 카드가 있으면 그것, 없으면 준비된 날짜만 기본 그림."""
    card_id = sermon_field(row, "card_image_id")
    if card_id:
        return asset_url("api/image/" + card_id)
    return asset_url(SERMON_CARD_FALLBACK.get(row["date"] or "", ""))


def sermon_payload(con, viewer=None, lang="ko"):
    s = published_sermon_row(con)
    if not s:
        return None
    return sermon_payload_row(con, s, lang=lang)


def sermon_payload_row(con, s, lang="ko"):
    """말씀 한 편(sermons 한 줄)을 화면에 그릴 수 있는 모양으로 바꿉니다."""
    grace = con.execute(
        "SELECT COUNT(*) c FROM reactions WHERE sermon_id=? AND kind='grace'", (s["id"],)
    ).fetchone()["c"]
    grace += con.execute(
        "SELECT COUNT(*) c FROM guest_reactions WHERE sermon_id=? AND kind='grace'", (s["id"],)
    ).fetchone()["c"]
    grace += s["grace_seed"] or 0
    amen = con.execute(
        "SELECT COUNT(*) c FROM reactions WHERE sermon_id=? AND kind='amen'", (s["id"],)
    ).fetchone()["c"]
    amen += con.execute(
        "SELECT COUNT(*) c FROM guest_reactions WHERE sermon_id=? AND kind='amen'", (s["id"],)
    ).fetchone()["c"]
    amen += s["amen_seed"] or 0
    comments = comment_payload(con, "sermon", s["id"], lang=lang)
    day_start = quote_day_start_utc()
    meditating = con.execute(
        "SELECT COUNT(DISTINCT user_id) c FROM reactions WHERE sermon_id=? AND created_at>=?",
        (s["id"], day_start),
    ).fetchone()["c"]
    meditating += con.execute(
        "SELECT COUNT(DISTINCT author_id) c FROM comments WHERE target='sermon' AND target_id=? AND created_at>=?",
        (s["id"], day_start),
    ).fetchone()["c"]
    passage = sermon_field(s, "passage") or (s["reference"] or "")
    out = {
        "id": s["id"],
        "date": s["date"],
        "is_today": s["date"] == today_str(),
        "reference": s["reference"] or passage,
        "passage": passage,
        "hymn": sermon_field(s, "hymn"),
        "hymn_url": sermon_field(s, "hymn_url"),
        "verse": s["verse"] or "",
        "intro_text": sermon_field(s, "intro_text"),
        "message": s["message"] or "",
        "prayer_text": sermon_field(s, "prayer_text"),
        "closing_text": sermon_field(s, "closing_text"),
        "author": s["author_name"] or "담임목사",
        "author_position": s["author_position"] or "담임목사",
        "author_initial": (s["author_name"] or "양")[:1],
        "created_at": s["created_at"],
        "card_image_id": sermon_field(s, "card_image_id"),
        "card_image_url": sermon_card_url(s),
        "grace": grace,
        "amen": amen,
        "comment_count": len(comments),
        "comments": comments,
        "meditating": meditating,
    }
    if lang == "en":
        ko = {k: (out.get(k) or "") for k in SERMON_EN_KEYS}
        en = sermon_en(con, s, ko)
        for k in SERMON_EN_KEYS:
            if en.get(k):
                out[k] = en[k]
        out["reference"] = out["passage"]
        out["hymn_url"] = out["hymn_url"] or ""
        out["author_position"] = POSITION_EN.get(out["author_position"] or "", out["author_position"] or "")
        out["author"] = NAME_EN.get(out["author"] or "", out["author"] or "")
        out["author_initial"] = (out["author"] or "Y")[:1]
        out["lang"] = "en"
    return out


def sermon_archive_payload(con, lang="ko", limit=400):
    """「지난 새벽 말씀 배달 보기」 목록 — 발행된 말씀만 날짜 최신순으로.

    · 이미 발행 시각이 지난 말씀만 넣습니다. 예약해 둔 말씀(앞으로의 날짜, 또는 오늘이지만
      publish_at 이 아직 오지 않은 말씀)은 절대 목록에 들어가지 않습니다.
    · 같은 날짜에 말씀이 여럿이면 그날 화면에 뜨는 것(번호가 가장 큰 것) 하나만 넣습니다.
    """
    rows = con.execute(
        "SELECT id, date, reference, passage, message FROM sermons"
        " WHERE (publish_at = '' OR publish_at IS NULL OR publish_at <= ?) AND date <= ?"
        " ORDER BY date DESC, id DESC",
        (now_kst_str(), today_str()),
    ).fetchall()
    today = today_str()
    out, seen = [], set()
    for r in rows:
        date = r["date"] or ""
        if not date or date in seen:
            continue
        seen.add(date)
        passage = sermon_field(r, "passage") or (r["reference"] or "")
        # 본문도 내용도 없는 빈 말씀은 목록에서 뺍니다 (날짜만 있는 빈 줄이 생기지 않게).
        if not (passage or (r["message"] or "").strip()):
            continue
        out.append(
            {
                "date": date,
                "passage": passage,
                "reference": r["reference"] or passage,
                "reference_en": passage_en(passage) if lang == "en" else "",
                "is_today": date == today,
            }
        )
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- 이번 주 말씀 · 토요일 · 주일 준비
#
# 토요일(Asia/Seoul)에는 첫 화면이 "주일 예배 준비 화면"으로 바뀝니다.
#  · 이번 주 월~금 새벽 말씀을 슬라이드로 넘겨 보며 묵상을 나누고,
#  · 다가오는 주일을 준비하는 기도문을 남깁니다.

WEEKDAY_KO = ("월", "화", "수", "목", "금", "토", "일")
WEEKDAY_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def week_dates(day=None):
    """이번 주 월요일~금요일 (Asia/Seoul 기준)."""
    day = day or now().date()
    monday = day - datetime.timedelta(days=day.weekday())
    return [monday + datetime.timedelta(days=i) for i in range(5)]


def coming_sunday(day=None):
    """가장 가까운 주일(일요일). 토요일이면 내일입니다."""
    day = day or now().date()
    return day + datetime.timedelta(days=(6 - day.weekday()) % 7 or 7)


def saturday_active():
    """토요일이면 True. 화면 확인용으로 ?preview_day=sat · ?preview_day=off 를 받습니다."""
    pv = (request.args.get("preview_day") or "").strip().lower()
    if pv:
        return pv in ("sat", "saturday", "토", "5")
    wd = _preview_weekday()
    if wd is not None:
        return wd == 5
    return now().weekday() == 5


def _preview_weekday():
    """?preview_date=YYYY-MM-DD 로 미리 볼 때, 그 날짜의 요일(월=0). 없으면 None."""
    pv = (request.args.get("preview_date") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", pv):
        return None
    try:
        return datetime.date.fromisoformat(pv).weekday()
    except ValueError:
        return None


def published_sermon_on(con, date_str):
    """그 날짜에 발행된(발행 시각이 지난) 말씀 한 편."""
    return con.execute(
        "SELECT s.*, u.name AS author_name, u.position AS author_position"
        " FROM sermons s LEFT JOIN users u ON u.id = s.author_id"
        " WHERE s.date=? AND (s.publish_at = '' OR s.publish_at IS NULL OR s.publish_at <= ?)"
        " ORDER BY s.id DESC LIMIT 1",
        (date_str, now_kst_str()),
    ).fetchone()


def sermon_for_action(con, sid=None):
    """은혜·아멘·묵상 댓글이 붙을 말씀 — 번호가 있으면 그 말씀, 없으면 오늘의 말씀."""
    if sid in (None, "", 0, "0"):
        return published_sermon_row(con)
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return None
    return con.execute(
        "SELECT s.*, u.name AS author_name, u.position AS author_position"
        " FROM sermons s LEFT JOIN users u ON u.id = s.author_id"
        " WHERE s.id=? AND (s.publish_at = '' OR s.publish_at IS NULL OR s.publish_at <= ?)",
        (sid, now_kst_str()),
    ).fetchone()


# ---------------------------------------------------------------- 와닿는 말씀 저장 (즐겨찾기)
#
# 교인이 말씀 화면에서 「와닿는 말씀 저장」을 누르면 그날 말씀의 날짜·제목·본문·핵심 구절을
# sermon_bookmarks 에 그대로 담아 두고, 「내 달란트」 화면의 「저장한 말씀」에서 날짜순으로 모아 봅니다.
# 표는 CREATE TABLE IF NOT EXISTS 로만 더해지므로 기존 말씀·교인 데이터는 건드리지 않습니다.


def sermon_title_of(row):
    """저장 목록에 쓸 말씀 제목 — 묵상 포인트의 첫 머리글(1. …). 없으면 빈 값."""
    keys = row.keys()
    msg = (row["message"] if "message" in keys else "") or ""
    m = re.search(r"^\s*\d{1,2}\s*[.)]\s*(\S.*)$", msg, re.M)
    return (m.group(1).strip()[:80] if m else "")


def bookmark_payload(r):
    return {
        "id": r["id"],
        "sermon_id": r["sermon_id"],
        "date": r["sermon_date"],
        "title": r["title"] or "",
        "passage": r["passage"] or "",
        "verse": r["verse"] or "",
        "excerpt": (r["body"] or "").strip().replace("\n", " ")[:120],
        "saved_at": r["created_at"],
    }


def bookmarks_payload(con, user_id, limit=100):
    """내가 저장한 말씀 — 날짜 최근 것부터. (전문은 화면에서 그날 말씀을 다시 불러와 보여 줍니다)"""
    rows = con.execute(
        "SELECT * FROM sermon_bookmarks WHERE user_id=? ORDER BY sermon_date DESC, id DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return [bookmark_payload(r) for r in rows]


def bookmark_count(con, user_id):
    return con.execute("SELECT COUNT(*) c FROM sermon_bookmarks WHERE user_id=?", (user_id,)).fetchone()["c"]


def my_sermon_marks(con, u, gk, ids):
    """이번 주 말씀 슬라이드에서 내가 이미 누른 은혜·아멘 {말씀번호: {kind: True}}."""
    marks = {}
    ids = [i for i in (ids or []) if i]
    if not ids:
        return marks
    holder = ",".join("?" * len(ids))
    if u:
        rows = con.execute(
            "SELECT sermon_id, kind FROM reactions WHERE user_id=? AND sermon_id IN (%s)" % holder,
            tuple([u["id"]] + ids),
        ).fetchall()
    elif gk:
        rows = con.execute(
            "SELECT sermon_id, kind FROM guest_reactions WHERE guest_key=? AND sermon_id IN (%s)" % holder,
            tuple([gk] + ids),
        ).fetchall()
    else:
        rows = []
    for r in rows:
        marks.setdefault(r["sermon_id"], {})[r["kind"]] = True
    return marks


def weekly_sermons(con, u=None, gk="", lang="ko", day=None):
    """이번 주 월~금 말씀 (날짜 오름차순). 발행되지 않은 날은 sermon=None.

    day 를 주면 그 날이 속한 주(월~금)를 봅니다 — 주일 주보 화면은 주일이 속한 주를 되돌아봅니다.
    """
    days = week_dates(day)
    rows = [published_sermon_on(con, d_.strftime("%Y-%m-%d")) for d_ in days]
    marks = my_sermon_marks(con, u, gk, [r["id"] for r in rows if r is not None])
    out = []
    for d_, row in zip(days, rows):
        ser = sermon_payload_row(con, row, lang=lang) if row is not None else None
        if ser is not None:
            mk = marks.get(row["id"], {})
            ser["mine"] = {"grace": bool(mk.get("grace")), "amen": bool(mk.get("amen"))}
        out.append(
            {
                "date": d_.strftime("%Y-%m-%d"),
                "weekday": d_.weekday(),
                "weekday_ko": WEEKDAY_KO[d_.weekday()],
                "weekday_en": WEEKDAY_EN[d_.weekday()],
                "sermon": ser,
            }
        )
    return out


def normalize_sunday_date(raw):
    """화면이 보낸 sunday_date(YYYY-MM-DD)가 다가오는 주일 기준 한 주 안의 진짜 주일 날짜일 때만 받습니다.
    아니면 빈 값을 돌려주고, 부르는 쪽에서 this_sunday() 로 정합니다."""
    raw = (raw or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
        return ""
    try:
        d_ = datetime.datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return ""
    if d_.weekday() != 6:
        return ""
    if abs((d_ - this_sunday()).days) > 7:
        return ""
    return raw


def sunday_prep_payload(con, u=None, gk="", lang="ko", limit=60):
    """주일을 준비하는 기도문 목록 — 다가오는 주일(sunday_date)에 속한 기도문만 보여 줍니다.
    지난 주일 기도문은 지워지지 않고 DB에 그 주일 소속으로 남아 있습니다."""
    sunday = this_sunday().strftime("%Y-%m-%d")
    rows = con.execute(
        "SELECT p.*, u.name AS name, u.position AS position, u.role AS role"
        " FROM sunday_prayers p LEFT JOIN users u ON u.id = p.author_id"
        " WHERE p.sunday_date=?"
        " ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
        (sunday, limit),
    ).fetchall()
    ids = [r["id"] for r in rows]
    amens = {}
    mine = set()
    if ids:
        holder = ",".join("?" * len(ids))
        for r in con.execute(
            "SELECT prayer_id, COUNT(*) c FROM sunday_prayer_amens WHERE prayer_id IN (%s) GROUP BY prayer_id" % holder,
            tuple(ids),
        ):
            amens[r["prayer_id"]] = r["c"]
        actor = ("u:%d" % u["id"]) if u else (("g:" + gk) if gk else "")
        if actor:
            for r in con.execute(
                "SELECT prayer_id FROM sunday_prayer_amens WHERE actor=? AND prayer_id IN (%s)" % holder,
                tuple([actor] + ids),
            ):
                mine.add(r["prayer_id"])
    bodies = cached_translate(con, [r["body"] for r in rows]) if (lang == "en" and rows) else None
    out = []
    for idx, r in enumerate(rows):
        name = r["name"] or r["guest_name"] or ""
        is_pastor = bool(r["role"] == "pastor") if r["author_id"] else False
        out.append(
            {
                "id": r["id"],
                "name": name,
                "position": (POSITION_EN.get(r["position"] or "", r["position"] or "") if lang == "en" else (r["position"] or "")),
                "is_pastor": is_pastor,
                "guest": not bool(r["author_id"]),
                "body": (bodies[idx] if bodies else r["body"]),
                "time": r["created_at"],
                "amen": amens.get(r["id"], 0),
                "mine": r["id"] in mine,
            }
        )
    total = con.execute("SELECT COUNT(*) c FROM sunday_prayers WHERE sunday_date=?", (sunday,)).fetchone()["c"]
    amen_total = con.execute(
        "SELECT COUNT(*) c FROM sunday_prayer_amens a JOIN sunday_prayers p ON p.id = a.prayer_id"
        " WHERE p.sunday_date=?",
        (sunday,),
    ).fetchone()["c"]
    return {
        "sunday": sunday,
        "prayers": out,
        "count": total,
        "amen_total": amen_total,
    }


# ---------------------------------------------------------------- 주일 주보 (스마트처치 자동 연동)
#
# 교회 홈페이지 스마트처치(https://shbtc.smartchurch.net/online-weeklies)에 올라오는 주일 주보를
# 표준 라이브러리(urllib · re · html)만으로 읽어 sunday_bulletins 표에 담고, 토요일·주일 첫 화면을
# 「주일 예배 준비 화면」으로 바꿉니다. 담임목사님이 화면에서 [주일 주보 지금 가져오기]를 누르거나
# 토요일 오후 3시 예약 작업이 이 API를 부르면 갱신됩니다.

SMARTCHURCH_BASE = "https://shbtc.smartchurch.net"
SMARTCHURCH_LIST_URL = SMARTCHURCH_BASE + "/online-weeklies"
BULLETIN_UA = TRANS_UA
BULLETIN_DATE_RE = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
BULLETIN_LINK_RE = re.compile(r'href="(/online-weeklies/[0-9a-fA-F-]{8,})"[^>]*>(.*?)</a>', re.S)
BULLETIN_BLOCK_TAG_RE = re.compile(
    r"(?is)<\s*/?\s*(?:p|div|li|ul|ol|tr|td|th|hr|h[1-6]|blockquote|section|article|table|thead|tbody)\b[^>]*>"
)
BULLETIN_NEWS_HEAD_RE = re.compile(r"주요\s*소식")
BULLETIN_NEWS_ITEM_RE = re.compile(r"^(\d{1,2})\.\s*(\S.*)$")
BULLETIN_NEWS_STOP_RE = re.compile(r"^(?:●|🕒|📍|🗺️)|온라인\s*헌금|예배\s*및\s*모임\s*안내|오시는\s*길")
BULLETIN_DEFAULT_TIME = "오전 11:00"
BULLETIN_DEFAULT_PLACE = "3층 벧엘홀"

# 주보 사진 — 상세 페이지 본문(content-html) 안의 <img src="https://…/online_weekly/…"> 만 씁니다.
# 교회 로고·네이버 지도·앱 아이콘 같은 그림은 온라인 주보 폴더에 있지 않아 자연스럽게 빠집니다.
BULLETIN_IMG_TAG_RE = re.compile(r"(?is)<img\b[^>]*>")
BULLETIN_IMG_SRC_RE = re.compile(r"(?is)\bsrc\s*=\s*[\"']([^\"']+)[\"']")
BULLETIN_IMG_SKIP = ("smartchurch-en", "/church/logo/", "logo", "simg.pstatic.net", "staticmap", "favicon", "icon")
BULLETIN_IMAGES_PER_ISSUE = 2


def _bulletin_get(url, timeout=12.0):
    """스마트처치 주보 페이지 한 장을 읽어 옵니다."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": BULLETIN_UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, "replace")


def _bulletin_lines(page):
    """주보 HTML 을 줄 목록으로 — p · li · tr · br 마다 한 줄."""
    t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", page or "")
    t = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", t)
    t = BULLETIN_BLOCK_TAG_RE.sub("\n", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = html_unescape(t)
    t = t.replace("\u200b", "").replace("\ufeff", "").replace("\u00a0", " ")
    out = []
    for ln in t.split("\n"):
        ln = re.sub(r"[ \t\r]+", " ", ln).strip()
        if ln:
            out.append(ln)
    return out


def smartchurch_bulletins(page):
    """목록 페이지에서 주보 링크·제목·날짜를 뽑아 최신 순으로 돌려줍니다."""
    seen, out = set(), []
    for m in BULLETIN_LINK_RE.finditer(page or ""):
        path, inner = m.group(1), m.group(2)
        if path in seen:
            continue
        seen.add(path)
        title = html_unescape(re.sub(r"<[^>]+>", " ", inner))
        title = re.sub(r"\s+", " ", title).strip()
        dm = BULLETIN_DATE_RE.search(title)
        if not dm:
            continue
        try:
            day = datetime.date(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)))
        except ValueError:
            continue
        out.append({"sunday_date": day.strftime("%Y-%m-%d"), "title": title, "source_url": SMARTCHURCH_BASE + path})
    out.sort(key=lambda x: x["sunday_date"], reverse=True)
    return out


def _bulletin_content_html(page):
    """상세 페이지에서 주보 본문(content-html) 부분만 잘라 냅니다.

    스마트처치는 Next.js 라서 같은 본문이 화면용 HTML 과 스크립트 안 문자열로 두 번 들어 있습니다.
    스크립트 안의 사본(따옴표가 \\" 로 이스케이프된 것)은 <img src="…"> 모양이 아니어서
    아래 추출에서 자연스럽게 걸러지지만, 본문 칸으로 범위를 좁혀 두 번 세지 않게 합니다.
    """
    text = page or ""
    m = re.search(r"(?is)<div[^>]+class=\"[^\"]*content-html[^\"]*\"[^>]*>", text)
    if not m:
        return text
    seg = text[m.end():]
    stop = re.search(r"(?is)<script\b|</main>|<footer\b", seg)
    if stop:
        seg = seg[: stop.start()]
    return seg


def smartchurch_bulletin_image_urls(page, limit=BULLETIN_IMAGES_PER_ISSUE):
    """주보 상세 HTML 에서 본문 사진(online_weekly/ …) 주소를 나온 차례대로 뽑습니다.

    첫 두 장이 1면·2면 주보 사진입니다(스마트처치가 올릴 때 …-resized.webp 로 줄여 둔 것).
    교회 로고·지도·아이콘은 주소에 online_weekly/ 가 없어 제외됩니다.
    """
    seg = _bulletin_content_html(page)
    out, seen = [], set()
    for tag in BULLETIN_IMG_TAG_RE.finditer(seg):
        src = BULLETIN_IMG_SRC_RE.search(tag.group(0))
        if not src:
            continue
        url = html_unescape(src.group(1)).strip()
        if not url.lower().startswith("https://"):
            continue
        low = url.lower()
        if "online_weekly/" not in low:
            continue
        if any(skip in low for skip in BULLETIN_IMG_SKIP):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append(url)
        if limit and len(out) >= limit:
            break
    return out


def bulletin_image_urls(raw):
    """sunday_bulletins.image_urls_json 값을 안전하게 목록으로 바꿉니다."""
    if isinstance(raw, list):
        items = raw
    else:
        try:
            items = json.loads(raw or "[]")
        except (ValueError, TypeError):
            items = []
    if not isinstance(items, list):
        return []
    out = []
    for item in items:
        url = item.get("url") if isinstance(item, dict) else item
        url = str(url or "").strip()
        if url.lower().startswith("https://") and url not in out:
            out.append(url[:600])
    return out[:BULLETIN_IMAGES_PER_ISSUE]


def _bulletin_field(lines, labels):
    """'말씀 본문:' 처럼 이름표 뒤의 값을 찾습니다. 같은 줄이 비면 다음 줄을 씁니다."""
    for i, ln in enumerate(lines):
        for lab in labels:
            if lab in ln:
                val = ln.split(lab, 1)[1].strip().lstrip(":：").strip()
                if not val and i + 1 < len(lines):
                    val = lines[i + 1].strip()
                return re.sub(r"\s+", " ", val).strip()
    return ""


def _bulletin_news(lines):
    """‘성현벧엘교회 주요 소식 및 일정’ 아래의 1. 2. 3. 번호별 소식을 뽑습니다."""
    start = -1
    for i, ln in enumerate(lines):
        if BULLETIN_NEWS_HEAD_RE.search(ln):
            start = i
            break
    if start < 0:
        return []
    items = []
    for ln in lines[start + 1:]:
        if BULLETIN_NEWS_STOP_RE.search(ln):
            break
        m_ = BULLETIN_NEWS_ITEM_RE.match(ln)
        if m_:
            items.append({"title": m_.group(2).strip(), "body": ""})
            continue
        if not items:
            continue
        items[-1]["body"] = (items[-1]["body"] + ("\n" if items[-1]["body"] else "") + ln).strip()
    return [it for it in items if it["title"]]


# 교회 주요 소식 가운데 [더보기] 없이 처음부터 끝까지 모두 펼쳐 보여 줄 소식.
# 담임목사님 지시(2026-12-19): ① 「합심기도」(1) 2) 3) 4) 기도제목) ② 「새벽예배 및 새벽 말씀 묵상 웹앱 안내」.
# 번호(1번·8번)가 아니라 제목·내용의 낱말로 찾으므로, 주보마다 소식 순서가 바뀌거나
# 다음 주보가 올라와도 같은 규칙이 그대로 적용됩니다.
BULLETIN_NEWS_FULL_PRAYER_RE = re.compile(r"합심\s*기도")
BULLETIN_NEWS_FULL_DAWN_RE = re.compile(r"(?:새벽\s*예배|새벽\s*말씀)")
BULLETIN_NEWS_FULL_WEBAPP_RE = re.compile(r"(?:묵상|웹앱)")


def bulletin_news_always_full(title, body=""):
    """이 주보 소식을 [더보기] 없이 전체 펼쳐 보여 줄지 — 제목·내용의 낱말로 판단합니다."""
    text = str(title or "") + "\n" + str(body or "")
    if BULLETIN_NEWS_FULL_PRAYER_RE.search(text):
        return True
    if BULLETIN_NEWS_FULL_DAWN_RE.search(text) and BULLETIN_NEWS_FULL_WEBAPP_RE.search(text):
        return True
    return False


def _bulletin_worship(lines):
    """‘예배 및 모임 안내’ 표에서 주일 낮 예배 시간·장소를 찾습니다 (없으면 기본값)."""
    for i, ln in enumerate(lines):
        if re.sub(r"\s+", "", ln) == "주일낮예배":
            nxt = lines[i + 1:i + 4]
            time_, place = "", ""
            if len(nxt) >= 2:
                if re.search(r"오전|오후|\d{1,2}:\d{2}", nxt[0]):
                    time_ = nxt[0]
                if "층" in nxt[1] or "홀" in nxt[1]:
                    place = nxt[1]
            return time_ or BULLETIN_DEFAULT_TIME, place or BULLETIN_DEFAULT_PLACE
    return BULLETIN_DEFAULT_TIME, BULLETIN_DEFAULT_PLACE


def smartchurch_bulletin_detail(page, source_url, listed_title=""):
    """주보 상세 페이지에서 제목·날짜·본문·설교 제목·핵심 메시지·주요 소식을 뽑습니다."""
    lines = _bulletin_lines(page)
    title = listed_title or ""
    m_ = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", page or "")
    if m_:
        t = html_unescape(re.sub(r"<[^>]+>", " ", m_.group(1)))
        t = re.sub(r"\s+", " ", t).strip()
        if t:
            title = t

    sunday_date = ""
    dm = BULLETIN_DATE_RE.search(title)
    if not dm:
        for ln in lines[:40]:
            hit = BULLETIN_DATE_RE.search(ln)
            if hit and ("예배" in ln or "소식" in ln or ln.rstrip().endswith("호")):
                dm = hit
                break
    if dm:
        try:
            sunday_date = "%04d-%02d-%02d" % (int(dm.group(1)), int(dm.group(2)), int(dm.group(3)))
        except ValueError:
            sunday_date = ""

    passage = _bulletin_field(lines, ("말씀 본문:", "말씀 본문：", "말씀 본문"))
    passage = re.sub(r"\([^)]*(?:면|page)[^)]*\)", "", passage).strip()
    passage = passage.strip("📖 ").strip()

    sermon_line = _bulletin_field(lines, ("설교 제목:", "설교 제목：", "설교 제목"))
    sermon_title, preacher = sermon_line, ""
    if " / " in sermon_line:
        sermon_title, preacher = [x.strip() for x in sermon_line.split(" / ", 1)]

    key_message = _bulletin_field(lines, ("핵심 메시지:", "핵심 메시지：", "핵심 메시지"))
    worship_time, worship_place = _bulletin_worship(lines)

    return {
        "sunday_date": sunday_date,
        "title": title,
        "passage": passage,
        "sermon_title": sermon_title,
        "preacher": preacher,
        "key_message": key_message,
        "news": _bulletin_news(lines),
        "source_url": source_url,
        "worship_time": worship_time,
        "worship_place": worship_place,
        # 주보 1면·2면 사진 주소 (첫 두 장). 사진 파일은 내려받지 않고 주소만 담습니다.
        "image_urls": smartchurch_bulletin_image_urls(page),
    }


def fetch_sunday_bulletin(target_date=None):
    """스마트처치에서 주일 주보 한 편을 가져옵니다.
    target_date(YYYY-MM-DD)가 있으면 그 날짜 주보를, 없으면 가장 최근 주보를 읽습니다."""
    items = smartchurch_bulletins(_bulletin_get(SMARTCHURCH_LIST_URL))
    if not items:
        return None
    pick = None
    if target_date:
        for it in items:
            if it["sunday_date"] == target_date:
                pick = it
                break
        if not pick:
            return None
    else:
        pick = items[0]
    data = smartchurch_bulletin_detail(_bulletin_get(pick["source_url"]), pick["source_url"], pick["title"])
    data["sunday_date"] = data.get("sunday_date") or pick["sunday_date"]
    return data


def save_sunday_bulletin(con, data):
    """주보 한 편을 sunday_bulletins 에 저장(upsert)합니다."""
    news = data.get("news") if isinstance(data.get("news"), list) else []
    news = [
        {"title": str((x or {}).get("title") or "")[:200], "body": str((x or {}).get("body") or "")[:4000]}
        for x in news
        if isinstance(x, dict)
    ]
    images = bulletin_image_urls(data.get("image_urls"))
    con.execute(
        "INSERT INTO sunday_bulletins(sunday_date,title,passage,sermon_title,preacher,key_message,news_json,"
        "source_url,updated_at,worship_time,worship_place,image_urls_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(sunday_date) DO UPDATE SET title=excluded.title, passage=excluded.passage,"
        " sermon_title=excluded.sermon_title, preacher=excluded.preacher, key_message=excluded.key_message,"
        " news_json=excluded.news_json, source_url=excluded.source_url, updated_at=excluded.updated_at,"
        " worship_time=excluded.worship_time, worship_place=excluded.worship_place,"
        # 이번에 사진 주소를 못 얻었더라도 이미 담아 둔 주소는 지우지 않습니다.
        " image_urls_json=CASE WHEN excluded.image_urls_json <> '[]' THEN excluded.image_urls_json"
        " ELSE sunday_bulletins.image_urls_json END",
        (
            data["sunday_date"],
            str(data.get("title") or "")[:200],
            str(data.get("passage") or "")[:200],
            str(data.get("sermon_title") or "")[:300],
            str(data.get("preacher") or "")[:100],
            str(data.get("key_message") or "")[:4000],
            json.dumps(news, ensure_ascii=False),
            str(data.get("source_url") or "")[:500],
            iso(),
            str(data.get("worship_time") or "")[:60],
            str(data.get("worship_place") or "")[:80],
            json.dumps(images, ensure_ascii=False),
        ),
    )
    con.commit()


def bulletin_active():
    """주일 주보 화면을 보여 줄 때인지 — 토요일·주일(Asia/Seoul). ?preview_day= 로 미리 볼 수 있습니다."""
    pv = (request.args.get("preview_day") or "").strip().lower()
    if pv:
        return pv in ("sat", "saturday", "sun", "sunday", "토", "일", "5", "6")
    wd = _preview_weekday()
    if wd is not None:
        return wd in (5, 6)
    return now().weekday() in (5, 6)


def this_sunday(day=None):
    """이번 주 일요일 — 주일이면 오늘, 그 밖의 날이면 다가오는 일요일."""
    return sunday_of_date(day or now().date())


def sunday_bulletin_row_payload(con, row, lang="ko", u=None, gk="", include_days=True):
    """sunday_bulletins 한 줄을 화면에 그릴 수 있는 모양으로 바꿉니다."""
    news = []
    try:
        raw = json.loads(row["news_json"] or "[]")
        if isinstance(raw, list):
            for it in raw:
                if isinstance(it, dict) and (it.get("title") or it.get("body")):
                    n_title = str(it.get("title") or "")
                    n_body = str(it.get("body") or "")
                    # always_full — 합심기도·새벽예배 묵상 웹앱 안내는 화면이 [더보기] 없이 다 펼칩니다.
                    # 영어 화면에서도 같은 소식이 펼쳐지도록 번역 전 한국어 원문으로 판단해 함께 내려 줍니다.
                    news.append({
                        "title": n_title,
                        "body": n_body,
                        "always_full": bulletin_news_always_full(n_title, n_body),
                    })
    except (ValueError, TypeError):
        news = []
    out = {
        "date": row["sunday_date"],
        "title": row["title"] or "",
        "passage": row["passage"] or "",
        "sermon_title": row["sermon_title"] or "",
        "preacher": row["preacher"] or "",
        "key_message": row["key_message"] or "",
        "news": news,
        "source_url": row["source_url"] or "",
        "worship_time": (row["worship_time"] or BULLETIN_DEFAULT_TIME),
        "worship_place": (row["worship_place"] or BULLETIN_DEFAULT_PLACE),
        "updated_at": row["updated_at"] or "",
        "image_urls": bulletin_image_urls(row["image_urls_json"] if "image_urls_json" in row.keys() else "[]"),
        "days": [],
    }
    if include_days:
        try:
            anchor = datetime.datetime.strptime(row["sunday_date"], "%Y-%m-%d").date() - datetime.timedelta(days=2)
        except (ValueError, TypeError):
            anchor = None
        out["days"] = weekly_sermons(con, u, gk, lang, day=anchor) if anchor else []
    if lang == "en":
        texts = [
            out["title"], out["passage"], out["sermon_title"], out["key_message"],
            out["worship_time"], out["worship_place"],
        ] + [n["title"] for n in news] + [n["body"] for n in news]
        tr = cached_translate(con, texts)
        out["title"] = tr[0] or out["title"]
        out["passage"] = passage_en(out["passage"]) or tr[1] or out["passage"]
        out["sermon_title"] = tr[2] or out["sermon_title"]
        out["key_message"] = tr[3] or out["key_message"]
        out["worship_time"] = tr[4] or out["worship_time"]
        out["worship_place"] = tr[5] or out["worship_place"]
        n = 6
        for item in news:
            item["title"] = tr[n] or item["title"]
            n += 1
        for item in news:
            item["body"] = tr[n] or item["body"]
            n += 1
        # 담임목사님 이름은 교회에서 쓰는 영어 표기로 바로잡습니다.
        if "양희원" in (out["preacher"] or ""):
            out["preacher"] = "Rev. Hee-won Yang"
        elif has_korean(out["preacher"]):
            out["preacher"] = cached_translate(con, [out["preacher"]])[0] or out["preacher"]
        out["lang"] = "en"
    return out


def sunday_bulletin_payload(con, u=None, gk="", lang="ko", include_days=True):
    """토요일·주일이면 이번 주 주보를 내려 줍니다. 주보가 없으면 None — 기존 토요일 화면 그대로."""
    if not bulletin_active():
        return None
    sunday = this_sunday().strftime("%Y-%m-%d")
    row = con.execute("SELECT * FROM sunday_bulletins WHERE sunday_date=?", (sunday,)).fetchone()
    if not row:
        return None
    return sunday_bulletin_row_payload(con, row, lang=lang, u=u, gk=gk, include_days=include_days)


# ---------------------------------------------------------------- 주보 웹진 뷰어 (/jubo)
#
# 인쇄 주보 2쪽을 교인이 휴대폰·컴퓨터에서 넘겨 보는 웹진입니다.
# 사진은 스마트처치 S3 주소를 <img src> 로 그대로 불러오고, 서버 디스크에는 아무것도 두지 않습니다.

JUBO_MAX_ISSUES = 12
JUBO_TEMPLATE_FILE = "jubo.html"
_JUBO_CACHE = {"mtime": None, "text": ""}

# ---------------------------------------------------------------- 특별 절기 예배 순서지
# 성탄 감사 예배 · 송구영신 예배처럼 절기에만 드리는 특별 예배 순서지는 스마트처치 주일 주보와 따로,
# 앱에 함께 담은 그림 파일(assets/bulletins/<날짜>/page1.webp·page2.webp)로 /jubo 웹진에 올립니다.
# 그 폴더에 그림이 들어오는 순간 /jubo 목록과 특별 말씀 화면의 「순서지 보기」 버튼이 저절로 켜집니다.
SPECIAL_BULLETINS = {
    "2026-12-25": {
        "title": "2026년 성탄 감사 예배 순서지",
        "pick": "2026년 12월 25일 (성탄 감사 예배)",
        "og_title": "성탄 감사 예배 순서지 · 성현벧엘교회",
        "og_desc": "2026년 12월 25일(금) 오전 11시 성탄 감사 예배 순서지를 웹진으로 만나보세요.",
        "h1": "성현벧엘교회 2026년 성탄 감사 예배 순서지",
        "passage": "누가복음 2장 25~32절",
        "sermon_title": "내 눈이 주의 구원을 보았사오니",
    },
    "2026-12-31": {
        "title": "2026년 송구영신 예배 순서지",
        "pick": "2026년 12월 31일 (송구영신 예배)",
        "og_title": "송구영신 예배 순서지 · 성현벧엘교회",
        "og_desc": "2026년 12월 31일(목) 오후 9시 송구영신 예배 순서지를 웹진으로 만나보세요.",
        "h1": "성현벧엘교회 2026년 송구영신 예배 순서지",
        "passage": "누가복음 2장 36~38절",
        "sermon_title": "감사와 기도의 자리로 여는 새해",
    },
}
BULLETIN_ASSET_DIR = os.path.join("assets", "bulletins")


def special_bulletin_images(day_str):
    """특별 절기 순서지 그림 주소 — assets/bulletins/<날짜>/page1.webp(·page2.webp) 가 있을 때만."""
    urls = []
    for name in ("page1.webp", "page2.webp"):
        if os.path.isfile(os.path.join(BASE_DIR, BULLETIN_ASSET_DIR, str(day_str), name)):
            urls.append("/assets/bulletins/%s/%s" % (day_str, name))
    return urls


def jubo_weekday_ko(day):
    """주보 날짜의 요일 — 주일(일요일)은 「일」이 아니라 「주일」로 적습니다."""
    return "주일" if day.weekday() == 6 else WEEKDAY_KO[day.weekday()]


def jubo_title_for(day_str):
    """2026-12-13 → 2026년 12월 13일 주보"""
    day = _seo_date(day_str)
    if not day:
        return "주보"
    return "%d년 %d월 %d일 주보" % (day.year, day.month, day.day)


def jubo_short_label(day_str):
    """날짜 고르기 목록에 쓰는 짧은 이름 — 2026년 12월 13일 (주일)"""
    day = _seo_date(day_str)
    if not day:
        return str(day_str or "")
    return "%d년 %d월 %d일 (%s)" % (day.year, day.month, day.day, jubo_weekday_ko(day))


def jubo_long_date(day_str):
    """2026-12-13 → 2026년 12월 13일 (주일)"""
    day = _seo_date(day_str)
    if not day:
        return str(day_str or "")
    return "%d년 %d월 %d일 (%s)" % (day.year, day.month, day.day, jubo_weekday_ko(day))


def jubo_bulletins(con, limit=JUBO_MAX_ISSUES):
    """웹진으로 보여 줄 수 있는 주보 목록 — 사진 주소가 있는 것만, 최신 날짜부터.

    주일 주보(sunday_bulletins)와 특별 절기 예배 순서지(SPECIAL_BULLETINS)를 날짜 순으로 함께 담습니다.
    특별 절기 항목은 special=True 이고, 기본 /jubo 화면은 주일 주보 중 가장 최근 것을 엽니다.
    """
    rows = con.execute(
        "SELECT * FROM sunday_bulletins ORDER BY sunday_date DESC LIMIT ?", (max(1, limit) * 2,)
    ).fetchall()
    out = []
    for row in rows:
        urls = bulletin_image_urls(row["image_urls_json"])
        if not urls:
            continue
        out.append({
            "date": row["sunday_date"],
            "title": jubo_title_for(row["sunday_date"]),
            "label": jubo_short_label(row["sunday_date"]),
            "pick": jubo_short_label(row["sunday_date"]) + " 주보",
            "sermon_title": row["sermon_title"] or "",
            "passage": row["passage"] or "",
            "source_url": row["source_url"] or "",
            "updated_at": row["updated_at"] or "",
            "image_urls": urls,
            "special": False,
        })
        if len(out) >= limit:
            break
    for day, meta in SPECIAL_BULLETINS.items():
        urls = special_bulletin_images(day)
        if not urls:
            continue
        out.append({
            "date": day,
            "title": meta["title"],
            "label": jubo_short_label(day),
            "pick": meta["pick"],
            "sermon_title": meta.get("sermon_title", ""),
            "passage": meta.get("passage", ""),
            "source_url": "",
            "updated_at": "",
            "image_urls": urls,
            "special": True,
            "og_title": meta["og_title"],
            "og_desc": meta["og_desc"],
            "h1": meta["h1"],
        })
    out.sort(key=lambda it: it["date"], reverse=True)
    return out[:limit]


def jubo_default_issue(issues):
    """기본 /jubo 화면에 열 주보 — 특별 절기 순서지보다 주일 주보 중 가장 최근 것을 먼저 엽니다."""
    if not issues:
        return None
    return next((it for it in issues if not it.get("special")), issues[0])


def _jubo_template():
    """jubo.html 원본 — 파일이 바뀌면 다시 읽습니다."""
    path = os.path.join(BASE_DIR, JUBO_TEMPLATE_FILE)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    if _JUBO_CACHE["mtime"] != mtime or not _JUBO_CACHE["text"]:
        with open(path, "r", encoding="utf-8") as fh:
            _JUBO_CACHE["text"] = fh.read()
        _JUBO_CACHE["mtime"] = mtime
    return _JUBO_CACHE["text"]


def _jubo_picker_html(issues, current):
    """저장된 주보가 여럿이면 머리글에 날짜 고르기 드롭다운을 답니다."""
    if len(issues) < 2:
        return ""
    opts = []
    for it in issues:
        sel = " selected" if it["date"] == current else ""
        opts.append('<option value="%s"%s>%s</option>' % (
            _seo_escape(it["date"]), sel, _seo_escape(it.get("pick") or (it["label"] + " 주보"))
        ))
    return (
        '<div class="pick">'
        '<label class="visually-hidden" for="pickDate">주보 날짜 고르기</label>'
        '<select id="pickDate" aria-label="주보 날짜 고르기">%s</select>'
        "</div>" % "".join(opts)
    )


def _jubo_notice_html():
    return (
        "<strong>주보 사진이 아직 올라오지 않았습니다</strong>"
        "이번 주 주보가 스마트처치에 올라오면 여기에서 1면·2면으로 바로 보실 수 있습니다."
        '<br><a href="/">새벽 말씀 보러 가기</a>'
    )


def _jubo_seo_meta(issue, is_latest, requested):
    """웹진 화면의 <title>·설명·대표 주소.

    카카오톡 미리보기에서 제목 한 줄(15~18자)과 설명 두 줄(35~45자)이 잘리지 않도록
    가장 최근 주보(기본 /jubo)와 지난 날짜 주보(/jubo/<날짜>)의 문구를 나눕니다.
    """
    day = (issue or {}).get("date") or ""
    if day and (issue or {}).get("special"):
        # 특별 절기 예배 순서지 — 그 절기에 맞춘 제목과 설명
        return {
            "title": issue.get("og_title") or ("%s · 성현벧엘교회" % issue.get("title", "예배 순서지")),
            "description": issue.get("og_desc") or "예배 순서지를 웹진으로 만나보세요.",
            "h1": issue.get("h1") or ("성현벧엘교회 " + issue.get("title", "")),
            "canonical": "%s/jubo/%s" % (SITE_URL, day),
            "noindex": False,
            "date": day,
            "keywords": ", ".join(SEO_KEYWORDS),
        }
    title_txt = jubo_title_for(day) if day else "주일 주보"
    if day and not is_latest:
        # 지난 날짜 주보 — 「12월 6일 주보 · 성현벧엘교회」
        d = _seo_date(day)
        title = "%d월 %d일 주보 · 성현벧엘교회" % (d.month, d.day) if d else "성현벧엘교회 온라인 주보"
        desc = "성현벧엘교회 주일 예배 순서와 말씀, 교회 소식을 1·2면 웹진으로 만나보세요."
    else:
        # 기본(/jubo)과 가장 최근 주보 — 웹앱 전체를 아우르는 고정 문구
        title = "성현벧엘교회 온라인 주보"
        desc = "이번 주일 예배 순서와 말씀, 교회 소식을 1·2면 웹진으로 편하게 만나보세요."
    canonical = "%s/jubo" % SITE_URL
    if day and not is_latest:
        canonical = "%s/jubo/%s" % (SITE_URL, day)
    return {
        "title": title,
        "description": desc,
        "h1": "성현벧엘교회 %s" % ("%s 주보" % jubo_long_date(day) if day else "주일 주보"),
        "canonical": canonical,
        "noindex": bool(requested and not day),
        "date": day,
        "keywords": ", ".join(SEO_KEYWORDS),
    }


def _jubo_render(issue, issues, requested=""):
    page = _jubo_template()
    day = (issue or {}).get("date") or ""
    title_txt = (issue or {}).get("title") or (jubo_title_for(day) if day else "주일 주보")
    urls = (issue or {}).get("image_urls") or []
    data = {
        "title": title_txt,
        "date": day,
        "pages": [{"url": u} for u in urls],
    }
    default_issue = jubo_default_issue(issues)
    is_latest = bool(default_issue) and day == default_issue["date"]
    meta = _jubo_seo_meta(issue, is_latest, requested)
    # 검색 로봇이 읽을 본문 — 화면 위 설명과 같은 내용을 머리말 옆에 조용히 둡니다.
    ctx = {
        "sermon": None,
        "bulletin": {
            "date": day,
            "passage": (issue or {}).get("passage") or "",
            "sermon_title": (issue or {}).get("sermon_title") or "",
            "preacher": "양희원 담임목사",
        },
        "pinned": False,
        "requested": "" if is_latest else day,
        "recent": [],
    }
    js = json.dumps(data, ensure_ascii=False)
    js = js.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    page = page.replace("__JUBO_HEAD_TITLE__", _seo_escape(meta["title"]), 1)
    page = page.replace("__JUBO_TITLE__", _seo_escape(title_txt), 1)
    page = page.replace("__JUBO_PICKER__", _jubo_picker_html(issues, day), 1)
    page = page.replace("__JUBO_NOTICE__", _jubo_notice_html(), 1)
    if not urls:
        # 사진이 없을 때는 스크립트가 돌기 전에도 안내가 보이도록 서버가 미리 켜 둡니다.
        page = page.replace('<div class="notice" id="notice">', '<div class="notice on" id="notice">', 1)
    page = page.replace("__JUBO_DATA__", js, 1)
    # 링크 미리보기(카카오톡·문자·SNS)용 설명·OG 태그 — jubo.html 에는 자리가 없어 여기서 넣습니다.
    social = [
        '<meta name="description" content="%s">' % _seo_escape(meta["description"]),
        '<meta property="og:title" content="%s">' % _seo_escape(meta["title"]),
        '<meta property="og:description" content="%s">' % _seo_escape(meta["description"]),
        '<meta property="og:type" content="website">',
        '<meta property="og:site_name" content="성현벧엘교회">',
        '<meta property="og:url" content="%s">' % _seo_escape(meta["canonical"]),
    ]
    page = page.replace("</head>", "\n".join(social) + "\n" + _seo_head_html(meta, ctx) + "\n</head>", 1)
    resp = Response(page, mimetype="text/html")
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/jubo")
def api_jubo():
    """저장된 주보 목록 + 최신 주보의 사진 주소 (공개)."""
    con = get_db()
    issues = jubo_bulletins(con)
    return jsonify(ok=True, data={
        "latest": jubo_default_issue(issues),
        "bulletins": issues,
        "count": len(issues),
        "viewer": "%s/jubo" % SITE_URL,
    })


@app.get("/jubo", strict_slashes=False)
@app.get("/jubo/<sunday_date>", strict_slashes=False)
def jubo_page(sunday_date=None):
    """인쇄 주보 2쪽 웹진 — 날짜를 비우면 가장 최근 주보."""
    con = get_db()
    record_visit(con, current_user(con))
    issues = jubo_bulletins(con)
    requested = (sunday_date or "").strip()
    if requested and not re.match(r"^\d{4}-\d{2}-\d{2}$", requested):
        return redirect("/jubo", code=301)
    if requested:
        for it in issues:
            if it["date"] == requested:
                return _jubo_render(it, issues, requested)
        # 그 날짜 주보가 사진과 함께 저장되어 있지 않으면 최신 주보로 보냅니다.
        return redirect("/jubo", code=302)
    if issues:
        # 날짜를 비우면 주일 주보 중 가장 최근 것(예: 2026-12-20 주일) — 특별 절기 순서지는 날짜로 엽니다.
        return _jubo_render(jubo_default_issue(issues), issues)
    # 아직 사진이 담긴 주보가 없음 — 빈 화면 대신 안내를 보여 줍니다.
    row = con.execute("SELECT * FROM sunday_bulletins ORDER BY sunday_date DESC LIMIT 1").fetchone()
    empty = {
        "date": row["sunday_date"] if row else "",
        "passage": row["passage"] if row else "",
        "sermon_title": row["sermon_title"] if row else "",
        "image_urls": [],
    }
    return _jubo_render(empty, issues)


# ---------------------------------------------------------------- 특별 절기 말씀 배달 (/special/<날짜>)
#
# 성탄 감사 예배(12/25) · 송구영신 예배(12/31)처럼 절기에만 드리는 특별 예배의 말씀을
# 평일 새벽 말씀 배달과 같은 다섯 영역(본문·찬송·핵심 구절 / 도입 인사 / 묵상 포인트 1·2 /
# 함께 드리는 기도 / 마무리 축복·서명)으로 전하는 전용 화면입니다.
# sermons · sunday_bulletins 표는 건드리지 않으므로 평일 새벽 말씀 화면과 예약 말씀은 그대로입니다.
# 상단·중간의 「📄 … 순서지 보기」 버튼은 assets/bulletins/<날짜>/ 파일이 있을 때만 켜집니다.

SPECIAL_TEMPLATE_FILE = "special.html"
_SPECIAL_CACHE = {"mtime": None, "text": ""}


def _special_godpia_url(book_code, chap, sec):
    """본문 장절 → 갓피아 성경 읽기 주소 (index.html 의 godpiaUrl 과 같은 규칙)."""
    return (
        "https://www.godpia.com/read/reading.asp?ver=gae&vol=%s&chap=%d&sec=%d&goSec=gae_%s_%d_%d"
        % (book_code, chap, sec, book_code, chap, sec)
    )


SPECIAL_SERVICES = {
    "2026-12-25": {
        "kind": "christmas",
        "badge": "성탄 감사 예배 · 오전 11시",
        "h1": "성탄 감사 예배 말씀 배달",
        "date": "2026년 12월 25일(금) · 성현벧엘교회",
        "lede": "함께 드리는 모든 교회와 성도님께 전합니다",
        "head_title": "2026 성탄 감사 예배 말씀 배달 · 성현벧엘교회",
        "desc": "누가복음 2:25~32 「내 눈이 주의 구원을 보았사오니」 — 순서지와 함께 나누는 성탄 말씀",
        "passage": "누가복음 2장 25~32절",
        "godpia": _special_godpia_url("luk", 2, 25),
        "sermon_title": "내 눈이 주의 구원을 보았사오니",
        "who_sub": "성탄 감사 예배 · 담임목사",
        "datestamp": "12/25",
        # 성탄 감사 예배 찬송 — 화면 표시 글과 @BeecompanyCCM 채널 영상(번호·제목 확인 2026-12-19).
        # '고요한 밤 거룩한 밤'은 새찬송가 109장, '기쁘다 구주 오셨네'는 115장입니다.
        "hymns": [
            {"label": "109장 고요한 밤 거룩한 밤", "video_id": "O48aJ77d39M", "url": "https://youtu.be/O48aJ77d39M"},
            {"label": "115장 기쁘다 구주 오셨네", "video_id": "W86m5dGPw5k", "url": "https://youtu.be/W86m5dGPw5k"},
        ],
        "verse": "주재여 이제는 말씀하신 대로\n종을 평안히 놓아주시는도다\n내 눈이 주의 구원을 보았사오니",
        "verse_ref": "누가복음 2장 29~30절",
        "bulletin_day": "2026-12-25",
        "bulletin_label": "성탄 감사 예배 순서지",
        "bulletin_pending": "",
        "intro": (
            "할렐루야! 우리를 죄와 절망에서 건지시기 위해 이 땅에 오신 예수 그리스도의 은혜와 평강이 "
            "이 말씀을 함께 나누는 모든 교회와 가정 위에 충만하시기를 축복합니다. 오늘은 온 교회가 함께 모여 "
            "예수 그리스도의 오심을 기뻐하고 감사로 예배드리는 복된 성탄 감사 예배의 날입니다.\n\n"
            "오늘 말씀은 12월 31일 송구영신 예배까지 한 호흡으로 이어지는 연말 말씀의 첫 자리입니다. "
            "2026년 한 해 우리는 ‘구원의 시작, 하나님의 부르심’이라는 주제와 ‘돌아오라 주께로’라는 표어를 "
            "붙들고 걸어왔습니다. 구원은 우리의 공로나 경건한 노력이 아니라, 하나님께서 먼저 우리를 부르시고 "
            "구원 서정의 9단계를 따라 친히 이끌어 가시는 전적인 은혜이자 사랑입니다.\n\n"
            "성탄에 오신 구원자를 고백하는 오늘, 그 은혜와 사랑 앞에 함께 서시기를 바랍니다."
        ),
        "points": [
            {
                "head": "은혜로 소망을 기다리는 자에게 구원을 주십니다",
                "body": (
                    "성전에 올라온 시므온은 ‘의롭고 경건하여 이스라엘의 위로를 기다리는 자’였습니다(눅 2:25). "
                    "그러나 그의 경건과 기다림은 스스로 만든 공로가 아니라, ‘성령이 그 위에 계시더라’, "
                    "‘성령의 지시를 받았더니’라는 말씀처럼 성령께서 먼저 역사하시고 약속을 붙들게 하신 은혜의 열매였습니다. "
                    "시므온이 붙든 것은 자신의 의로움이 아니라 약속하신 구원자 메시아였습니다.\n\n"
                    "2026년 한 해에도 우리의 힘과 계산으로는 감당할 수 없었던 삶의 무게와 염려, 아픔의 순간들이 있었습니다. "
                    "그러나 성탄은 바로 그 자리에 하나님께서 먼저 찾아오셔서 ‘위로와 소망’이 되어 주셨음을 알려 줍니다. "
                    "성령 안에서 소망의 약속을 붙드는 자에게 하나님께서는 구원의 은혜를 베풀어 주십니다."
                ),
            },
            {
                "head": "예수 그리스도의 구원을 구주와 소망으로 고백합니다",
                "body": (
                    "시므온은 아기 예수를 품에 안고 하나님을 ‘주재여’라고 부르며 “내 눈이 주의 구원을 보았사오니”라고 "
                    "고백했습니다(눅 2:29~30). 연약한 아기로 오셨지만, 그분은 장차 십자가에서 우리의 죄값을 대신 치르시고 "
                    "우리를 구속하실 구원자이셨습니다. 예수 그리스도를 고백한다는 것은 내 의지로 무언가를 만들어 내는 것이 "
                    "아니라, 하나님께서 우리를 구원하시기로 작정하신 그 크신 은혜 아래 이미 붙들린 존재임을 믿음으로 "
                    "시인하는 것입니다.\n\n"
                    "시므온은 그분을 ‘이방을 비추는 빛’이요 ‘이스라엘의 영광’이라고 고백했습니다(눅 2:32). "
                    "구원의 약속과 길은 이미 열렸고, 그 영광의 완성은 주님께서 다시 오실 그날에 남아 있습니다. "
                    "이미 주신 구원의 은혜를 고백하며 다시 오실 주님을 기다리는 소망의 빛을 비추며 살아갑시다. "
                    "12월 ‘고백’의 말씀을 붙든 우리는 이제 2027년 ‘구원의 확신, 믿음으로 사는 삶’의 새해를 향해 나아갑니다."
                ),
            },
        ],
        "prayer": [
            ("[은혜의 소망]", "성령의 인도하심 속에서 구원의 위로를 바라보게 하옵소서."),
            ("[구주의 고백]", "예수 그리스도의 구원을 나의 구주와 소망으로 고백하게 하옵소서."),
        ],
        "blessing": (
            "“여호와는 네게 복을 주시고 너를 지키시기를 원하며, 여호와는 그의 얼굴을 네게 비추사 은혜 베푸시기를 원하며, "
            "여호와는 그 얼굴을 네게로 향하여 드사 평강 주시기를 원하노라.”"
        ),
        "closing": (
            "오늘 성탄 감사 예배에서 시작된 고백이 12월 31일 송구영신 예배까지 이어지는 은혜로운 호흡이 되기를 바랍니다. "
            "십자가의 구속과 은혜를 믿음으로 고백할 때, 우리의 삶은 흔들리지 않는 소망 위에 서게 될 것입니다."
        ),
        "sign": "성현벧엘교회 담임목사 양희원",
        "series": {
            "href": "/special/2026-12-31",
            "kicker": "이어지는 말씀",
            "title": "▶ 이어지는 송구영신 예배 말씀 보기",
            "sub": "감사와 기도의 자리로 여는 새해 · 2026년 12월 31일(목) 오후 9시",
        },
    },
    "2026-12-31": {
        "kind": "newyear",
        "badge": "송구영신 예배 · 오후 9시",
        "h1": "송구영신 예배 말씀 배달",
        "date": "2026년 12월 31일(목) · 성현벧엘교회",
        "lede": "한 해를 감사로 닫고 새해를 기도와 예배로 여는 모든 교회와 성도님께 전합니다",
        "head_title": "2026 송구영신 예배 말씀 배달 · 성현벧엘교회",
        "desc": "누가복음 2:36~38 「감사와 기도의 자리로 여는 새해」 — 한 해의 감사와 새해의 기도로 나누는 말씀",
        "passage": "누가복음 2장 36~38절",
        "godpia": _special_godpia_url("luk", 2, 36),
        "sermon_title": "감사와 기도의 자리로 여는 새해",
        "who_sub": "송구영신 예배 · 담임목사",
        "datestamp": "12/31",
        # 송구영신 예배 찬송 — 화면 표시 글과 @BeecompanyCCM 채널 영상(번호·제목 확인 2026-12-19).
        # 순서지: 384장 나의 갈 길 다 가도록 · 301장 지금까지 지내온 것 · 550장 시온의 영광이 빛나는 아침
        "hymns": [
            {"label": "384장 나의 갈 길 다 가도록", "video_id": "VZdMLgChd-8", "url": "https://youtu.be/VZdMLgChd-8"},
            {"label": "301장 지금까지 지내온 것", "video_id": "YHIpJDIjEOU", "url": "https://youtu.be/YHIpJDIjEOU"},
            {"label": "550장 시온의 영광이 빛나는 아침", "video_id": "K482B2Sw4dY", "url": "https://youtu.be/K482B2Sw4dY"},
        ],
        "verse": "마침 이 때에 나아와서\n하나님께 감사하고\n예루살렘의 속량을 바라는\n모든 사람에게 그에 대하여 말하니라",
        "verse_ref": "누가복음 2장 38절",
        "bulletin_day": "2026-12-31",
        "bulletin_label": "송구영신 예배 순서지",
        "bulletin_pending": "순서지는 준비 중입니다. 순서지가 올라오면 이 자리에서 바로 보실 수 있습니다.",
        "intro": (
            "할렐루야! 2026년의 마지막 날, 한 해를 감사로 마무리하고 2027년 새해를 맞이하는 송구영신 예배의 자리에 "
            "함께하신 모든 교회와 성도님을 주님의 이름으로 환영하고 축복합니다.\n\n"
            "오늘 말씀은 지난 12월 25일 성탄 감사 예배에 이어지는 연말 연속 시리즈의 두 번째 말씀입니다. "
            "성탄절에 우리는 소망으로 오신 아기 예수님을 품에 안고 “내 눈이 주의 구원을 보았사오니”라고 고백했던 "
            "시므온을 만났습니다. 성탄에 고백한 소망이 한 해의 감사로 이어지고, 그 감사가 새해의 기도와 예배로 "
            "깊어지기를 바랍니다.\n\n"
            "우리는 2026년 한 해 동안 ‘구원의 시작, 하나님의 부르심’이라는 주제와 ‘돌아오라 주께로’라는 표어를 "
            "붙들고 걸어왔습니다. 이제 12월 ‘고백’의 여정을 지나 2027년 ‘구원의 확신’, 표어 ‘믿음으로 사는 삶’의 "
            "새해를 바라보고 있습니다. 오늘 이 자리에서 지나온 한 해를 감사로 고백하고, 기도와 예배의 자리를 새롭게 "
            "세우는 은혜를 함께 나누시기를 바랍니다."
        ),
        "points": [
            {
                "head": "성탄의 소망으로 한 해를 감사로 고백합니다",
                "body": (
                    "오늘 본문에는 시므온과 함께 성전에서 아기 예수님을 만난 여선지자 안나가 나옵니다. 안나는 결혼한 지 "
                    "일곱 해 만에 남편을 잃고 팔십사 세가 되도록 홀로 살았지만, 성전을 떠나지 않고 주야로 금식하며 기도함으로 "
                    "하나님을 섬겼습니다(눅 2:36~37). 그러나 아기 예수님을 마주한 그녀는 원망이나 한탄이 아니라 "
                    "“하나님께 감사하고”라고 반응했습니다(눅 2:38). 자신의 인생 한복판에 구원의 소망이신 예수님께서 "
                    "찾아오셨음을 깨달았기 때문입니다.\n\n"
                    "우리의 2026년 한 해도 마찬가지입니다. 염려가 찾아오고 힘에 부치는 순간이 있었지만, 여기까지 올 수 있었던 "
                    "것은 우리의 힘이나 완벽한 조건 때문이 아니라, 소망의 하나님께서 우리를 부르시고 돌이키시며 끝까지 "
                    "동행해 주신 은혜 때문입니다. 후회와 자책보다 “모든 것이 하나님의 은혜였습니다”라고 고백하며 2026년을 "
                    "감사로 마무리하시기를 축복합니다."
                ),
            },
            {
                "head": "은혜 안에서 기도와 예배의 자리를 세워 새해를 엽니다",
                "body": (
                    "본문의 ‘주야로 금식하며 기도함으로 섬김’은 구원을 끌어낸 공로나 조건이 아니라, 성령께서 깨우치시고 "
                    "약속을 붙들게 하신 은혜 안에서 구속주를 기다린 믿음의 반응이었습니다. 2027년 ‘구원의 확신, "
                    "믿음으로 사는 삶’의 새해를 맞으며, 흔들리지 않는 믿음과 구원의 확신을 누리는 통로가 바로 기도와 "
                    "예배입니다.\n\n"
                    "거창한 결심만이 아니라 새해 첫날부터 시작할 수 있는 작은 첫걸음을 내디뎌 봅시다. 하루에 단 10분이라도 "
                    "말씀을 펴고 기도하는 나만의 시간을 정해 보시고, 주일 예배와 수요예배, 금요기도회, 새벽 기도 등 "
                    "공 예배 자리에 10분 일찍 도착해 마음을 가다듬으며 예배를 준비하고 실천하시기를 권합니다. 그 작은 "
                    "기도와 예배의 실천이 우리 교회의 공 예배를 살리고, 안나처럼 속량을 바라는 이웃에게 복음의 소망을 "
                    "전하는 공동체가 될 것입니다."
                ),
            },
        ],
        "prayer": [
            ("[감사의 고백]", "지난 한 해를 지켜주신 구원의 은혜를 감사로 고백하게 하옵소서."),
            ("[기도와 예배]", "새해에는 기도의 자리를 구별하고 공 예배를 철저히 지키게 하옵소서."),
        ],
        "blessing": (
            "“여호와는 네게 복을 주시고 너를 지키시기를 원하며, 여호와는 그의 얼굴을 네게 비추사 은혜 베푸시기를 원하며, "
            "여호와는 그 얼굴을 네게로 향하여 드사 평강 주시기를 원하노라.”"
        ),
        "closing": (
            "성탄의 소망으로 지나온 한 해를 감사로 고백합시다. 그리고 은혜 안에서 기도와 예배의 자리를 세워, "
            "2027년 ‘구원의 확신, 믿음으로 사는 삶’의 새해를 은혜로 열어갑시다. 새해의 모든 날과 예배와 기도의 자리 위에 "
            "하나님의 크신 은혜와 평강이 넘치기를 주님의 이름으로 축원합니다."
        ),
        "sign": "성현벧엘교회 담임목사 양희원",
        "series": {
            "href": "/special/2026-12-25",
            "kicker": "지난 말씀",
            "title": "◀ 지난 성탄 감사 예배 말씀 보기",
            "sub": "내 눈이 주의 구원을 보았사오니 · 2026년 12월 25일(금) 성탄 감사 예배",
        },
    },
}


# ---------------------------------------------------------------- 기간 한정 특별 예배 바로가기 배너
#
# 새벽 말씀 배달 화면 맨 위에 잠깐씩만 보여 주는 1줄 바로가기 버튼입니다.
#  · 2026-12-21(월) 00:00 ~ 2026-12-25(금) 23:59 KST : 성탄 감사 예배 말씀 & 순서지 보기 → /special/2026-12-25
#  · 2026-12-28(월) 00:00 ~ 2026-12-31(목) 23:59 KST : 송구영신 예배 말씀 & 정보 보기 → /special/2026-12-31
#  · 그 밖의 날(2027-01-01 이후 포함)은 None — 화면은 지금 그대로입니다.
#  화면 확인용: ?preview_date=2026-12-21 (또는 ?preview_day= 와 함께) — 그 날짜 기준으로 답합니다.
SPECIAL_BANNERS = [
    {
        "key": "christmas-2026",
        "start": "2026-12-21",
        "end": "2026-12-25",
        "emoji": "\U0001F384",
        "label": "성탄 감사 예배 말씀 & 순서지 보기",
        "href": "/special/2026-12-25",
    },
    {
        "key": "newyear-2026",
        "start": "2026-12-28",
        "end": "2026-12-31",
        "emoji": "\U0001F56F\uFE0F",
        "label": "송구영신 예배 말씀 & 정보 보기",
        "href": "/special/2026-12-31",
    },
]


def _preview_date():
    """?preview_date=YYYY-MM-DD — 기간 한정 배너를 미리 볼 때 오늘 날짜 대신 쓰는 날짜."""
    pv = (request.args.get("preview_date") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", pv):
        return ""
    try:
        datetime.date.fromisoformat(pv)
    except ValueError:
        return ""
    return pv


def special_banner_payload():
    """기간 한정 특별 예배 바로가기 — Asia/Seoul 날짜 기준, 해당 기간이 아니면 None."""
    day = _preview_date() or now().strftime("%Y-%m-%d")
    for b in SPECIAL_BANNERS:
        if b["start"] <= day <= b["end"]:
            return {
                "key": b["key"],
                "emoji": b["emoji"],
                "label": b["label"],
                "href": b["href"],
                "start": b["start"],
                "end": b["end"],
                "today": day,
            }
    return None


def _special_template():
    """special.html 원본 — 파일이 바뀌면 다시 읽습니다."""
    path = os.path.join(BASE_DIR, SPECIAL_TEMPLATE_FILE)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    if _SPECIAL_CACHE["mtime"] != mtime or not _SPECIAL_CACHE["text"]:
        with open(path, "r", encoding="utf-8") as fh:
            _SPECIAL_CACHE["text"] = fh.read()
        _SPECIAL_CACHE["mtime"] = mtime
    return _SPECIAL_CACHE["text"]


_SPECIAL_YT_RE = re.compile(
    r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:[^#]*?[?&])?v=|shorts/|embed/|live/|v/))([A-Za-z0-9_-]{11})"
)
_SPECIAL_PLAY_ICON = (
    '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="currentColor">'
    '<path d="M8.8 5.9c0-.9 1-1.5 1.8-1l8.2 5.1c.7.5.7 1.6 0 2.1l-8.2 5.1c-.8.5-1.8-.1-1.8-1V5.9Z"></path></svg>'
)
_SPECIAL_NOTE_ICON = (
    '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" '
    'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M9 18V5.6l10-2V16"></path><path d="M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z"></path>'
    '<path d="M19 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z"></path></svg>'
)


def _special_yt_id(url):
    m = _SPECIAL_YT_RE.search(url or "")
    return m.group(1) if m else ""


def _special_hymn_items(spec):
    """찬송 목록을 {label, video_id, url} 로 정리합니다. 문자열만 적힌 예전 형식도 받습니다."""
    out = []
    for h in spec.get("hymns") or []:
        if isinstance(h, dict):
            label = str(h.get("label") or h.get("text") or "").strip()
            url = str(h.get("url") or "").strip()
            vid = str(h.get("video_id") or "").strip() or _special_yt_id(url)
        else:
            label, url, vid = str(h or "").strip(), "", ""
        if not label:
            continue
        out.append({"label": label, "url": url or (("https://youtu.be/" + vid) if vid else ""), "video_id": vid})
    return out


def _special_hymn_players_html(items):
    """찬송가 음원 플레이어 — 새벽 말씀 배달과 같은 방식(유튜브 영상 화면은 숨기고 소리만).
    찬송이 없거나 영상 주소가 없으면 아무것도 그리지 않습니다."""
    rows = []
    for h in items:
        vid = h.get("video_id") or ""
        if not vid:
            continue
        label = _seo_escape(h["label"])
        rows.append(
            '<div class="hymn-player" data-vid="%s" data-name="%s" data-state="idle" data-ready="0">'
            '<button class="hp-play" type="button" aria-label="찬송 듣기: %s">%s</button>'
            '<div class="hp-main">'
            '<div class="hp-line"><span class="hp-name">%s</span></div>'
            '<div class="hp-bar"><i></i></div>'
            '<div class="hp-line hp-sub"><span class="hp-state">찬송 준비 중…</span><span class="hp-time"></span></div>'
            '</div></div>'
            % (vid, label, label, _SPECIAL_PLAY_ICON, label)
        )
    if not rows:
        return ""
    return (
        '<div class="hymn-deck" aria-label="찬송 듣기">'
        '<p class="hd-title">%s 찬송 듣기 <span class="hd-ch">BeecompanyCCM</span></p>%s</div>'
        % (_SPECIAL_NOTE_ICON, "".join(rows))
    )


def _special_bulletin_html(spec, mid=False):
    """순서지 버튼(그림이 있으면) 또는 준비 중 안내 — 상단과 카드 중간에 한 번씩."""
    day = spec.get("bulletin_day") or ""
    label = spec.get("bulletin_label") or "예배 순서지"
    if day and special_bulletin_images(day):
        cls = "btn primary bulletin-btn" + (" mid-bulletin" if mid else "")
        return '<a class="%s" href="/jubo/%s">📄 %s 보기</a>' % (cls, _seo_escape(day), _seo_escape(label))
    pending = spec.get("bulletin_pending") or ""
    if pending and not mid:
        return (
            '<div class="bulletin-note" role="note"><span class="bn-ic" aria-hidden="true">📄</span>'
            '<div><strong>%s 준비 중</strong><span class="bn-t">%s</span></div></div>'
            % (_seo_escape(label), _seo_escape(pending))
        )
    return ""


def _special_render(day_str, spec):
    page = _special_template()
    canonical = "%s/special/%s" % (SITE_URL, day_str)
    chips = [
        '<a class="sm-chip passage" href="%s" target="_blank" rel="noopener noreferrer" '
        'aria-label="%s — 갓피아에서 본문 전체 읽기"><span class="k">본문</span><span class="v">%s</span>'
        '<span class="gp">↗</span></a>'
        % (_seo_escape(spec["godpia"]), _seo_escape(spec["passage"]), _seo_escape(spec["passage"]))
    ]
    hymn_items = _special_hymn_items(spec)
    for hymn in hymn_items:
        chips.append(
            '<span class="sm-chip hymn"><span class="k">찬송</span><span class="v">%s</span></span>'
            % _seo_escape(hymn["label"])
        )
    points = []
    for i, p in enumerate(spec.get("points") or [], 1):
        points.append(
            '<div class="point-card"><div class="point-no">%d</div><div class="pc"><h3>%s</h3><p>%s</p></div></div>'
            % (i, _seo_escape(p["head"]), _seo_escape(p["body"]))
        )
    prayer = "".join(
        '<p><strong>%s</strong> %s</p>' % (_seo_escape(k), _seo_escape(v)) for k, v in (spec.get("prayer") or [])
    )
    series = spec.get("series") or {}
    series_html = ""
    if series.get("href"):
        series_html = (
            '<a class="series-link" href="%s"><span class="sl-k">%s</span>'
            '<span class="sl-t">%s</span><span class="sl-s">%s</span></a>'
            % (
                _seo_escape(series["href"]),
                _seo_escape(series.get("kicker", "")),
                _seo_escape(series.get("title", "")),
                _seo_escape(series.get("sub", "")),
            )
        )
    share = {"title": spec["head_title"], "text": spec["desc"], "url": canonical}
    js = json.dumps(share, ensure_ascii=False)
    js = js.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    repl = {
        "__SP_HEAD_TITLE__": _seo_escape(spec["head_title"]),
        "__SP_OG_TITLE__": _seo_escape(spec["head_title"]),
        "__SP_DESC__": _seo_escape(spec["desc"]),
        "__SP_CANONICAL__": _seo_escape(canonical),
        "__SP_SITE__": _seo_escape(SITE_URL),
        "__SP_BADGE__": _seo_escape(spec["badge"]),
        "__SP_H1__": _seo_escape(spec["h1"]),
        "__SP_DATE__": _seo_escape(spec["date"]),
        "__SP_LEDE__": _seo_escape(spec["lede"]),
        "__SP_PASSAGE__": _seo_escape(spec["passage"]),
        "__SP_SERMON_TITLE__": _seo_escape(spec["sermon_title"]),
        "__SP_WHO_SUB__": _seo_escape(spec["who_sub"]),
        "__SP_DATESTAMP__": _seo_escape(spec["datestamp"]),
        "__SP_CHIPS__": '<div class="sm-chips">%s</div>' % "".join(chips),
        "__SP_GODPIA_HINT__": "본문 장절을 누르시면 ‘갓피아 성경’에서 본문 전체를 읽으실 수 있습니다.",
        "__SP_HYMN_PLAYERS__": _special_hymn_players_html(hymn_items),
        "__SP_VERSE__": _seo_escape("“" + spec["verse"] + "”"),
        "__SP_VERSE_REF__": _seo_escape(spec["verse_ref"]),
        "__SP_INTRO__": _seo_escape(spec["intro"]),
        "__SP_POINTS__": "".join(points),
        "__SP_PRAYER__": prayer,
        "__SP_BLESSING__": _seo_escape(spec["blessing"]),
        "__SP_CLOSING__": _seo_escape(spec["closing"]),
        "__SP_SIGN__": _seo_escape(spec["sign"]),
        "__SP_BULLETIN_TOP__": _special_bulletin_html(spec, mid=False),
        "__SP_BULLETIN_MID__": _special_bulletin_html(spec, mid=True),
        "__SP_SERIES__": series_html,
        "__SP_DATA__": js,
    }
    for key, value in repl.items():
        page = page.replace(key, value)
    resp = Response(page, mimetype="text/html")
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/special/<day_str>", strict_slashes=False)
def special_page(day_str):
    """특별 절기 예배 말씀 배달 — 성탄 감사 예배(2026-12-25) · 송구영신 예배(2026-12-31)."""
    spec = SPECIAL_SERVICES.get((day_str or "").strip())
    if not spec:
        return redirect("/", code=302)
    return _special_render(day_str.strip(), spec)


def post_payload(con, r, with_comments=2, reveal=None, lang="ko"):
    comments = comment_payload(con, "post", r["id"], lang=lang)
    pray = pray_count(con, r["id"], r["pray_seed"] or 0)
    tr = cached_translate(con, [r["title"] or "", r["body"] or ""]) if lang == "en" else None
    keys = r.keys()
    out = {
        "id": r["id"],
        "board": r["board"],
        "category": r["category"] or "",
        "title": (tr[0] if tr else (r["title"] or "")),
        "body": (tr[1] if tr else r["body"]),
        "image_url": ("api/image/" + r["image_id"]) if ("image_id" in keys and r["image_id"]) else "",
        "time": r["created_at"],
        "comment_count": len(comments),
        "comments": comments[-with_comments:] if with_comments else [],
        "pray_count": pray,
        "sympathy_count": sympathy_count(con, r["id"]),
    }
    # 기도요청 공개/비공개(잠금) — 화면에 「🔒 비공개」 배지를 달기 위한 값입니다.
    # (비공개 글은 작성자·담임목사에게만 내려가므로 다른 교인 응답에는 이 글 자체가 없습니다)
    out["private"] = bool(r["is_private"]) if "is_private" in keys else False
    if r["board"] == "anon":
        guest_name = (r["guest_name"] or "") if "guest_name" in keys else ""
        if guest_name:
            out["anon"] = guest_name
        elif r["anon_no"]:
            out["anon"] = ("Anonymous %d" % r["anon_no"]) if lang == "en" else ("익명%d" % r["anon_no"])
        else:
            out["anon"] = "Anonymous" if lang == "en" else "익명"
        out["guest_name"] = guest_name
        out["name"] = ""
        out["position"] = ""
        if reveal is not None:
            out["author_name"] = reveal
    else:
        out["name"] = r["name"] or ("Member" if lang == "en" else "교인")
        out["position"] = (POSITION_EN.get(r["position"] or "", r["position"] or "") if lang == "en" else (r["position"] or ""))
    return out


def sermon_payload_for_date(con, date_str, lang="ko"):
    """그 날짜의 말씀 — 발행된 말씀이 없으면(유효하지 않은 날짜 포함) 최신 말씀으로 폴백."""
    row = published_sermon_on(con, date_str) if date_str else None
    if not row:
        row = published_sermon_row(con)
    if not row:
        return None
    return sermon_payload_row(con, row, lang=lang)


def build_public(lang="ko", date_str=""):
    con = get_db()
    u = current_user(con)
    gk = guest_key()
    # ?date=YYYY-MM-DD 로 들어오면 그 날의 말씀을 첫 화면에 보여 줍니다 (/sermon/<날짜> 주소).
    sermon = sermon_payload_for_date(con, date_str, lang=lang) if date_str else sermon_payload(con, lang=lang)
    # 토요일·주일에 이번 주 주보가 있으면 첫 화면이 「주일 예배 준비 화면」으로 바뀝니다.
    bulletin = sunday_bulletin_payload(con, u, gk, lang)

    base_q = (
        "SELECT p.*, u.name AS name, u.position AS position, u.anon_no AS anon_no"
        " FROM posts p LEFT JOIN users u ON u.id = p.author_id"
    )
    # 비공개(잠금) 기도요청은 작성자 본인과 담임목사에게만 보입니다 — 나머지 응답에서는 빠집니다.
    priv_where, priv_args = private_filter_sql(u)
    # 교인 게시판 글은 로그인한 교인에게만 내려보냅니다.
    community = []
    if u:
        community = [
            post_payload(con, r, lang=lang)
            for r in con.execute(base_q + " WHERE p.board='community' ORDER BY p.created_at DESC, p.id DESC LIMIT 30")
        ]
    anon_rows = con.execute(base_q + " WHERE p.board='anon' AND " + priv_where + " ORDER BY p.created_at DESC, p.id DESC LIMIT 30", priv_args).fetchall()
    anon = [post_payload(con, r, lang=lang) for r in anon_rows]

    def count_anon(cat=None):
        q = "SELECT COUNT(*) c FROM posts p WHERE p.board='anon' AND " + priv_where
        args = list(priv_args)
        if cat:
            q += " AND p.category=?"
            args.append(cat)
        return con.execute(q, tuple(args)).fetchone()["c"]

    return {
        "church": (CHURCH_EN if lang == "en" else CHURCH),
        "sermon": sermon,
        # 「지난 새벽 말씀 배달 보기」 드랍다운 목록 — 발행된 말씀만 최신순
        "sermon_archive": sermon_archive_payload(con, lang=lang),
        "community": community,
        "posts": community,
        "community_locked": not bool(u),
        "logged_in": bool(u),
        "anon": anon,
        "anon_counts": {
            "all": count_anon(),
            "confession": count_anon("confession"),
            "prayer": count_anon("prayer"),
        },
        "my": viewer_state(con, u, gk, sermon=sermon),
        "talent_rules": TALENT_RULES,
        # 오늘 순 방문자 — 화면 위쪽 'Today N명' 에 함께 보이는 공개 값입니다.
        "visits": {"today": today_visitors(con)},
        # 토요일에는 첫 화면이 주일 예배 준비 화면으로 바뀝니다 (이번 주 월~금 말씀 + 주일 준비 기도문).
        "saturday": saturday_payload(con, u, gk, lang, include_days=(bulletin is None)),
        "sunday_prep": sunday_prep_payload(con, u, gk, lang),
        # 주보가 있으면 「주일 예배 준비 화면」 — 본문·설교 제목·핵심 메시지·주요 소식
        "sunday_bulletin": bulletin,
        # 기간 한정 특별 예배 바로가기 (성탄 감사 예배 12/21~25 · 송구영신 예배 12/28~31, Asia/Seoul 날짜)
        # 해당 기간이 아니면 None — 화면에 아무것도 그리지 않습니다.
        "special_banner": special_banner_payload(),
    }


def saturday_payload(con, u, gk, lang="ko", with_week=None, include_days=True):
    """토요일 화면에 필요한 값 — 토요일이 아니면 active=False 만 내리고 말씀은 싣지 않습니다."""
    active = saturday_active()
    days = weekly_sermons(con, u, gk, lang) if ((active or with_week) and include_days) else []
    return {
        "active": active,
        "today": now().strftime("%Y-%m-%d"),
        "sunday": this_sunday().strftime("%Y-%m-%d"),
        "week_start": (days[0]["date"] if days else ""),
        "week_end": (days[-1]["date"] if days else ""),
        "days": days,
    }


@app.get("/api/load")
def api_load():
    con = get_db()
    record_visit(con, current_user(con))
    return jsonify(ok=True, data=build_public(request_lang(), _request_sermon_date()))


@app.get("/api/refresh")
def api_refresh():
    con = get_db()
    record_visit(con, current_user(con))
    return jsonify(ok=True, data=build_public(request_lang(), _request_sermon_date()))


def _request_sermon_date():
    """?date=YYYY-MM-DD — 날짜별 말씀 주소에서 온 요청이면 그 날짜만 받아들입니다."""
    raw = (request.args.get("date") or "").strip()
    return raw if re.match(r"^\d{4}-\d{2}-\d{2}$", raw) else ""


@app.get("/api/device")
def api_device():
    raw = request.headers.get("X-User") or ""
    if not raw:
        return jsonify(ok=True, data={"id": ""})
    digest = hashlib.sha256(("shbtc:" + raw).encode("utf-8")).hexdigest()[:16]
    return jsonify(ok=True, data={"id": digest})


@app.get("/api/me")
def api_me():
    con = get_db()
    u = current_user(con)
    if not u:
        # 비로그인 방문자에게도 401 대신 "아직 로그인하지 않음"을 알려 줍니다.
        return jsonify(
            ok=True,
            data={
                "user": None,
                "guest": True,
                "talents": {"total": 0, "week": 0, "today": 0, "history": []},
                "bookmarks": [],
                "my": viewer_state(con, None, guest_key()),
                "today": today_str(),
            },
        )
    # 매일 방문 달란트 (하루 한 번)
    award(con, u["id"], "visit", dedupe="visit:%d:%s" % (u["id"], today_str()))
    con.commit()
    # 날짜별 말씀(/sermon/<날짜>)을 보고 있으면 그 말씀의 은혜·아멘 표시를 함께 보냅니다.
    wanted = _request_sermon_date()
    my = viewer_state(con, u, "", sermon=(published_sermon_on(con, wanted) if wanted else None))
    return jsonify(
        ok=True,
        data={
            "user": user_public(u),
            "talents": talent_summary(con, u["id"]),
            "bookmarks": bookmarks_payload(con, u["id"]),
            "my": my,
            "today": today_str(),
        },
    )


# ---------------------------------------------------------------- auth routes


USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{4,20}$")


def body_json():
    return request.get_json(silent=True) or {}


@app.post("/api/auth/signup")
def api_signup():
    con = get_db()
    d_ = body_json()
    username = (d_.get("username") or "").strip()
    password = (d_.get("password") or "").strip()
    name = (d_.get("name") or "").strip()
    phone = re.sub(r"[^0-9]", "", d_.get("phone") or "")
    position = (d_.get("position") or "성도").strip()[:10]
    role = "pastor" if d_.get("role") == "pastor" else "member"

    if not USERNAME_RE.match(username):
        return jsonify(ok=False, code="bad_username", message="아이디는 영문·숫자 4~20자로 정해 주세요."), 400
    if len(password) < 6:
        return jsonify(ok=False, code="bad_password", message="비밀번호는 6자 이상으로 정해 주세요."), 400
    if not name:
        return jsonify(ok=False, code="bad_name", message="이름을 입력해 주세요."), 400
    if len(phone) < 10:
        return jsonify(ok=False, code="bad_phone", message="휴대폰 번호를 정확히 입력해 주세요."), 400
    if role == "pastor":
        if not PASTOR_CODE:
            return jsonify(
                ok=False,
                code="pastor_disabled",
                message="담임목사 가입은 서버에 인증 코드(PASTOR_SIGNUP_CODE)가 설정된 뒤에 쓸 수 있습니다.",
            ), 403
        given = (d_.get("pastor_code") or "").strip()
        if not secrets.compare_digest(given.encode("utf-8"), PASTOR_CODE.encode("utf-8")):
            return jsonify(ok=False, code="bad_code", message="담임목사 인증 코드가 맞지 않습니다."), 403
    if con.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        return jsonify(ok=False, code="taken", message="이미 사용 중인 아이디입니다."), 409

    pw_hash, salt = hash_pw(password)
    anon_no = con.execute("SELECT COALESCE(MAX(anon_no),0)+1 n FROM users").fetchone()["n"]
    cur = con.execute(
        "INSERT INTO users(username,name,position,role,phone,pw_hash,pw_salt,anon_no,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (username, name, "담임목사" if role == "pastor" else position, role, phone, pw_hash, salt, anon_no, iso()),
    )
    uid = cur.lastrowid
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)", (token, uid, iso()))
    award(con, uid, "visit", dedupe="visit:%d:%s" % (uid, today_str()))
    con.commit()
    row = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return jsonify(ok=True, data={"token": token, "user": user_public(row)})


@app.post("/api/auth/login")
def api_login():
    con = get_db()
    d_ = body_json()
    ident = (d_.get("username") or "").strip()
    password = (d_.get("password") or "").strip()
    if not ident or not password:
        return jsonify(ok=False, code="missing", message="아이디와 비밀번호를 입력해 주세요."), 400
    digits = re.sub(r"[^0-9]", "", ident)
    row = con.execute(
        "SELECT * FROM users WHERE username = ? OR (phone = ? AND phone <> '')",
        (ident, digits),
    ).fetchone()
    if not row or not check_pw(password, row["pw_hash"], row["pw_salt"]):
        return jsonify(ok=False, code="bad_credentials", message="아이디 또는 비밀번호가 맞지 않습니다."), 401
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)", (token, row["id"], iso()))
    award(con, row["id"], "visit", dedupe="visit:%d:%s" % (row["id"], today_str()))
    con.commit()
    return jsonify(ok=True, data={"token": token, "user": user_public(row)})


@app.post("/api/auth/logout")
def api_logout():
    con = get_db()
    token = client_token()
    if token:
        con.execute("DELETE FROM sessions WHERE token=?", (token,))
        con.commit()
    return jsonify(ok=True)


@app.post("/api/auth/find-id")
def api_find_id():
    con = get_db()
    d_ = body_json()
    name = (d_.get("name") or "").strip()
    digits = re.sub(r"[^0-9]", "", d_.get("phone") or "")
    rows = con.execute("SELECT username FROM users WHERE name=? AND phone=?", (name, digits)).fetchall()
    if not rows:
        return jsonify(ok=False, code="not_found", message="이름과 휴대폰 번호가 일치하는 교인을 찾지 못했습니다."), 404
    found = []
    for r in rows:
        u = r["username"]
        if len(u) <= 3:
            masked = u[0] + "*" * (len(u) - 1)
        else:
            masked = u[:2] + "*" * (len(u) - 4) + u[-2:]
        found.append(masked)
    return jsonify(ok=True, data={"usernames": found})


@app.post("/api/auth/reset-password")
def api_reset_password():
    con = get_db()
    d_ = body_json()
    username = (d_.get("username") or "").strip()
    digits = re.sub(r"[^0-9]", "", d_.get("phone") or "")
    new_password = (d_.get("new_password") or "").strip()
    if len(new_password) < 6:
        return jsonify(ok=False, code="bad_password", message="새 비밀번호는 6자 이상으로 정해 주세요."), 400
    row = con.execute("SELECT * FROM users WHERE username=? AND phone=?", (username, digits)).fetchone()
    if not row:
        return jsonify(ok=False, code="not_found", message="아이디와 휴대폰 번호가 일치하지 않습니다."), 404
    pw_hash, salt = hash_pw(new_password)
    con.execute("UPDATE users SET pw_hash=?, pw_salt=? WHERE id=?", (pw_hash, salt, row["id"]))
    con.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
    con.commit()
    return jsonify(ok=True, data={"message": "비밀번호를 새로 정했습니다. 새 비밀번호로 로그인해 주세요."})


@app.post("/api/auth/change-password")
def api_change_password():
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    d_ = body_json()
    old = (d_.get("old_password") or "").strip()
    new = (d_.get("new_password") or "").strip()
    if not check_pw(old, u["pw_hash"], u["pw_salt"]):
        return jsonify(ok=False, code="bad_old", message="지금 비밀번호가 맞지 않습니다."), 400
    if len(new) < 6:
        return jsonify(ok=False, code="bad_password", message="새 비밀번호는 6자 이상으로 정해 주세요."), 400
    pw_hash, salt = hash_pw(new)
    con.execute("UPDATE users SET pw_hash=?, pw_salt=? WHERE id=?", (pw_hash, salt, u["id"]))
    con.commit()
    return jsonify(ok=True, data={"message": "비밀번호를 바꾸었습니다."})


# ---------------------------------------------------------------- hymn search (@BeecompanyCCM)
#
# 새벽 말씀의 '찬송' 칸(예: "215장 (내 죄 속해 주신 주께)")에서 장수를 뽑아, 유튜브 전체가 아니라
# BeecompanyCCM 채널 안에서만 검색해 찬송가 영상을 골라 줍니다.
# 채널 검색 페이지(https://www.youtube.com/@BeecompanyCCM/search?query=...)의 ytInitialData 를
# 서버에서 읽어 videoRenderer 목록을 파싱합니다. 응답이 차단되면 조용히 실패를 알리고,
# 담임목사님이 링크를 직접 붙여넣을 수 있게 합니다.

HYMN_CHANNEL_HANDLE = "@BeecompanyCCM"
HYMN_CHANNEL_SEARCH_URL = "https://www.youtube.com/@BeecompanyCCM/search?query="
HYMN_CACHE = {}            # 장수 -> (만료 시각, 응답). 같은 장수를 다시 찾을 때 유튜브를 또 부르지 않습니다.
HYMN_CACHE_TTL = 6 * 3600
HYMN_CACHE_MAX = 300
HYMN_FETCH_TIMEOUT = 8
HYMN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def hymn_number(text):
    """'215장 (내 죄 속해 주신 주께)' / '찬송가 215' 에서 장수(215)를 뽑습니다. 못 찾으면 0."""
    t = (text or "").strip()
    if not t:
        return 0
    m = re.search(r"(\d{1,3})\s*장", t) or re.search(r"(?:^|[^0-9])(\d{1,3})(?:[^0-9]|$)", t)
    if not m:
        return 0
    try:
        n = int(m.group(1))
    except Exception:
        return 0
    return n if 1 <= n <= 700 else 0


def hymn_fetch(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": HYMN_UA,
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=HYMN_FETCH_TIMEOUT) as r:
        raw = r.read(4 * 1024 * 1024)
        charset = r.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, "replace")


def hymn_initial_data(html):
    for pat in (r"var ytInitialData\s*=\s*(\{.+?\});</script>", r'ytInitialData"?\]?\s*=\s*(\{.+?\});'):
        m = re.search(pat, html, re.S)
        if not m:
            continue
        try:
            return json.loads(m.group(1))
        except Exception:
            continue
    return None


def hymn_channel_videos(term):
    """채널 안 검색 결과의 videoRenderer 목록. 페이지를 읽지 못하면 None."""
    html = hymn_fetch(HYMN_CHANNEL_SEARCH_URL + urllib.parse.quote(term))
    data = hymn_initial_data(html)
    if not data:
        return None
    found = []

    def walk(node):
        if isinstance(node, dict):
            v = node.get("videoRenderer")
            if isinstance(v, dict):
                found.append(v)
            for val in node.values():
                walk(val)
        elif isinstance(node, list):
            for val in node:
                walk(val)

    walk(data)
    return found


def hymn_title(v):
    t = v.get("title") or {}
    if t.get("runs"):
        return "".join(r.get("text", "") for r in t["runs"]).strip()
    return (t.get("simpleText") or "").strip()


def hymn_byline(v):
    for key in ("longBylineText", "ownerText", "shortBylineText"):
        by = v.get(key) or {}
        runs = by.get("runs") or []
        if not runs:
            continue
        name = "".join(r.get("text", "") for r in runs).strip()
        cid = ""
        for run in runs:
            ep = (run.get("navigationEndpoint") or {}).get("browseEndpoint") or {}
            if ep.get("browseId"):
                cid = ep["browseId"]
                break
        return cid, name
    return "", ""


def hymn_rank(title, n):
    """제목에 그 장수가 들어 있는지로 점수를 냅니다. 없으면 -1."""
    t = title or ""
    if re.search(r"(?<!\d)%d\s*장" % n, t):
        score = 100
    elif re.search(r"(?<!\d)%d(?!\d)" % n, t):
        score = 40
    else:
        return -1
    if "찬송가" in t:
        score += 10
    if "[새찬송가]" in t:
        score += 5
    low = t.lower()
    if "반주" in t or "mr" in low or "inst" in low:
        score -= 40          # 반주(MR)보다 부른 찬송을 먼저 고릅니다.
    return score


def hymn_search(n, hint):
    """채널 안에서 n장 찬송 영상을 찾습니다. (결과, 차단 여부) 를 돌려줍니다."""
    queries = ["새찬송가 %d장" % n]
    if hint:
        queries.append("새찬송가 %d장 %s" % (n, hint))
    queries.append("%d장" % n)
    best = None
    blocked = False
    for term in queries:
        try:
            vids = hymn_channel_videos(term)
        except Exception as exc:                       # HTTP 오류·시간 초과·봇 차단
            app.logger.warning("hymn search failed (%s): %s", term, exc)
            blocked = True
            continue
        if vids is None:
            blocked = True
            continue
        for v in vids:
            title = hymn_title(v)
            score = hymn_rank(title, n)
            if score < 0:
                continue
            cid, name = hymn_byline(v)
            if name and not ("beecompany" in name.lower() or "비컴퍼니" in name):
                continue                                # 다른 채널 영상은 쓰지 않습니다.
            vid = v.get("videoId") or ""
            if not vid:
                continue
            if best is None or score > best["score"]:
                best = {"score": score, "video_id": vid, "title": title, "query": term}
        if best and best["score"] >= 100:
            break
    return best, blocked


@app.get("/api/hymn/search")
def api_hymn_search():
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify(ok=False, code="bad_query", message="찬송 칸에 장수를 적어 주세요. (예: 215장)"), 400
    n = hymn_number(q)
    if not n:
        return jsonify(
            ok=False,
            code="no_number",
            message="찬송 장수를 알 수 없습니다. '215장'처럼 숫자와 '장'을 함께 적어 주세요.",
        )

    cached = HYMN_CACHE.get(n)
    if cached and cached[0] > time.time():
        return jsonify(**cached[1])

    hint = re.sub(r"\d{1,3}\s*장", " ", q)
    hint = re.sub(r"[^0-9A-Za-z가-힣 ]", " ", hint)
    hint = re.sub(r"\s+", " ", hint).strip()[:30]

    best, blocked = hymn_search(n, hint)
    if best:
        info = {
            "url": "https://youtu.be/" + best["video_id"],
            "video_id": best["video_id"],
            "title": best["title"],
            "number": n,
            "channel": HYMN_CHANNEL_HANDLE,
            "query": best["query"],
        }
        resp = dict(info, ok=True, data=info)
        if len(HYMN_CACHE) > HYMN_CACHE_MAX:
            HYMN_CACHE.clear()
        HYMN_CACHE[n] = (time.time() + HYMN_CACHE_TTL, resp)
        return jsonify(**resp)

    if blocked:
        return jsonify(
            ok=False,
            code="blocked",
            message="유튜브가 서버의 채널 검색을 잠시 막고 있습니다. 찬송가 유튜브 링크를 직접 붙여넣어 주세요.",
        )
    return jsonify(
        ok=False,
        code="not_found",
        message="%d장 찬송가를 BeecompanyCCM 채널에서 찾지 못했습니다. 유튜브 링크를 직접 붙여넣어 주세요." % n,
    )


# ---------------------------------------------------------------- sermon routes


@app.post("/api/sermon")
def api_post_sermon():
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    if u["role"] != "pastor":
        return jsonify(ok=False, code="forbidden", message="담임목사님만 말씀을 등록할 수 있습니다."), 403
    d_ = body_json()
    # 새 구조(5개 영역). 예전 클라이언트가 보내는 reference 도 passage 로 받아 줍니다.
    passage = (d_.get("passage") or d_.get("reference") or "").strip()[:120]
    hymn = (d_.get("hymn") or "").strip()[:120]
    hymn_url = (d_.get("hymn_url") or "").strip()[:300]
    verse = (d_.get("verse") or "").strip()[:300]
    intro_text = (d_.get("intro_text") or "").strip()[:4000]
    message = (d_.get("message") or "").strip()[:8000]
    prayer_text = (d_.get("prayer_text") or "").strip()[:4000]
    closing_text = (d_.get("closing_text") or "").strip()[:2000]
    date = (d_.get("date") or today_str()).strip()
    publish_time = (d_.get("publish_time") or "06:00").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        return jsonify(ok=False, code="bad_date", message="발행 날짜 형식을 확인해 주세요."), 400
    if not re.match(r"^\d{2}:\d{2}$", publish_time):
        return jsonify(ok=False, code="bad_time", message="발행 시간 형식을 확인해 주세요."), 400
    if not (passage or verse or message):
        return jsonify(ok=False, code="bad_content", message="본문이나 묵상 글을 적어 주세요."), 400
    # 말씀 묵상 카드(3:4) 이미지 — 값이 오면 그 이미지로 바꾸고, 빈 문자열이면 카드를 뺍니다.
    # (보내지 않으면 지금 붙어 있는 카드를 그대로 둡니다.)
    set_card = "card_image_id" in d_
    card_image_id = (str(d_.get("card_image_id") or "")).strip()[:32]
    if set_card and card_image_id:
        if not re.match(r"^[a-f0-9]{8,32}$", card_image_id) or not con.execute(
            "SELECT 1 FROM images WHERE id=?", (card_image_id,)
        ).fetchone():
            return jsonify(ok=False, code="bad_image", message="카드 이미지를 다시 올려 주세요."), 400
    publish_at = f"{date}T{publish_time}"
    row = con.execute("SELECT id FROM sermons WHERE date=?", (date,)).fetchone()
    if row:
        con.execute(
            "UPDATE sermons SET reference=?, passage=?, hymn=?, hymn_url=?, verse=?, intro_text=?, message=?,"
            " prayer_text=?, closing_text=?, publish_at=?, author_id=? WHERE id=?",
            (passage, passage, hymn, hymn_url, verse, intro_text, message, prayer_text, closing_text, publish_at, u["id"], row["id"]),
        )
        if set_card:
            con.execute("UPDATE sermons SET card_image_id=? WHERE id=?", (card_image_id or None, row["id"]))
    else:
        con.execute(
            "INSERT INTO sermons(date,reference,passage,hymn,hymn_url,verse,intro_text,message,prayer_text,closing_text,"
            " publish_at,author_id,created_at,card_image_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (date, passage, passage, hymn, hymn_url, verse, intro_text, message, prayer_text, closing_text,
             publish_at, u["id"], iso(), card_image_id or None),
        )
    con.commit()
    # 영어(EN) 화면이 바로 열리도록 번역을 미리 만들어 둡니다. (실패해도 저장은 그대로)
    if (os.environ.get("TRANS_WARM", "1") or "1").strip() != "0":
        row2 = con.execute("SELECT * FROM sermons WHERE date=?", (date,)).fetchone()
        if row2:
            warm_sermon_en(con, row2)
    is_scheduled = publish_at > now_kst_str() or date > today_str()
    msg_txt = f"{date} {publish_time}에 발행되도록 예약했습니다." if is_scheduled else "오늘의 새벽 말씀을 등록했습니다."
    return jsonify(ok=True, data={"message": msg_txt, "scheduled": is_scheduled})


@app.get("/api/sermon/schedule")
def api_sermon_schedule():
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    if u["role"] != "pastor":
        return jsonify(ok=False, code="forbidden", message="담임목사님만 예약 목록을 볼 수 있습니다."), 403
    cur_kst = now_kst_str()
    today = today_str()
    rows = con.execute(
        "SELECT id, date, publish_at, reference, passage, hymn, hymn_url, verse, intro_text, message, prayer_text, closing_text,"
        " card_image_id FROM sermons ORDER BY date DESC LIMIT 90"
    ).fetchall()
    items = []
    for r in rows:
        pat = r["publish_at"] or f"{r['date']}T06:00"
        ptime = pat.split("T")[1][:5] if "T" in pat else "06:00"
        published = (not r["publish_at"] or r["publish_at"] <= cur_kst) and r["date"] <= today
        items.append({
            "id": r["id"],
            "date": r["date"],
            "publish_time": ptime,
            "publish_at": pat,
            "published": published,
            "reference": r["reference"] or r["passage"] or "",
            "passage": r["passage"] or r["reference"] or "",
            "hymn": r["hymn"] or "",
            "hymn_url": r["hymn_url"] or "",
            "verse": r["verse"] or "",
            "intro_text": r["intro_text"] or "",
            "message": r["message"] or "",
            "prayer_text": r["prayer_text"] or "",
            "closing_text": r["closing_text"] or "",
            "card_image_id": r["card_image_id"] or "",
            "card_image_url": sermon_card_url(r),
        })
    return jsonify(ok=True, data={"items": items})


@app.post("/api/sermon/image")
def api_sermon_image():
    """말씀 묵상 카드(3:4) 이미지 올리기 — 담임목사만. 화면에서 3:4 로 줄여 보냅니다."""
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    if u["role"] != "pastor":
        return jsonify(ok=False, code="forbidden", message="담임목사님만 카드 이미지를 올릴 수 있습니다."), 403
    d_ = body_json()
    img_data = (d_.get("image_data") or d_.get("data") or "").strip()
    m = re.match(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)$", img_data)
    if not m:
        return jsonify(ok=False, code="bad_image", message="지원하지 않는 이미지 형식입니다."), 400
    import base64
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except Exception:
        return jsonify(ok=False, code="bad_image", message="이미지를 읽을 수 없습니다."), 400
    if len(raw) > 400 * 1024:
        return jsonify(ok=False, code="image_too_large", message="이미지가 너무 큽니다. 조금 더 줄여 다시 올려 주세요."), 400
    img_id = secrets.token_hex(8)
    con.execute(
        "INSERT INTO images(id,mime,data,created_at) VALUES(?,?,?,?)",
        (img_id, m.group(1), raw, iso()),
    )
    con.commit()
    return jsonify(ok=True, data={"id": img_id, "url": asset_url("api/image/" + img_id)})


@app.post("/api/sermon/delete")
def api_sermon_delete():
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    if u["role"] != "pastor":
        return jsonify(ok=False, code="forbidden", message="담임목사님만 말씀을 삭제할 수 있습니다."), 403
    d_ = body_json()
    sid = d_.get("id")
    if not sid:
        return jsonify(ok=False, code="bad_id", message="삭제할 말씀을 선택해 주세요."), 400
    con.execute("DELETE FROM reactions WHERE sermon_id=?", (sid,))
    con.execute("DELETE FROM comments WHERE target='sermon' AND target_id=?", (sid,))
    con.execute("DELETE FROM sermons WHERE id=?", (sid,))
    con.commit()
    return jsonify(ok=True, data={"deleted": True})


@app.post("/api/sermon/react")
def api_react():
    con = get_db()
    u = current_user(con)
    d_ = body_json()
    kind = d_.get("kind")
    if kind not in ("grace", "amen"):
        return jsonify(ok=False, code="bad_kind", message="반응을 선택해 주세요."), 400
    # 토요일 슬라이드처럼 오늘 말씀이 아닌 말씀에도 반응할 수 있도록 sermon_id 를 받습니다.
    s = sermon_for_action(con, d_.get("sermon_id"))
    if not s:
        return jsonify(ok=False, code="no_sermon", message="말씀을 찾지 못했습니다."), 404
    if u:
        row = con.execute(
            "SELECT 1 FROM reactions WHERE sermon_id=? AND user_id=? AND kind=?", (s["id"], u["id"], kind)
        ).fetchone()
        if row:
            con.execute("DELETE FROM reactions WHERE sermon_id=? AND user_id=? AND kind=?", (s["id"], u["id"], kind))
            on = False
            gained = 0
        else:
            con.execute(
                "INSERT INTO reactions(sermon_id,user_id,kind,created_at) VALUES(?,?,?,?)", (s["id"], u["id"], kind, iso())
            )
            on = True
            gained = award(con, u["id"], "medit", dedupe="medit:%d:%d" % (u["id"], s["id"]))
        con.commit()
        return jsonify(ok=True, data={"on": on, "award": gained})

    # 비로그인 방문자: 브라우저마다 하나인 guest 키로 중복을 막습니다. 달란트는 없습니다.
    gk = guest_key(create=True)
    if not gk:
        return jsonify(ok=False, code="no_guest_key", message="이 브라우저에서 반응을 남길 수 없습니다."), 400
    row = con.execute(
        "SELECT 1 FROM guest_reactions WHERE sermon_id=? AND guest_key=? AND kind=?", (s["id"], gk, kind)
    ).fetchone()
    if row:
        con.execute(
            "DELETE FROM guest_reactions WHERE sermon_id=? AND guest_key=? AND kind=?", (s["id"], gk, kind)
        )
        on = False
    else:
        con.execute(
            "INSERT INTO guest_reactions(sermon_id,guest_key,kind,created_at) VALUES(?,?,?,?)",
            (s["id"], gk, kind, iso()),
        )
        on = True
    con.commit()
    return jsonify(ok=True, data={"on": on, "award": 0})


@app.post("/api/sermon/comment")
def api_sermon_comment():
    con = get_db()
    u = current_user(con)
    d_ = body_json()
    body = (d_.get("body") or "").strip()[:500]
    name = (d_.get("name") or "").strip()[:20]
    if not body:
        return jsonify(ok=False, code="empty", message="묵상 나눔을 적어 주세요."), 400
    s = sermon_for_action(con, d_.get("sermon_id"))
    if not s:
        return jsonify(ok=False, code="no_sermon", message="말씀을 찾지 못했습니다."), 404
    if u:
        is_pastor = 1 if u["role"] == "pastor" else 0
        con.execute(
            "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
            ("sermon", s["id"], u["id"], body, is_pastor, iso()),
        )
        gained = award(con, u["id"], "comment", cap_per_day=5)
        con.commit()
        return jsonify(ok=True, data={"award": gained})

    # 비로그인 방문자: 이름은 선택 사항이고 비우면 '익명'으로 보입니다.
    gk = guest_key(create=True)
    if gk and guest_recent(con, "comments", gk) >= 30:
        return jsonify(ok=False, code="too_many", message="잠시 뒤에 다시 남겨 주세요."), 429
    con.execute(
        "INSERT INTO comments(target,target_id,author_id,guest_name,guest_key,body,is_pastor,created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        ("sermon", s["id"], None, name, gk, body, 0, iso()),
    )
    con.commit()
    return jsonify(ok=True, data={"award": 0})


@app.post("/api/sunday-prayer")
def api_sunday_prayer():
    """주일을 준비하는 기도문 남기기 — 비로그인 방문자도 이름(선택)·익명으로 남길 수 있습니다."""
    con = get_db()
    u = current_user(con)
    d_ = body_json()
    body = (d_.get("body") or "").strip()[:500]
    name = (d_.get("name") or "").strip()[:20]
    if not body:
        return jsonify(ok=False, code="empty", message="기도문을 적어 주세요."), 400
    # 화면에 보이던 주일(sunday_date)을 그대로 저장합니다. 토요일 밤이 지나 주일이 되어도 같은 주일에 남습니다.
    sunday_date = normalize_sunday_date(d_.get("sunday_date")) or this_sunday().strftime("%Y-%m-%d")
    gk = "" if u else guest_key(create=True)
    if not u and gk and guest_recent(con, "sunday_prayers", gk) >= 10:
        return jsonify(ok=False, code="too_many", message="잠시 뒤에 다시 남겨 주세요."), 429
    con.execute(
        "INSERT INTO sunday_prayers(author_id,guest_name,guest_key,body,created_at,sunday_date) VALUES(?,?,?,?,?,?)",
        (u["id"] if u else None, name, gk, body, iso(), sunday_date),
    )
    gained = 0
    if u:
        gained = award(con, u["id"], "comment", cap_per_day=5)
    con.commit()
    return jsonify(ok=True, data={"award": gained})


@app.post("/api/sunday-prayer/amen")
def api_sunday_prayer_amen():
    """기도문에 "아멘 / 함께 기도해요" 를 누르거나 취소합니다 (사람마다 한 번)."""
    con = get_db()
    u = current_user(con)
    d_ = body_json()
    try:
        pid = int(d_.get("id") or 0)
    except (TypeError, ValueError):
        pid = 0
    if not pid:
        return jsonify(ok=False, code="bad_id", message="기도문을 선택해 주세요."), 400
    if not con.execute("SELECT 1 FROM sunday_prayers WHERE id=?", (pid,)).fetchone():
        return jsonify(ok=False, code="not_found", message="기도문을 찾지 못했습니다."), 404
    actor = actor_ref(u)
    if not actor:
        return jsonify(ok=False, code="no_actor", message="이 브라우저에서 반응을 남길 수 없습니다."), 400
    row = con.execute("SELECT 1 FROM sunday_prayer_amens WHERE prayer_id=? AND actor=?", (pid, actor)).fetchone()
    if row:
        con.execute("DELETE FROM sunday_prayer_amens WHERE prayer_id=? AND actor=?", (pid, actor))
        on = False
    else:
        con.execute(
            "INSERT INTO sunday_prayer_amens(prayer_id,actor,created_at) VALUES(?,?,?)",
            (pid, actor, iso()),
        )
        on = True
    con.commit()
    count = con.execute("SELECT COUNT(*) c FROM sunday_prayer_amens WHERE prayer_id=?", (pid,)).fetchone()["c"]
    return jsonify(ok=True, data={"on": on, "amen": count})


@app.post("/api/sunday-prayer/delete")
def api_sunday_prayer_delete():
    """주일 준비 기도문 지우기 — 담임목사만 (기도문 · 아멘 반응 함께 지웁니다)."""
    con = get_db()
    u = current_user(con)
    if not u:
        return jsonify(ok=False, code="unauthorized", message="로그인이 필요합니다."), 401
    if u["role"] != "pastor":
        return jsonify(ok=False, code="forbidden", message="담임목사님만 기도문을 지울 수 있습니다."), 403
    d_ = body_json()
    try:
        pid = int(d_.get("id") or 0)
    except (TypeError, ValueError):
        pid = 0
    if not pid:
        return jsonify(ok=False, code="bad_id", message="지울 기도문을 선택해 주세요."), 400
    con.execute("DELETE FROM sunday_prayer_amens WHERE prayer_id=?", (pid,))
    con.execute("DELETE FROM sunday_prayers WHERE id=?", (pid,))
    con.commit()
    return jsonify(ok=True, data={"deleted": True})


@app.post("/api/sermon/share")
def api_sermon_share():
    con = get_db()
    u = current_user(con)
    if not u:
        return jsonify(ok=True, data={"award": 0})
    gained = award(con, u["id"], "share", dedupe="share:%d:%s" % (u["id"], today_str()))
    con.commit()
    return jsonify(ok=True, data={"award": gained})


@app.post("/api/invite")
def api_invite():
    con = get_db()
    u = current_user(con)
    if not u:
        return jsonify(ok=True, data={"award": 0})
    gained = award(con, u["id"], "invite", dedupe="invite:%d:%s" % (u["id"], today_str()))
    con.commit()
    return jsonify(ok=True, data={"award": gained})


# ---------------------------------------------------------------- board routes


@app.get("/api/image/<img_id>")
def api_get_image(img_id):
    if not re.match(r"^[a-f0-9]{8,32}$", img_id):
        return jsonify(ok=False, code="bad_id"), 400
    con = get_db()
    row = con.execute("SELECT mime, data FROM images WHERE id=?", (img_id,)).fetchone()
    if not row:
        return jsonify(ok=False, code="not_found"), 404
    return app.response_class(
        row["data"],
        mimetype=row["mime"],
        headers={"Cache-Control": "public, max-age=31536000"},
    )


@app.post("/api/board/post")
def api_board_post():
    con = get_db()
    u = current_user(con)
    d_ = body_json()
    board = d_.get("board")
    if board not in ("community", "anon"):
        return jsonify(ok=False, code="bad_board", message="게시판을 선택해 주세요."), 400
    # 교인 게시판은 로그인한 교인만 읽고 쓸 수 있습니다. (기도요청·질문있어요는 비로그인도 가능)
    if board == "community" and not u:
        return jsonify(ok=False, code="unauthorized", message="교인 게시판은 로그인 후 이용할 수 있습니다."), 401
    category = d_.get("category") if board == "anon" else ""
    if board == "anon" and category not in ("confession", "prayer"):
        category = "confession"
    title = (d_.get("title") or "").strip()[:80]
    body = (d_.get("body") or "").strip()[:2000]
    name = (d_.get("name") or "").strip()[:20]
    # 공개(0) / 비공개(1). 비공개는 로그인한 교인만 — 비공개 글은 작성자와 담임목사만 읽습니다.
    want_private = bool(d_.get("private")) and board == "anon"
    if want_private and not u:
        return jsonify(ok=False, code="unauthorized", message="비공개 기도요청은 로그인 후에 올릴 수 있습니다."), 401
    if board == "community" and not title:
        return jsonify(ok=False, code="bad_title", message="글 제목을 적어 주세요."), 400
    if not body:
        return jsonify(ok=False, code="empty", message="내용을 적어 주세요."), 400

    gk = "" if u else guest_key(create=True)
    if not u and gk and guest_recent(con, "posts", gk) >= 10:
        return jsonify(ok=False, code="too_many", message="잠시 뒤에 다시 올려 주세요."), 429

    image_id = ""
    img_data = (d_.get("image_data") or "").strip()
    if img_data and u:
        m = re.match(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)$", img_data)
        if not m:
            return jsonify(ok=False, code="bad_image", message="지원하지 않는 이미지 형식입니다."), 400
        import base64
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except Exception:
            return jsonify(ok=False, code="bad_image", message="이미지를 읽을 수 없습니다."), 400
        if len(raw) > 150 * 1024:
            return jsonify(ok=False, code="image_too_large", message="이미지 크기가 너무 큽니다."), 400
        image_id = secrets.token_hex(8)
        con.execute(
            "INSERT INTO images(id,mime,data,created_at) VALUES(?,?,?,?)",
            (image_id, m.group(1), raw, iso()),
        )

    cur = con.execute(
        "INSERT INTO posts(board,category,author_id,guest_name,guest_key,title,body,image_id,is_private,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (board, category, u["id"] if u else None, "" if u else name, gk, title, body, image_id,
         1 if want_private else 0, iso()),
    )
    gained = award(con, u["id"], "post", cap_per_day=3) if u else 0
    con.commit()
    return jsonify(ok=True, data={"id": cur.lastrowid, "award": gained, "guest": not bool(u)})


@app.post("/api/board/comment")
def api_board_comment():
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    d_ = body_json()
    try:
        post_id = int(d_.get("post_id"))
    except Exception:
        return jsonify(ok=False, code="bad_post", message="글을 찾지 못했습니다."), 400
    body = (d_.get("body") or "").strip()[:500]
    if not body:
        return jsonify(ok=False, code="empty", message="댓글을 적어 주세요."), 400
    target = con.execute("SELECT id, author_id, is_private FROM posts WHERE id=?", (post_id,)).fetchone()
    # 비공개(잠금) 기도요청은 작성자와 담임목사만 댓글을 남길 수 있습니다 (다른 사람에게는 없는 글로 답합니다).
    if not target or not can_see_post(u, target):
        return jsonify(ok=False, code="bad_post", message="글을 찾지 못했습니다."), 404
    is_pastor_flag = 1 if is_pastor(u) else 0
    con.execute(
        "INSERT INTO comments(target,target_id,author_id,body,is_pastor,created_at) VALUES(?,?,?,?,?,?)",
        ("post", post_id, u["id"], body, is_pastor_flag, iso()),
    )
    gained = award(con, u["id"], "comment", cap_per_day=5)
    con.commit()
    return jsonify(ok=True, data={"award": gained})


@app.post("/api/board/pray")
@app.post("/api/board/react")
def api_board_react():
    """기도할게요(kind=pray) · 공감이 돼요(kind=sympathy) 반응. 로그인 없이도 누를 수 있습니다."""
    con = get_db()
    u = current_user(con)
    d_ = body_json()
    kind = (d_.get("kind") or "pray").strip()
    if kind not in ("pray", "sympathy"):
        return jsonify(ok=False, code="bad_kind", message="반응을 선택해 주세요."), 400
    try:
        post_id = int(d_.get("post_id"))
    except Exception:
        return jsonify(ok=False, code="bad_post", message="글을 찾지 못했습니다."), 400
    target = con.execute("SELECT id, author_id, is_private FROM posts WHERE id=?", (post_id,)).fetchone()
    # 비공개(잠금) 기도요청은 작성자와 담임목사만 반응할 수 있습니다.
    if not target or not can_see_post(u, target):
        return jsonify(ok=False, code="bad_post", message="글을 찾지 못했습니다."), 404

    if kind == "pray" and u:
        # 로그인한 교인의 '기도할게요'는 기존 prayers 표를 그대로 썩니다.
        row = con.execute("SELECT 1 FROM prayers WHERE post_id=? AND user_id=?", (post_id, u["id"])).fetchone()
        if row:
            con.execute("DELETE FROM prayers WHERE post_id=? AND user_id=?", (post_id, u["id"]))
            on = False
        else:
            con.execute("INSERT INTO prayers(post_id,user_id,created_at) VALUES(?,?,?)", (post_id, u["id"], iso()))
            on = True
        con.commit()
        return jsonify(ok=True, data={"on": on, "kind": kind})

    actor = actor_ref(u)
    if not actor:
        return jsonify(ok=False, code="no_guest_key", message="이 브라우저에서 반응을 남길 수 없습니다."), 400
    row = con.execute(
        "SELECT 1 FROM post_reacts WHERE post_id=? AND actor=? AND kind=?", (post_id, actor, kind)
    ).fetchone()
    if row:
        con.execute("DELETE FROM post_reacts WHERE post_id=? AND actor=? AND kind=?", (post_id, actor, kind))
        on = False
    else:
        con.execute(
            "INSERT INTO post_reacts(post_id,actor,kind,created_at) VALUES(?,?,?,?)", (post_id, actor, kind, iso())
        )
        on = True
    con.commit()
    return jsonify(ok=True, data={"on": on, "kind": kind})


@app.post("/api/board/delete")
def api_board_delete():
    """기도요청 · 질문있어요 글 삭제 — 담임목사님만. 글에 달린 댓글·반응도 함께 지웁니다."""
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    if not is_pastor(u):
        return jsonify(ok=False, code="forbidden", message="담임목사님만 글을 삭제할 수 있습니다."), 403
    d_ = body_json()
    try:
        pid = int(d_.get("post_id"))
    except Exception:
        return jsonify(ok=False, code="bad_post", message="글을 찾지 못했습니다."), 400
    if not con.execute("SELECT 1 FROM posts WHERE id=?", (pid,)).fetchone():
        return jsonify(ok=False, code="not_found", message="글을 찾지 못했습니다."), 404
    con.execute("DELETE FROM comments WHERE target='post' AND target_id=?", (pid,))
    con.execute("DELETE FROM prayers WHERE post_id=?", (pid,))
    con.execute("DELETE FROM post_reacts WHERE post_id=?", (pid,))
    con.execute("DELETE FROM posts WHERE id=?", (pid,))
    con.commit()
    return jsonify(ok=True, data={"id": pid})


@app.get("/api/post")
def api_post_detail():
    con = get_db()
    try:
        pid = int(request.args.get("id", "0"))
    except Exception:
        return jsonify(ok=False, code="bad_post", message="글을 찾지 못했습니다."), 400
    r = con.execute(
        "SELECT p.*, u.name AS name, u.position AS position, u.anon_no AS anon_no"
        " FROM posts p LEFT JOIN users u ON u.id = p.author_id WHERE p.id=?",
        (pid,),
    ).fetchone()
    if not r:
        return jsonify(ok=False, code="not_found", message="글을 찾지 못했습니다."), 404
    u = current_user(con)
    # 교인 게시판 글은 로그인한 교인만 읽을 수 있습니다.
    if r["board"] == "community" and not u:
        return jsonify(ok=False, code="unauthorized", message="교인 게시판은 로그인 후 볼 수 있습니다."), 401
    # 비공개(잠금) 기도요청은 작성자와 담임목사에게만 — 다른 사람에게는 "없는 글"로 답해 존재도 숨깁니다.
    if not can_see_post(u, r):
        return jsonify(ok=False, code="not_found", message="글을 찾지 못했습니다."), 404
    reveal = None
    if is_pastor(u):
        reveal = r["name"] or ""
    data = post_payload(con, r, with_comments=0, reveal=reveal, lang=request_lang())
    data["comments"] = comment_payload(con, "post", pid, lang=request_lang())
    mine = viewer_state(con, u, guest_key())
    data["prayed"] = pid in mine["prayed"]
    data["sympathy"] = pid in mine["sympathy"]
    return jsonify(ok=True, data=data)


@app.get("/api/talents")
def api_talents():
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    return jsonify(ok=True, data=talent_summary(con, u["id"]))


# ---------------------------------------------------------------- 와닿는 말씀 저장 API


@app.get("/api/bookmarks")
def api_bookmarks():
    """내가 저장한 말씀 — 날짜 최근 것부터."""
    con = get_db()
    u, err = require_user(con)
    if err:
        return err
    return jsonify(ok=True, data={"items": bookmarks_payload(con, u["id"])})


@app.post("/api/sermon/bookmark")
def api_sermon_bookmark():
    """「와닿는 말씀 저장」 켜기/끄기.

    body: {sermon_id 또는 date, on: true/false} — on 을 빼면 지금 상태를 뒤집습니다.
    저장할 때는 그 순간의 날짜·제목·본문·핵심 구절을 함께 담아 둡니다.
    """
    con = get_db()
    u = current_user(con)
    if not u:
        return jsonify(ok=False, code="unauthorized", message="로그인하시면 와닿는 말씀을 저장할 수 있습니다."), 401
    d_ = body_json()
    date_str = (d_.get("date") or "").strip()
    row = sermon_for_action(con, d_.get("sermon_id"))
    if row is None and re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        row = published_sermon_on(con, date_str)
    if row is None and date_str:
        # 예약 발행 전이거나 오래된 글이어도 저장된 글이면 그 내용으로 되살릴 수 있게
        row = con.execute(
            "SELECT s.*, u.name AS author_name, u.position AS author_position"
            " FROM sermons s LEFT JOIN users u ON u.id = s.author_id WHERE s.date=? ORDER BY s.id DESC LIMIT 1",
            (date_str,),
        ).fetchone()
    if row is None:
        return jsonify(ok=False, code="not_found", message="말씀을 찾지 못했습니다."), 404

    existing = con.execute(
        "SELECT id FROM sermon_bookmarks WHERE user_id=? AND sermon_id=?", (u["id"], row["id"])
    ).fetchone()
    on = d_.get("on")
    want = (not existing) if on is None else bool(on)
    if want and not existing:
        con.execute(
            "INSERT INTO sermon_bookmarks(user_id,sermon_id,sermon_date,title,passage,verse,body,created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                u["id"],
                row["id"],
                row["date"],
                sermon_title_of(row),
                sermon_field(row, "passage") or (row["reference"] or ""),
                row["verse"] or "",
                (row["message"] or "")[:6000],
                iso(),
            ),
        )
        con.commit()
    elif not want and existing:
        con.execute("DELETE FROM sermon_bookmarks WHERE user_id=? AND sermon_id=?", (u["id"], row["id"]))
        con.commit()
    return jsonify(ok=True, data={
        "on": bool(want),
        "sermon_id": row["id"],
        "date": row["date"],
        "count": bookmark_count(con, u["id"]),
    })


@app.get("/api/church")
def api_church():
    return jsonify(ok=True, data=CHURCH)


@app.get("/api/admin/stats")
def api_admin_stats():
    """방문 통계 — 담임목사(role == 'pastor')만. 비로그인 401, 일반 교인 403."""
    con = get_db()
    u = current_user(con)
    if not u:
        return jsonify(ok=False, code="unauthorized", message="로그인이 필요합니다."), 401
    if u["role"] != "pastor":
        return jsonify(ok=False, code="forbidden", message="담임목사님만 방문 통계를 볼 수 있습니다."), 403
    return jsonify(ok=True, data=visit_stats(con))


# ---------------------------------------------------------------- 주일 주보 (담임목사 전용)


def _bulletin_pastor(con, what="주일 주보"):
    """담임목사만 — 비로그인 401, 일반 교인 403."""
    u = current_user(con)
    if not u:
        return None, (jsonify(ok=False, code="unauthorized", message="로그인이 필요합니다."), 401)
    if u["role"] != "pastor":
        return None, (jsonify(ok=False, code="forbidden", message="담임목사님만 %s를 다룰 수 있습니다." % what), 403)
    return u, None


def _admin_bulletin_payload(con, sunday_date, lang="ko"):
    row = con.execute("SELECT * FROM sunday_bulletins WHERE sunday_date=?", (sunday_date,)).fetchone()
    if not row:
        return None
    return sunday_bulletin_row_payload(con, row, lang=lang, include_days=False)


@app.get("/api/admin/sunday-bulletin")
def api_sunday_bulletin_list():
    """저장된 주보 목록 (담임목사 전용) — 가장 최근 주일부터."""
    con = get_db()
    u, err = _bulletin_pastor(con)
    if err:
        return err
    rows = con.execute("SELECT * FROM sunday_bulletins ORDER BY sunday_date DESC LIMIT 12").fetchall()
    return jsonify(ok=True, data={"bulletins": [sunday_bulletin_row_payload(con, r, include_days=False) for r in rows]})


@app.post("/api/admin/sunday-bulletin/sync")
def api_sunday_bulletin_sync():
    """스마트처치에서 주일 주보를 지금 가져와 저장합니다 — 담임목사만.

    body(선택): {"sunday_date": "YYYY-MM-DD"} — 비우면 가장 최근 주보를 가져옵니다.
    """
    con = get_db()
    u, err = _bulletin_pastor(con)
    if err:
        return err
    d_ = body_json()
    target = (d_.get("sunday_date") or d_.get("target_sunday") or "").strip()
    if target and not re.match(r"^\d{4}-\d{2}-\d{2}$", target):
        return jsonify(ok=False, code="bad_date", message="날짜는 YYYY-MM-DD 형식으로 보내 주세요."), 400
    try:
        data = fetch_sunday_bulletin(target or None)
    except Exception as exc:
        app.logger.warning("smartchurch bulletin fetch failed: %s", exc)
        return jsonify(
            ok=False,
            code="fetch_failed",
            message="스마트처치 주보를 가져오지 못했습니다. 잠시 뒤 다시 시도해 주세요.",
        ), 502
    if not data:
        msg = (
            "%s 주일 주보를 스마트처치에서 찾지 못했습니다." % target
            if target
            else "스마트처치에 아직 주일 주보가 올라오지 않았습니다."
        )
        return jsonify(ok=False, code="not_found", message=msg), 404
    save_sunday_bulletin(con, data)
    return jsonify(ok=True, data={
        "bulletin": _admin_bulletin_payload(con, data["sunday_date"], request_lang()),
        "matched": (target == data["sunday_date"]) if target else True,
        "saved": True,
    })


@app.post("/api/admin/sunday-bulletin")
def api_sunday_bulletin_save():
    """주보 수동 저장·수정 — 담임목사만. 보내지 않은 칸은 저장된 값을 그대로 둡니다."""
    con = get_db()
    u, err = _bulletin_pastor(con)
    if err:
        return err
    d_ = body_json()
    sunday = (d_.get("sunday_date") or d_.get("date") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", sunday):
        return jsonify(ok=False, code="bad_date", message="주일 날짜(YYYY-MM-DD)를 보내 주세요."), 400
    old = con.execute("SELECT * FROM sunday_bulletins WHERE sunday_date=?", (sunday,)).fetchone()

    def pick(key, default="", limit=4000):
        if d_.get(key) is None:
            return (old[key] if old else default)
        return str(d_.get(key))[:limit]

    news = d_.get("news")
    if isinstance(news, list):
        news_list = news
    else:
        try:
            news_list = json.loads((old["news_json"] if old else "[]") or "[]")
        except (ValueError, TypeError):
            news_list = []
    data = {
        "sunday_date": sunday,
        "title": pick("title", "", 200),
        "passage": pick("passage", "", 200),
        "sermon_title": pick("sermon_title", "", 300),
        "preacher": pick("preacher", "", 100),
        "key_message": pick("key_message", "", 4000),
        "news": news_list,
        "source_url": pick("source_url", "", 500),
        "worship_time": pick("worship_time", BULLETIN_DEFAULT_TIME, 60),
        "worship_place": pick("worship_place", BULLETIN_DEFAULT_PLACE, 80),
    }
    save_sunday_bulletin(con, data)
    return jsonify(ok=True, data={"bulletin": _admin_bulletin_payload(con, sunday, request_lang()), "saved": True})


# 주일 예배 준비 화면에서 항목 하나를 그 자리에서 고쳐 저장할 때 고칠 수 있는 칸과 글자 수 한도.
BULLETIN_EDIT_FIELDS = {
    "title": 200, "passage": 200, "sermon_title": 300, "preacher": 100,
    "key_message": 4000, "worship_time": 60, "worship_place": 80,
}


@app.post("/api/admin/sunday-bulletin/update")
def api_sunday_bulletin_update():
    """주일 예배 준비 화면에서 고친 항목을 저장합니다 — 담임목사만.

    body: {"sunday_date": "YYYY-MM-DD", "fields": {"passage": "..."}}
       또는 {"sunday_date": "YYYY-MM-DD", "news_index": 0, "news": {"title": "...", "body": "..."}}
    보내지 않은 칸은 DB에 있는 값을 그대로 두고, 보낸 칸만 바꿔 저장합니다.
    """
    con = get_db()
    u, err = _bulletin_pastor(con)
    if err:
        return err
    d_ = body_json()
    sunday = (d_.get("sunday_date") or d_.get("date") or "").strip()
    bad_date = not re.match(r"^\d{4}-\d{2}-\d{2}$", sunday)
    if not bad_date:
        try:
            datetime.date.fromisoformat(sunday)
        except ValueError:
            bad_date = True
    if bad_date:
        return jsonify(ok=False, code="bad_date", message="주일 날짜(YYYY-MM-DD)를 보내 주세요."), 400
    old = con.execute("SELECT * FROM sunday_bulletins WHERE sunday_date=?", (sunday,)).fetchone()
    if not old:
        return jsonify(ok=False, code="not_found", message="저장된 주일 주보가 없습니다."), 404

    data = {
        "sunday_date": sunday,
        "title": old["title"] or "",
        "passage": old["passage"] or "",
        "sermon_title": old["sermon_title"] or "",
        "preacher": old["preacher"] or "",
        "key_message": old["key_message"] or "",
        "source_url": old["source_url"] or "",
        "worship_time": old["worship_time"] or BULLETIN_DEFAULT_TIME,
        "worship_place": old["worship_place"] or BULLETIN_DEFAULT_PLACE,
    }
    try:
        news_list = json.loads(old["news_json"] or "[]")
        if not isinstance(news_list, list):
            news_list = []
    except (ValueError, TypeError):
        news_list = []
    data["news"] = news_list

    changed = []
    fields = d_.get("fields") if isinstance(d_.get("fields"), dict) else {}
    for key, limit in BULLETIN_EDIT_FIELDS.items():
        if key in fields and fields[key] is not None:
            data[key] = str(fields[key]).strip()[:limit]
            changed.append(key)

    if "news_index" in d_ and isinstance(d_.get("news"), dict):
        try:
            idx = int(d_.get("news_index"))
        except (TypeError, ValueError):
            idx = -1
        if idx < 0 or idx >= len(news_list):
            return jsonify(ok=False, code="bad_index", message="그 번호의 소식을 찾지 못했습니다."), 400
        cur = news_list[idx] if isinstance(news_list[idx], dict) else {}
        item = d_.get("news") or {}
        news_list[idx] = {
            "title": str(item.get("title") if item.get("title") is not None else (cur.get("title") or "")).strip()[:200],
            "body": str(item.get("body") if item.get("body") is not None else (cur.get("body") or "")).strip()[:4000],
        }
        data["news"] = news_list
        changed.append("news:%d" % idx)

    if not changed:
        return jsonify(ok=False, code="nothing", message="수정할 내용을 보내 주세요."), 400

    save_sunday_bulletin(con, data)
    return jsonify(ok=True, data={
        "bulletin": _admin_bulletin_payload(con, sunday, request_lang()),
        "saved": True,
        "changed": changed,
    })


@app.delete("/api/admin/sunday-bulletin/<sunday_date>")
def api_sunday_bulletin_delete(sunday_date):
    """주보 지우기 — 담임목사만. 지우면 토요일 말씀 슬라이드 화면으로 돌아갑니다."""
    con = get_db()
    u, err = _bulletin_pastor(con)
    if err:
        return err
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", sunday_date or ""):
        return jsonify(ok=False, code="bad_date", message="날짜는 YYYY-MM-DD 형식으로 보내 주세요."), 400
    row = con.execute("SELECT 1 FROM sunday_bulletins WHERE sunday_date=?", (sunday_date,)).fetchone()
    con.execute("DELETE FROM sunday_bulletins WHERE sunday_date=?", (sunday_date,))
    con.commit()
    return jsonify(ok=True, data={"deleted": bool(row), "sunday_date": sunday_date})


# ---------------------------------------------------------------- 검색 노출 (네이버 · 구글 SEO)
#
# 교회와 매일의 새벽 말씀이 네이버·구글 검색에 보이도록:
#  · GET /robots.txt    — 크롤러 안내 + sitemap 주소
#  · GET /sitemap.xml   — 첫 화면(매일 갱신)과 발행된 새벽 말씀(/sermon/<날짜>) 목록
#  · GET /             — index.html 의 <title> · description · keywords · og · canonical 을 오늘 화면에 맞게
#  · GET /sermon/<날짜> — 그 날의 말씀 화면(없으면 최신 말씀으로 폴백)
#  자바스크립트를 실행하지 않는 크롤러도 본문을 읽도록, 말씀·주일 예배 안내를 실제 글자로 담은
#  #seo-ssr-summary 를 함께 내려 주고, 브라우저는 앱이 뜨는 순간 그것을 지웁니다(중복·깜박임 없음).

SITE_URL = (os.environ.get("PUBLIC_SITE_URL") or "https://shbtc-app.onrender.com").rstrip("/")
# 네이버 서치어드바이저 소유권 확인 코드 — 환경변수 NAVER_SITE_VERIFICATION 로 바꿀 수 있고,
# 따로 넣지 않아도 이 기본값이 그대로 나갑니다.
NAVER_SITE_VERIFICATION_DEFAULT = "c85969cd2aa92495901e8b39874a555c01e5b372"
# 구글 서치 콘솔 소유권 확인 코드 — 위 네이버와 같은 방식으로 환경변수 GOOGLE_SITE_VERIFICATION 으로
# 바꿀 수 있고, 따로 넣지 않아도 이 기본값이 그대로 나갑니다.
GOOGLE_SITE_VERIFICATION_DEFAULT = "TQUw6fMrFAANuWZ8nqKCYrqIq6NrF5Qe-I5c0v2maYc"
SEO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SEO_PLACE = "서울 관악구 성현동·봉천동"
# 검색에 쓰이는 낱말 — 교회·말씀 이름과 함께 동네·특징 낱말을 모두 담습니다.
SEO_KEYWORDS = [
    "성현벧엘교회", "오늘의 새벽 말씀", "새벽 말씀", "생명의 삶",
    "관악구", "성현동", "봉천동", "큐티", "신앙생활", "온라인성도",
    "은혜로운아침", "관악드림타운근처교회", "센트씨엘근처교회",
    "말씀중심", "장로교", "익명기도", "은혜나눔",
]

SEO_SUMMARY_STYLE = """<style>
#seo-ssr-summary{max-width:38rem;margin:0 auto;padding:1.6rem 1.15rem 3rem;color:var(--ink);background:var(--cream);line-height:1.75;font-family:var(--font-sans)}
#seo-ssr-summary .seo-eyebrow{margin:0 0 .35rem;font-size:.78rem;font-weight:700;color:var(--olive)}
#seo-ssr-summary h1{margin:0 0 .5rem;font-family:var(--font-display);font-size:1.4rem;font-weight:700;line-height:1.45;letter-spacing:-.01em}
#seo-ssr-summary .seo-lede{margin:0 0 1.2rem;color:var(--ink-soft);font-size:.95rem}
#seo-ssr-summary section{margin:0 0 1.3rem;padding:1rem 1.05rem;background:var(--paper);border:1px solid var(--line);border-radius:.9rem}
#seo-ssr-summary h2{margin:.1rem 0 .6rem;font-size:1.05rem;font-family:var(--font-display);line-height:1.45}
#seo-ssr-summary h3{margin:.9rem 0 .25rem;font-size:.9rem;color:var(--olive-deep)}
#seo-ssr-summary dl{margin:0;display:grid;grid-template-columns:4.6rem 1fr;gap:.25rem .6rem;font-size:.92rem}
#seo-ssr-summary dt{color:var(--ink-faint);font-weight:600}
#seo-ssr-summary dd{margin:0}
#seo-ssr-summary p{margin:.2rem 0 0;font-size:.94rem}
#seo-ssr-summary blockquote{margin:.2rem 0 0;padding:.1rem 0 .1rem .8rem;border-left:3px solid var(--olive-line);font-family:var(--font-serif);color:var(--ink)}
#seo-ssr-summary ul{margin:.3rem 0 0;padding-left:1.1rem;font-size:.9rem}
#seo-ssr-summary a{color:var(--olive-deep)}
#seo-ssr-summary .seo-foot{margin:0;color:var(--ink-soft);font-size:.85rem}
</style>"""


def _seo_escape(text):
    """속성·본문에 그대로 넣을 수 있게 & < > 만 바꿉니다(따옴표는 살려 둔 다 — 검색에 보이는 설명·제목)."""
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _seo_para(text):
    return "<br>".join(_seo_escape(line) for line in str(text or "").split("\n"))


def _seo_date(day_str):
    try:
        return datetime.datetime.strptime(day_str or "", "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _seo_short_date(day_str):
    """2026-12-13 → 12월 13일 (일)"""
    d = _seo_date(day_str)
    if not d:
        return day_str or ""
    return "%d월 %d일 (%s)" % (d.month, d.day, WEEKDAY_KO[d.weekday()])


def _seo_long_date(day_str):
    """2026-12-13 → 2026년 12월 13일 일요일"""
    d = _seo_date(day_str)
    if not d:
        return day_str or ""
    return "%d년 %d월 %d일 %s요일" % (d.year, d.month, d.day, WEEKDAY_KO[d.weekday()])


def _seo_clip(text, limit):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip(" ,.;:·-") + "…"


def _seo_clean_title(text):
    return _seo_clip(text, 70).strip(' "\'“”‘’')


def _seo_context(date_str=""):
    """지금 화면(날짜별 말씀 / 주일 주보)에 맞춘 검색 정보를 모읍니다."""
    con = get_db()
    pinned_row = None
    if date_str and SEO_DATE_RE.match(date_str):
        pinned_row = published_sermon_on(con, date_str)
    row = pinned_row or published_sermon_row(con)
    sermon = sermon_payload_row(con, row, lang="ko") if row else None
    bulletin = None
    # 토요일·주일에 이번 주 주보가 있으면 그 주보가 화면의 중심입니다.
    if now().weekday() in (5, 6):
        sunday = this_sunday().strftime("%Y-%m-%d")
        brow = con.execute("SELECT * FROM sunday_bulletins WHERE sunday_date=?", (sunday,)).fetchone()
        if brow:
            try:
                bulletin = sunday_bulletin_row_payload(con, brow, lang="ko", include_days=False)
            except Exception:
                bulletin = None
    recent = [
        r["date"]
        for r in con.execute(
            "SELECT date FROM sermons"
            " WHERE (publish_at = '' OR publish_at IS NULL OR publish_at <= ?) AND date <= ?"
            " ORDER BY date DESC LIMIT 10",
            (now_kst_str(), today_str()),
        )
    ]
    return {
        "sermon": sermon,
        "bulletin": bulletin,
        "pinned": bool(pinned_row and sermon and sermon.get("date") == date_str),
        "requested": date_str or "",
        "recent": recent,
    }


# 메인 링크(/)를 공유했을 때 뜨는 제목·설명 — 날짜별 말씀·주보 제목으로 덮어쓰지 않는 고정 문구.
SEO_MAIN_TITLE = "성현벧엘교회 온라인 앱"
SEO_MAIN_DESCRIPTION = "매일 새벽 말씀과 주일 주보, 다음세대 성경 탐험을 한곳에서 만나보세요."


def _seo_meta(ctx):
    """화면에 맞춘 <title> · description · canonical."""
    sermon = ctx.get("sermon") or {}
    bulletin = ctx.get("bulletin") or {}
    pinned = bool(ctx.get("pinned"))
    show_bulletin = bool(bulletin.get("date")) and not pinned

    # 메인(/)은 웹앱 전체를 아우르는 1안 고정 문구를 씁니다.
    title = SEO_MAIN_TITLE
    desc = SEO_MAIN_DESCRIPTION
    # h1(검색용 숨은 본문)은 화면에 보여 주는 주일 예배·새벽 말씀을 그대로 설명합니다.
    h1 = "성현벧엘교회 — 매일 새벽 말씀으로 함께 걷는 믿음의 공동체"

    if show_bulletin:
        h1 = "성현벧엘교회 %s 주일 예배 안내" % _seo_long_date(bulletin.get("date"))
    elif sermon.get("date"):
        passage = sermon.get("passage") or sermon.get("reference") or "오늘의 말씀"
        h1 = "성현벧엘교회 %s 새벽 말씀 — %s" % (_seo_long_date(sermon.get("date")), passage)

    if pinned and sermon.get("date"):
        # 날짜별 말씀 주소(/sermon/<날짜>)에서만 그날의 새벽 말씀 제목·설명을 씁니다.
        sdate = _seo_short_date(sermon.get("date"))
        passage = sermon.get("passage") or sermon.get("reference") or "오늘의 말씀"
        title = "%s 새벽 말씀 · %s | 성현벧엘교회" % (sdate, passage)
        desc = "%s 성현벧엘교회 %s 새벽 말씀입니다. 생명의 삶 큐티 본문 %s. %s" % (
            SEO_PLACE,
            sdate,
            passage,
            _seo_clip(sermon.get("verse") or sermon.get("message"), 80),
        )

    if pinned:
        canonical = "%s/sermon/%s" % (SITE_URL, sermon["date"])
        noindex = False
        seo_date = sermon["date"]
    elif ctx.get("requested"):
        # 그 날짜에 발행된 말씀이 없어 최신 말씀으로 폴백한 경우 — 본문이 첫 화면과 같으므로 대표 주소를 첫 화면으로.
        canonical = SITE_URL + "/"
        noindex = True
        seo_date = ""
    else:
        canonical = SITE_URL + "/"
        noindex = False
        seo_date = ""

    return {
        "title": title,
        "description": desc,
        "h1": h1,
        "canonical": canonical,
        "noindex": noindex,
        "date": seo_date,
        "keywords": ", ".join(SEO_KEYWORDS),
    }


def _seo_jsonld(meta, ctx):
    church = {
        "@type": "Church",
        "@id": SITE_URL + "/#church",
        "name": "성현벧엘교회",
        "alternateName": "Sung Hyun Bethel Church",
        "url": SITE_URL + "/",
        "logo": SITE_URL + "/logo.jpg",
        "image": SITE_URL + "/church.jpg",
        "telephone": CHURCH["phone"],
        "address": {
            "@type": "PostalAddress",
            "streetAddress": "구암5길 6",
            "addressLocality": "관악구",
            "addressRegion": "서울특별시",
            "addressCountry": "KR",
        },
        "description": SEO_PLACE + "에 있는 대한예수교장로회(합동) 성현벧엘교회",
    }
    graph = [church]
    sermon = ctx.get("sermon") or {}
    if ctx.get("pinned") and sermon.get("date"):
        graph.append({
            "@type": "Article",
            "headline": _seo_clip(sermon.get("passage"), 110) or meta["title"],
            "description": meta["description"],
            "datePublished": sermon["date"] + "T06:00:00+09:00",
            "inLanguage": "ko",
            "author": {"@type": "Person", "name": sermon.get("author") or "양희원"},
            "publisher": {
                "@type": "Organization",
                "name": "성현벧엘교회",
                "logo": {"@type": "ImageObject", "url": SITE_URL + "/logo.jpg"},
            },
            "mainEntityOfPage": meta["canonical"],
            "isPartOf": {"@id": SITE_URL + "/#church"},
        })
    else:
        graph.append({
            "@type": "WebPage",
            "url": meta["canonical"],
            "name": meta["title"],
            "description": meta["description"],
            "inLanguage": "ko",
            "about": {"@id": SITE_URL + "/#church"},
        })
    return {"@context": "https://schema.org", "@graph": graph}


def _seo_head_html(meta, ctx):
    lines = [
        '<meta name="keywords" content="%s">' % _seo_escape(meta["keywords"]),
        '<meta name="author" content="성현벧엘교회">',
        '<link rel="canonical" href="%s">' % _seo_escape(meta["canonical"]),
    ]
    if meta.get("noindex"):
        lines.append('<meta name="robots" content="noindex, follow">')
    # 네이버 서치어드바이저 · 구글 서치 콘솔 소유권 확인 — 환경변수를 넣으면 그대로 나가고,
    # 넣지 않아도 아래 기본값(네이버 소유권 확인 코드)으로 바로 나갑니다.
    naver = (os.environ.get("NAVER_SITE_VERIFICATION", NAVER_SITE_VERIFICATION_DEFAULT) or "").strip()
    if naver:
        lines.append('<meta name="naver-site-verification" content="%s">' % _seo_escape(naver))
    google = (os.environ.get("GOOGLE_SITE_VERIFICATION", GOOGLE_SITE_VERIFICATION_DEFAULT) or "").strip()
    if google:
        lines.append('<meta name="google-site-verification" content="%s">' % _seo_escape(google))
    payload = {
        "title": meta["title"],
        "description": meta["description"],
        "url": meta["canonical"],
        "date": meta.get("date") or "",
    }
    js = json.dumps(payload, ensure_ascii=False)
    js = js.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    lines.append("<script>window.SH_SEO=%s;</script>" % js)
    ld = json.dumps(_seo_jsonld(meta, ctx), ensure_ascii=False).replace("<", "\\u003c")
    lines.append('<script type="application/ld+json">%s</script>' % ld)
    lines.append(SEO_SUMMARY_STYLE)
    # 자바스크립트 없이 들어와도 스플래시에 가리지 않고 아래 본문이 보이도록
    lines.append("<noscript><style>.splash{display:none!important}</style></noscript>")
    return "\n".join(lines)


def _seo_bulletin_block(b):
    rows = [
        ("날짜", _seo_long_date(b.get("date"))),
        ("본문", b.get("passage") or ""),
        ("설교 제목", _seo_clean_title(b.get("sermon_title"))),
        ("설교자", b.get("preacher") or "양희원 담임목사"),
        ("예배 시간", "주일 %s" % (b.get("worship_time") or BULLETIN_DEFAULT_TIME)),
        ("예배 장소", b.get("worship_place") or BULLETIN_DEFAULT_PLACE),
        ("교회 주소", "%s (성현동·봉천동)" % CHURCH["address"]),
        ("교회 전화", CHURCH["phone"]),
    ]
    parts = [
        "  <section>",
        "    <h2>%s 주일 예배 안내</h2>" % _seo_escape(_seo_short_date(b.get("date"))),
        "    <dl>",
    ]
    for key, value in rows:
        if value:
            parts.append("      <dt>%s</dt><dd>%s</dd>" % (_seo_escape(key), _seo_escape(value)))
    parts.append("    </dl>")
    if b.get("key_message"):
        parts.append("    <h3>핵심 메시지</h3>")
        parts.append("    <p>%s</p>" % _seo_para(b.get("key_message")))
    news = b.get("news") or []
    if news:
        items = []
        for item in news[:6]:
            title = _seo_clip(item.get("title"), 70)
            body = _seo_clip(item.get("body"), 130)
            if not (title or body):
                continue
            items.append("<li>%s%s</li>" % (_seo_escape(title), (" — " + _seo_escape(body)) if body else ""))
        if items:
            parts.append("    <h3>주일 소식</h3>")
            parts.append("    <ul>%s</ul>" % "".join(items))
    parts.append("  </section>")
    return "\n".join(parts)


def _seo_sermon_block(s):
    passage = s.get("passage") or s.get("reference") or ""
    who = (s.get("author") or "양희원").strip()
    position = (s.get("author_position") or "").strip()
    preacher = who if (not position or position in who) else "%s %s" % (who, position)
    rows = [
        ("날짜", _seo_long_date(s.get("date"))),
        ("본문", passage),
        ("찬송", s.get("hymn") or ""),
        ("설교", preacher),
    ]
    parts = [
        "  <section>",
        "    <h2>%s 새벽 말씀 — 생명의 삶 큐티</h2>" % _seo_escape(_seo_short_date(s.get("date"))),
        "    <dl>",
    ]
    for key, value in rows:
        if value:
            parts.append("      <dt>%s</dt><dd>%s</dd>" % (_seo_escape(key), _seo_escape(value)))
    parts.append("    </dl>")
    if s.get("verse"):
        parts.append("    <h3>핵심 구절</h3>")
        parts.append("    <blockquote><p>%s</p></blockquote>" % _seo_para(s.get("verse")))
    if s.get("intro_text"):
        parts.append("    <h3>말씀 도입</h3>")
        parts.append("    <p>%s</p>" % _seo_para(s.get("intro_text")))
    if s.get("message"):
        parts.append("    <h3>묵상 포인트</h3>")
        parts.append("    <p>%s</p>" % _seo_para(s.get("message")))
    if s.get("prayer_text"):
        parts.append("    <h3>기도</h3>")
        parts.append("    <p>%s</p>" % _seo_para(s.get("prayer_text")))
    if s.get("closing_text"):
        parts.append("    <h3>마무리</h3>")
        parts.append("    <p>%s</p>" % _seo_para(s.get("closing_text")))
    parts.append("  </section>")
    return "\n".join(parts)


def _seo_summary_html(meta, ctx):
    """JS 없이도 읽히는 첫 화면 본문 — 앱이 뜨면 boot() 가 이 덩어리를 지웁니다."""
    sermon = ctx.get("sermon") or {}
    bulletin = ctx.get("bulletin") or {}
    show_bulletin = bool(bulletin.get("date")) and not ctx.get("pinned")
    out = [
        '<div id="seo-ssr-summary">',
        "  <header>",
        '    <p class="seo-eyebrow">성현벧엘교회 · 대한예수교장로회(합동) · %s</p>' % _seo_escape(SEO_PLACE),
        "    <h1>%s</h1>" % _seo_escape(meta["h1"]),
        '    <p class="seo-lede">%s</p>' % _seo_escape(meta["description"]),
        "  </header>",
    ]
    if show_bulletin:
        out.append(_seo_bulletin_block(bulletin))
    if sermon.get("date"):
        out.append(_seo_sermon_block(sermon))
    elif not show_bulletin:
        out.append(
            "  <section><h2>오늘의 새벽 말씀</h2>"
            "<p>오늘의 새벽 말씀이 아직 등록되지 않았습니다. 곧 담임목사님의 말씀이 올라옵니다.</p></section>"
        )
    if bulletin.get("date") and not show_bulletin:
        out.append(_seo_bulletin_block(bulletin))
    # 지난 새벽 말씀 — 검색 로봇이 날짜별 주소를 찾아갈 수 있게 합니다.
    links = [d for d in (ctx.get("recent") or []) if d != sermon.get("date")][:7]
    if links:
        items = "".join(
            '<li><a href="%s/sermon/%s">%s 새벽 말씀</a></li>' % (SITE_URL, chip, _seo_escape(_seo_short_date(chip)))
            for chip in links
        )
        out.append("  <section><h2>지난 새벽 말씀</h2><ul>%s</ul></section>" % items)
    out.append(
        '  <p class="seo-foot">성현벧엘교회는 %s에 있는 말씀중심 장로교회입니다. '
        "관악드림타운·센트씨엘 근처에서 걸어오실 수 있고, 매일 아침 은혜로운 새벽 말씀(생명의 삶 큐티)을 나눕니다. "
        "앱에서는 익명 기도요청과 은혜 나눔, 온라인성도로 함께하는 묵상에 참여하실 수 있습니다. 문의 %s.</p>"
        % (_seo_escape(SEO_PLACE), _seo_escape(CHURCH["phone"]))
    )
    out.append("</div>")
    return "\n".join(out)


_INDEX_CACHE = {"mtime": None, "text": ""}


def _index_template():
    """index.html 원본 — 바뀌면 다시 읽습니다."""
    path = os.path.join(BASE_DIR, "index.html")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    if _INDEX_CACHE["mtime"] != mtime or not _INDEX_CACHE["text"]:
        with open(path, "r", encoding="utf-8") as fh:
            _INDEX_CACHE["text"] = fh.read()
        _INDEX_CACHE["mtime"] = mtime
    return _INDEX_CACHE["text"]


def _seo_render_index(meta, ctx):
    page = _index_template()
    # 날짜별 말씀 주소(/sermon/<날짜>) 아래에서도 화면이 상대 경로(api/..., logo.jpg, fonts/...)를
    # 루트 기준으로 찾도록 합니다. (미니앱은 이 함수를 거치지 않아 상대 경로 그대로입니다.)
    page = page.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n<base href="/">', 1)
    if "<base href=\"/\">" not in page:
        page = page.replace("<head>", '<head>\n<base href="/">', 1)
    page = re.sub(
        r"<title>.*?</title>",
        lambda _m: "<title>%s</title>" % _seo_escape(meta["title"]),
        page,
        count=1,
        flags=re.S,
    )
    page = re.sub(
        r'<meta name="description" content="[^"]*">',
        lambda _m: '<meta name="description" content="%s">' % _seo_escape(meta["description"]),
        page,
        count=1,
    )
    for prop, value in (
        ("og:title", meta["title"]),
        ("og:description", meta["description"]),
        ("og:url", meta["canonical"]),
    ):
        page = re.sub(
            r'<meta property="%s" content="[^"]*">' % re.escape(prop),
            lambda _m, v=value, p=prop: '<meta property="%s" content="%s">' % (p, _seo_escape(v)),
            page,
            count=1,
        )
    page = page.replace("</head>", _seo_head_html(meta, ctx) + "\n</head>", 1)
    page = page.replace("<body>", "<body>\n" + _seo_summary_html(meta, ctx), 1)
    resp = Response(page, mimetype="text/html")
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/robots.txt")
def robots_txt():
    body = "\n".join([
        "User-agent: *",
        "Allow: /",
        "Disallow: /api/",
        "",
        "User-agent: Yeti",
        "Allow: /",
        "Disallow: /api/",
        "",
        "User-agent: Googlebot",
        "Allow: /",
        "Disallow: /api/",
        "",
        "Sitemap: %s/sitemap.xml" % SITE_URL,
        "",
    ])
    resp = Response(body, mimetype="text/plain")
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Cache-Control"] = "public, max-age=600"
    return resp


@app.get("/sitemap.xml")
def sitemap_xml():
    con = get_db()
    rows = con.execute(
        "SELECT date FROM sermons"
        " WHERE (publish_at = '' OR publish_at IS NULL OR publish_at <= ?) AND date <= ?"
        " ORDER BY date DESC LIMIT 2000",
        (now_kst_str(), today_str()),
    ).fetchall()
    today = today_str()
    xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    xml.append(
        "  <url><loc>%s/</loc><lastmod>%s</lastmod><changefreq>daily</changefreq><priority>1.0</priority></url>"
        % (SITE_URL, today)
    )
    # 주보 웹진(/jubo) — 사진이 담긴 주보의 날짜별 주소도 함께 알립니다.
    for it in jubo_bulletins(con):
        xml.append(
            "  <url><loc>%s/jubo/%s</loc><lastmod>%s</lastmod><changefreq>monthly</changefreq><priority>0.7</priority></url>"
            % (SITE_URL, it["date"], it["date"])
        )
    # 특별 절기 예배 말씀 배달(/special/<날짜>)
    for day in SPECIAL_SERVICES:
        xml.append(
            "  <url><loc>%s/special/%s</loc><lastmod>%s</lastmod><changefreq>monthly</changefreq><priority>0.8</priority></url>"
            % (SITE_URL, day, day)
        )
    for r in rows:
        xml.append(
            "  <url><loc>%s/sermon/%s</loc><lastmod>%s</lastmod><changefreq>monthly</changefreq><priority>0.8</priority></url>"
            % (SITE_URL, r["date"], r["date"])
        )
    xml.append("</urlset>")
    resp = Response("\n".join(xml), mimetype="application/xml")
    resp.headers["Content-Type"] = "application/xml; charset=utf-8"
    resp.headers["Cache-Control"] = "public, max-age=600"
    return resp


@app.get("/sermon/<date_str>", strict_slashes=False)
def sermon_page(date_str):
    """날짜별 새벽 말씀 주소 — 화면은 그대로 앱, 머리말·본문 요약은 그 날짜에 맞게."""
    if not SEO_DATE_RE.match(date_str or ""):
        return redirect("/", code=301)
    ctx = _seo_context(date_str)
    return _seo_render_index(_seo_meta(ctx), ctx)


# ---------------------------------------------------------------- static files (standalone hosting)
#
# 미니앱으로 띄울 때는 호스트가 index.html 을 직접 내려 주지만, 실제 서버(Render/Railway 등)에서는
# Flask 가 화면과 이미지까지 함께 내려 주어야 합니다. api/* 라우트는 그대로 우선 적용됩니다.

STATIC_FILES = {
    "index.html", "church.jpg", "logo.jpg", "favicon.ico", "manifest.json",
    # 2026-12-11 말씀 묵상 카드(3:4) 기본 그림 · 카드 아래에 얹는 교회 로고(투명 PNG)
    "sermon-card-20261211.jpg", "church-wordmark.png",
    # 큰 제목·말씀 본문용 웹폰트(마루 부리). 폰트 CDN이 막힌 환경에서도 같은 모양이 나오도록 직접 내려 줍니다.
    "fonts/MaruBuri-Regular.woff2", "fonts/MaruBuri-SemiBold.woff2", "fonts/MaruBuri-Bold.woff2",
}


@app.get("/")
def index_page():
    # 오늘 화면(평일: 최신 새벽 말씀 · 토·일: 주일 주보)에 맞춘 머리말·본문 요약을 함께 내려 줍니다.
    ctx = _seo_context()
    return _seo_render_index(_seo_meta(ctx), ctx)


@app.get("/healthz")
def healthz():
    return jsonify(ok=True, service="shbtc-app")


@app.get("/<path:filename>")
def static_asset(filename):
    if filename not in STATIC_FILES:
        return jsonify(ok=False, code="not_found", message="파일을 찾지 못했습니다."), 404
    return send_from_directory(BASE_DIR, filename)


@app.get("/assets/bulletins/<day_str>/<filename>")
def bulletin_asset(day_str, filename):
    """특별 절기 예배 순서지 그림 — assets/bulletins/<날짜>/page1.webp · page2.webp."""
    if not SEO_DATE_RE.match(day_str or "") or filename not in ("page1.webp", "page2.webp"):
        return jsonify(ok=False, code="not_found", message="파일을 찾지 못했습니다."), 404
    folder = os.path.join(BASE_DIR, BULLETIN_ASSET_DIR, day_str)
    if not os.path.isfile(os.path.join(folder, filename)):
        return jsonify(ok=False, code="not_found", message="파일을 찾지 못했습니다."), 404
    resp = send_from_directory(folder, filename, mimetype="image/webp")
    resp.headers["Cache-Control"] = "public, max-age=2592000"
    return resp


# ---------------------------------------------------------------- 주보 사진 주소 자동 보강
#
# 이 기능이 생기기 전에 저장된 주보는 사진 주소(image_urls_json)가 비어 있습니다.
# 서버가 켜질 때 한 번, 비어 있는 최근 주보 몇 편의 상세 페이지를 다시 읽어 주소만 채워 둡니다.
# (사진 파일은 내려받지 않습니다 — 주소 문자열만 담습니다.)

_BULLETIN_BACKFILL_STARTED = {"done": False}


def _bulletin_images_need_backfill(con, limit=4):
    rows = con.execute(
        "SELECT sunday_date, source_url, image_urls_json FROM sunday_bulletins"
        " ORDER BY sunday_date DESC LIMIT ?", (max(1, limit),)
    ).fetchall()
    return [r for r in rows if not bulletin_image_urls(r["image_urls_json"]) and (r["source_url"] or "").startswith("http")]


def backfill_bulletin_images(limit=4):
    """사진 주소가 비어 있는 최근 주보를 스마트처치에서 다시 읽어 채웁니다. 채운 편 수를 돌려줍니다."""
    filled = 0
    with app.app_context():
        ensure_db()   # 서버가 막 떴을 때도 표가 먼저 있도록
        con = get_db()
        for row in _bulletin_images_need_backfill(con, limit):
            try:
                page = _bulletin_get(row["source_url"])
            except Exception as exc:
                app.logger.info("bulletin image backfill skipped %s: %s", row["sunday_date"], exc)
                continue
            urls = smartchurch_bulletin_image_urls(page)
            if not urls:
                continue
            con.execute(
                "UPDATE sunday_bulletins SET image_urls_json=? WHERE sunday_date=?",
                (json.dumps(urls, ensure_ascii=False), row["sunday_date"]),
            )
            con.commit()
            filled += 1
    return filled


def _start_bulletin_image_backfill():
    """서버가 켜진 뒤 한 번만 — 화면 요청을 막지 않도록 뒤에서 돌립니다."""
    if _BULLETIN_BACKFILL_STARTED["done"]:
        return
    _BULLETIN_BACKFILL_STARTED["done"] = True

    def work():
        time.sleep(5)
        try:
            filled = backfill_bulletin_images()
            if filled:
                app.logger.info("bulletin image backfill: %d issue(s) updated", filled)
        except Exception as exc:  # DB 가 아직 없거나 스마트처치가 응답하지 않아도 서버는 그대로 뜹니다.
            app.logger.warning("bulletin image backfill failed: %s", exc)

    try:
        threading.Thread(target=work, name="bulletin-image-backfill", daemon=True).start()
    except Exception as exc:
        app.logger.warning("bulletin image backfill thread failed: %s", exc)


_start_bulletin_image_backfill()


# ---------------------------------------------------------------- 주일학교 「가족 성경 탐험」 (/nextgen)
#
# 아이·가정 계정, 주일 3코스, 주중 말씀 미션, 달란트 통장, 담임목사 관리자 패널을
# nextgen.py 한 파일에 모아 두고 여기서 붙입니다. 기존 화면(/, /jubo, /api/...)은 그대로 둡니다.
from nextgen import make_blueprint as _nextgen_blueprint  # noqa: E402  (도우미 정의 뒤에 붙입니다)

app.register_blueprint(
    _nextgen_blueprint(
        {
            "get_db": get_db,
            "body_json": body_json,
            "iso": iso,
            "hash_pw": hash_pw,
            "check_pw": check_pw,
            "pastor_username": PASTOR_USERNAME,
            "base_dir": BASE_DIR,
            "guest_key": guest_key,
            "no_visit_request": no_visit_request,
            "today_str": today_str,
        }
    )
)


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5099")),
        debug=False,
    )

# -*- coding: utf-8 -*-
"""주일학교 「가족 성경 탐험」 (/nextgen) — 가정 계정 · 주일 3코스 · 주중 미션 · 달란트.

- 아이는 아이디/비밀번호 없이 「아이 이름 + 부모님 전화번호 + 가족 확인 코드 4자리」로 시작합니다.
- 같은 부모님 전화번호로 들어온 아이들은 한 가정(nextgen_families) 아래 묶여
  한 기기에서도 서로 전환할 수 있습니다.
- 어른 앱(users)에 같은 전화번호로 가입한 교인이 있으면 그 가정과 이어 줍니다.
- 달란트는 nextgen_talents 통장 하나에 쌓이고, 담임목사(yanghw)만 상품 교환으로 차감할 수 있습니다.

이 모듈은 app.py 끝에서 make_blueprint(...) 로 등록됩니다. app.py 의 도우미 함수는
인자로 받아 씁니다(순환 import 없이).
"""

import gzip
import json
import os
import re
import secrets
import sqlite3
import threading

from flask import Blueprint, current_app, jsonify, request, send_from_directory

# ---------------------------------------------------------------- 상수

TRACKS = {
    1: {"id": 1, "name": "새싹 트랙", "full": "새싹 트랙 · 유치· 초등 저학년 (0~9세)", "em": "🌱"},
    2: {"id": 2, "name": "줄기 트랙", "full": "줄기 트랙 · 초등 고학년 (10~12세)", "em": "🌿"},
    3: {"id": 3, "name": "열매 트랙", "full": "열매 트랙 · 중고청 및 성인 (12세 이상~성인)", "em": "🌾"},
}
COURSE_IDS = ("quiz", "puzzle", "buddy")

# 달란트 기준 (아이 화면의 「달란트 적립 기준」과 같은 값)
TALENT_RULES = [
    {"k": "주일 오후 출석·참여", "v": 10, "ic": "🏕️"},
    {"k": "말씀 퀴즈 정답 1문제", "v": 2, "ic": "🎯"},
    {"k": "말씀 퀴즈 한 번에 다 맞히면", "v": "2배", "ic": "✨"},
    {"k": "퀴즈 콤보 보너스 (3연속부터)", "v": 1, "ic": "🔥"},
    {"k": "말씀 순서 퍼즐 완성", "v": 10, "ic": "🧩"},
    {"k": "말씀 순서 퍼즐 한 번에 완성하면", "v": "2배 (+10)", "ic": "✨"},
    {"k": "짝꿍 미션 완성", "v": 10, "ic": "🤝"},
    {"k": "짝꿍 미션 협동 보너스 (힌트 도우미에게)", "v": 10, "ic": "💡"},
    {"k": "주중 말씀 미션 5단계 완료", "v": 15, "ic": "📖"},
    {"k": "말씀 카드 뒤집기 8쌍 보너스 (12회 이하)", "v": "5~30", "ic": "🃏"},
    {"k": "주일+주중 완주 보너스 (사다리타기)", "v": "1~5", "ic": "🪜"},
    {"k": "오늘의 탐험 완주 스탬프 1개", "v": 5, "ic": "🗓️"},
    {"k": "스탬프 4개 (한 달 개근)", "v": 20, "ic": "🎖️"},
]

# 3단계 말씀 카드 뒤집기(16장/8쌍) — 클리어한 시도 횟수에 따른 보너스 달란트.
# 8쌍을 맞추려면 최소 8회이므로 그보다 적은 값은 서버가 받지 않습니다.
# 13회부터는 기본(+15)만 받습니다.
FLIP_BONUS = {8: 30, 9: 20, 10: 15, 11: 10, 12: 5}
FLIP_MIN_ATTEMPTS = 8
FLIP_MAX_ATTEMPTS = 500

KIND_ICON = {
    "attend": "🏕️",
    "weekbonus": "🪜",
    "quiz": "🎯",
    "combo": "🔥",
    "puzzle": "🧩",
    "buddy": "🤝",
    "buddy_help": "💛",
    "mission": "📖",
    "flip": "🃏",
    "stamp": "🗓️",
    "stamp4": "🎖️",
    "exchange": "🎁",
    "admin": "🪙",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS nextgen_families(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  phone TEXT UNIQUE NOT NULL,
  code TEXT NOT NULL,
  parent_user_id INTEGER,
  created_at TEXT NOT NULL,
  last_seen_at TEXT
);
CREATE TABLE IF NOT EXISTS nextgen_children(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  family_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  track INTEGER NOT NULL DEFAULT 2,
  sort_no INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  last_seen_at TEXT,
  UNIQUE(family_id, name)
);
CREATE TABLE IF NOT EXISTS nextgen_sessions(
  token TEXT PRIMARY KEY,
  family_id INTEGER NOT NULL,
  child_id INTEGER,
  created_at TEXT NOT NULL,
  last_seen_at TEXT
);
CREATE TABLE IF NOT EXISTS nextgen_lessons(
  id TEXT PRIMARY KEY,
  iso_date TEXT NOT NULL,
  date_label TEXT DEFAULT '',
  sunday TEXT DEFAULT '',
  title TEXT DEFAULT '',
  en TEXT DEFAULT '',
  passage TEXT DEFAULT '',
  stage_n INTEGER NOT NULL DEFAULT 1,
  stage_chip TEXT DEFAULT '',
  stage_year TEXT DEFAULT '',
  theme TEXT DEFAULT '',
  verses_json TEXT DEFAULT '[]',
  puzzle_json TEXT DEFAULT '{}',
  quiz_json TEXT DEFAULT '{}',
  mission_json TEXT DEFAULT '{}',
  active INTEGER NOT NULL DEFAULT 1,
  sort_no INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS nextgen_course_done(
  child_id INTEGER NOT NULL,
  lesson_id TEXT NOT NULL,
  course TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(child_id, lesson_id, course)
);
CREATE TABLE IF NOT EXISTS nextgen_quiz_answers(
  child_id INTEGER NOT NULL,
  lesson_id TEXT NOT NULL,
  track INTEGER NOT NULL,
  q_index INTEGER NOT NULL,
  choice INTEGER NOT NULL DEFAULT -1,
  correct INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY(child_id, lesson_id, track, q_index)
);
CREATE TABLE IF NOT EXISTS nextgen_missions(
  child_id INTEGER NOT NULL,
  lesson_id TEXT NOT NULL,
  steps TEXT NOT NULL DEFAULT '[false,false,false,false,false]',
  note TEXT DEFAULT '',
  verified_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT,
  PRIMARY KEY(child_id, lesson_id)
);
CREATE TABLE IF NOT EXISTS nextgen_talents(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  child_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  label TEXT NOT NULL,
  amount INTEGER NOT NULL,
  dedupe TEXT UNIQUE,
  actor TEXT DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nextgen_migrations(
  key TEXT PRIMARY KEY,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nextgen_ladder_rounds(
  token TEXT PRIMARY KEY,
  child_id INTEGER NOT NULL,
  lesson_id TEXT NOT NULL,
  slots_json TEXT NOT NULL,
  rungs_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_nextgen_ladder_child ON nextgen_ladder_rounds(child_id);
CREATE TABLE IF NOT EXISTS nextgen_visits(
  day TEXT NOT NULL,
  guest_key TEXT NOT NULL,
  first_seen_at TEXT NOT NULL DEFAULT '',
  last_seen_at TEXT NOT NULL DEFAULT '',
  views INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(day, guest_key)
);
CREATE INDEX IF NOT EXISTS idx_nextgen_visits_day ON nextgen_visits(day);
CREATE INDEX IF NOT EXISTS idx_nextgen_talents_child ON nextgen_talents(child_id);
CREATE INDEX IF NOT EXISTS idx_nextgen_children_family ON nextgen_children(family_id);
"""

# 주일+주중 완주 보너스 사다리타기 — 5개 출발 · 5개 목적지
#  · 목적지 보상은 매 판 섞지만 구성은 늘 5 / 3 / 2 / 1 / 1 달란트입니다.
#  · 가로줄(사다리 발판)은 서버가 만들고, 아이가 고른 출발 자리로 서버가 도착지를 계산해 지급합니다.
LADDER_REWARDS = (5, 3, 2, 1, 1)
LADDER_COLS = 5
LADDER_ROWS = 7

PHONE_RE = re.compile(r"^[0-9]{8,11}$")
CODE_RE = re.compile(r"^[0-9]{4}$")
NAME_RE = re.compile(r"^.{1,12}$")

# 가족 확인 코드 4자리를 계속 찍어 보는 것을 막는 간단한 잠금 (서버 메모리)
_CODE_TRIES = {}
_CODE_LOCK = threading.Lock()
_CODE_WINDOW = 600  # 10분
_CODE_LIMIT = 8


def make_blueprint(helpers):
    """app.py 의 도우미를 받아 /nextgen 블루프린트를 만듭니다."""
    get_db = helpers["get_db"]
    body_json = helpers["body_json"]
    iso = helpers["iso"]
    hash_pw = helpers["hash_pw"]
    check_pw = helpers["check_pw"]
    pastor_username = helpers["pastor_username"]
    base_dir = helpers["base_dir"]
    # 순 방문자(Today N명) — 새벽 말씀 앱과 같은 기준(no_visit_request)을 그대로 쓰되 표는 따로 둡니다.
    guest_key = helpers["guest_key"]
    no_visit_request = helpers["no_visit_request"]
    today_str = helpers["today_str"]

    bp = Blueprint("nextgen", __name__)
    seed_path = os.path.join(base_dir, "nextgen_seed.json")
    seed_en_path = os.path.join(base_dir, "nextgen_seed_en.json")
    font_dir = os.path.join(base_dir, "fonts", "nextgen")
    NG_FONTS = {"Jua-Regular.woff2", "NanumSquareRound-Regular.woff2", "NanumSquareRound-Bold.woff2"}

    @bp.after_request
    def _ng_gzip_json(resp):
        """JSON 응답을 gzip 으로 압축해 보냅니다.

        2026년 지난 주간 자료를 모두 내려 주면서 /api/nextgen/state 응답이 커졌습니다(약 500KB).
        휴대폰에서 받는 시간을 줄이도록, 브라우저가 gzip 을 받는다고 알려 온 JSON 만 압축합니다
        (약 1/7 크기). 이미 압축 된 응답은 건드리지 않습니다.
        """
        try:
            if resp.direct_passthrough or resp.headers.get("Content-Encoding"):
                return resp
            if "json" not in (resp.mimetype or ""):
                return resp
            if "gzip" not in (request.headers.get("Accept-Encoding") or "").lower():
                return resp
            data = resp.get_data()
            if len(data) < 2048:
                return resp
            resp.set_data(gzip.compress(data, 6))
            resp.headers["Content-Encoding"] = "gzip"
            resp.headers["Content-Length"] = str(len(resp.get_data()))
            resp.headers.add("Vary", "Accept-Encoding")
        except Exception:  # noqa: BLE001 — 압축이 실패해도 응답은 그대로 나갑니다.
            pass
        return resp

    # ------------------------------------------------------------ 공통 도우미

    _seed_once = {"done": False}
    _seed_once_lock = threading.Lock()

    def _load_seed_weeks():
        try:
            with open(seed_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    # 영문 자료(주간 id → English block) — nextgen_seed_en.json 은 nextgen_seed.json 과
    # 1:1로 맞춘 별도 파일입니다. 한국어 자료(DB)는 그대로 두고, 영어 화면(lang=en)일 때만
    # 주간 JSON 에 "en" 블록을 붙여 내려 줍니다. 관리자 화면에서 새로 만든 주간처럼 영문 자료가
    # 없는 주간은 그 블록이 비어 있고, 화면은 한국어 본문을 그대로 보여 줍니다.
    _en_map = {"data": None}
    _en_map_lock = threading.Lock()

    def _seed_en_map():
        if _en_map["data"] is not None:
            return _en_map["data"]
        with _en_map_lock:
            if _en_map["data"] is None:
                try:
                    with open(seed_en_path, encoding="utf-8") as f:
                        raw = json.load(f)
                    _en_map["data"] = {
                        k: v for k, v in (raw or {}).items()
                        if not str(k).startswith("_") and isinstance(v, dict)
                    }
                except Exception as exc:  # noqa: BLE001 — 영문 자료가 없어도 앱은 뜹니다.
                    current_app.logger.warning("nextgen english seed skipped: %s", exc)
                    _en_map["data"] = {}
        return _en_map["data"]

    # 가정 가이드(부모용 5분 가정 나눔) 자료 — nextgen_seed.json 의 각 주간에 "parentGuide" 로 적은
    # 설교 요약·외울 한 절·세대별 질문·가족 tip 을 주간 id(또는 주일 날짜) 로 찾아 내려 줍니다.
    # DB 표에 열을 새로 만들지 않아, 이미 자료가 들어 있는 라이브 DB 에서도 그대로 보입니다.
    _pg_map = {"data": None}
    _pg_map_lock = threading.Lock()

    def _seed_pg_map():
        if _pg_map["data"] is not None:
            return _pg_map["data"]
        with _pg_map_lock:
            if _pg_map["data"] is None:
                m = {}
                try:
                    for w in _load_seed_weeks():
                        pg = w.get("parentGuide") if isinstance(w, dict) else None
                        if not isinstance(pg, dict) or not pg:
                            continue
                        if w.get("id"):
                            m[str(w["id"])] = pg
                        if w.get("iso"):
                            m["iso:" + str(w["iso"])] = pg
                except Exception as exc:  # noqa: BLE001 — 가이드 자료가 없어도 앱은 뜹니다.
                    current_app.logger.warning("nextgen parent guide seed skipped: %s", exc)
                _pg_map["data"] = m
        return _pg_map["data"]

    def _req_lang():
        """?lang=en 일 때만 영문 화면용 자료를 함께 내려 줍니다."""
        try:
            return "en" if (request.args.get("lang") or "").lower().startswith("en") else "ko"
        except Exception:  # noqa: BLE001
            return "ko"

    def _ensure(con):
        con.executescript(SCHEMA)
        # 달란트 표에 dedupe UNIQUE 가 없는 옛 DB(이 표를 처음 만든 그대로 올라간 경우)도
        # 같은 적립이 두 번 들어가지 않도록 한 번 더 잠급니다.
        #  · 이미 중복 적립이 쌓여 있어 인덱스를 만들 수 없으면 조용히 넘어가고(아래 try),
        #    _award 의 IntegrityError 방어가 그 자리를 대신합니다.
        try:
            con.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_nextgen_talents_dedupe"
                " ON nextgen_talents(dedupe) WHERE dedupe IS NOT NULL AND dedupe != ''"
            )
            con.commit()
        except Exception as exc:  # noqa: BLE001 — 서버는 그대로 뜨고 적립만 SELECT 로 막습니다.
            try:
                con.rollback()
            except Exception:
                pass
            current_app.logger.warning("nextgen talents dedupe index skipped: %s", exc)
        # seed 파일은 「처음 한 번」이 아니라 「서버가 뜰 때마다」 한 번 읽어,
        # 아직 DB에 없는 주간만 INSERT OR IGNORE 로 더합니다.
        # (이미 있는 주간과 관리자 화면에서 고친 자료는 건드리지 않습니다.)
        if not _seed_once["done"]:
            with _seed_once_lock:
                if not _seed_once["done"]:
                    _seed_lessons(con)
                    try:
                        _migrate_track_counts(con)
                    except Exception as exc:  # noqa: BLE001 — 마이그레이션이 실패해도 화면은 뜹니다.
                        try:
                            con.rollback()
                        except Exception:
                            pass
                        current_app.logger.warning("nextgen track counts migration skipped: %s", exc)
                    try:
                        _cleanup_unwritten_future_weeks(con)
                    except Exception as exc:  # noqa: BLE001 — 정리가 실패해도 화면은 뜹니다.
                        try:
                            con.rollback()
                        except Exception:
                            pass
                        current_app.logger.warning("nextgen unwritten weeks cleanup skipped: %s", exc)
                    _seed_once["done"] = True

    def _migrate_track_counts(con):
        """이미 들어 있는 주간 자료도 트랙별 문항 수(새싹 3 / 줄기·열매 5)와
        퍼즐 2문제 포맷으로 한 번 정리합니다.

        관리자 화면에서 직접 고친 문항을 덮어쓰지 않도록, 지금 값이 시드에서 온
        그대로일 때만(앞부분 일치·시드 문항 안에 포함) 바꿉니다. 한 번만 돕니다.
        """
        key = "track_counts_v1"
        if con.execute("SELECT 1 FROM nextgen_migrations WHERE key=?", (key,)).fetchone():
            return 0
        changed = 0
        for w in _load_seed_weeks():
            iso_date = w.get("iso") or ""
            row = con.execute(
                "SELECT * FROM nextgen_lessons WHERE iso_date=?", (iso_date,)
            ).fetchone()
            if not row:
                continue
            try:
                quiz = json.loads(row["quiz_json"] or "{}")
            except Exception:
                quiz = {}
            try:
                puzzle = json.loads(row["puzzle_json"] or "{}")
            except Exception:
                puzzle = {}
            seed_quiz = w.get("quiz") or {}
            seed_puzzle = w.get("puzzle") or {}
            new_quiz, new_puzzle = dict(quiz), dict(puzzle)
            touched = False
            for tr, target in seed_quiz.items():
                if not isinstance(target, list) or not target:
                    continue
                cur = quiz.get(tr)
                cur = cur if isinstance(cur, list) else []
                if cur == target:
                    continue
                cur_q = [c.get("q") for c in cur if isinstance(c, dict)]
                tgt_q = [c.get("q") for c in target if isinstance(c, dict)]
                if not cur_q:
                    continue
                if cur_q[: len(tgt_q)] == tgt_q or set(cur_q) <= set(tgt_q):
                    new_quiz[tr] = target
                    touched = True
            allowed = set()
            for v in seed_puzzle.values():
                if isinstance(v, list):
                    allowed.update([x for x in v if isinstance(x, str) and x])
                elif isinstance(v, str) and v:
                    allowed.add(v)
            for tr, target in seed_puzzle.items():
                if not isinstance(target, list) or not target:
                    continue
                cur = puzzle.get(tr)
                if cur == target:
                    continue
                cur_list = cur if isinstance(cur, list) else ([cur] if isinstance(cur, str) and cur else [])
                cur_text = " ".join([x for x in cur_list if isinstance(x, str)])
                if not cur_text:
                    continue
                # 지금 값이 시드 문장 그대로(또는 시드 문장을 품은 형태)일 때만 새 포맷으로 바꿉니다.
                if (cur_text in allowed) or any(a in cur_text or cur_text in a for a in allowed):
                    new_puzzle[tr] = target
                    touched = True
            if touched:
                con.execute(
                    "UPDATE nextgen_lessons SET quiz_json=?, puzzle_json=?, updated_at=? WHERE id=?",
                    (
                        json.dumps(new_quiz, ensure_ascii=False),
                        json.dumps(new_puzzle, ensure_ascii=False),
                        iso(),
                        row["id"],
                    ),
                )
                changed += 1
        con.execute(
            "INSERT OR IGNORE INTO nextgen_migrations(key, at) VALUES(?,?)", (key, iso())
        )
        con.commit()
        return changed

    # 2026-12-18: 설교문이 아직 작성되지 않은 미래 주차 3건(2026-12-27 · 2027-01-03 · 2027-01-10)을
    # 시드에서 내렸습니다. 이전 시드로 운영 DB(nextgen_lessons)에 이미 들어가 있는 3주 행도
    # 서버가 뜬 뒤 처음 한 번만 정리합니다. 아이들의 활동 기록이 하나라도 남아 있는 행은
    # 지우지 않고 공개만 내립니다(과거 주차 ~ 2026-12-20 의 기록은 건드리지 않습니다).
    _UNWRITTEN_FUTURE_WEEKS = ("2026-12-27", "2027-01-03", "2027-01-10")

    def _cleanup_unwritten_future_weeks(con):
        key = "remove_unwritten_future_weeks_v1"
        if con.execute("SELECT 1 FROM nextgen_migrations WHERE key=?", (key,)).fetchone():
            return 0
        removed = 0
        for iso_date in _UNWRITTEN_FUTURE_WEEKS:
            rows = con.execute(
                "SELECT id FROM nextgen_lessons WHERE iso_date=?", (iso_date,)
            ).fetchall()
            for r in rows:
                lid = r["id"]
                activity = 0
                for table in (
                    "nextgen_course_done",
                    "nextgen_quiz_answers",
                    "nextgen_missions",
                    "nextgen_ladder_rounds",
                ):
                    activity += con.execute(
                        "SELECT COUNT(*) c FROM %s WHERE lesson_id=?" % table, (lid,)
                    ).fetchone()["c"]
                # 달란트 적립 키(dedupe)는 '종류:아이:주간' 또는 '종류:아이:주간:번호' 모양입니다.
                activity += con.execute(
                    "SELECT COUNT(*) c FROM nextgen_talents WHERE dedupe LIKE ? OR dedupe LIKE ?",
                    ("%:" + lid, "%:" + lid + ":%"),
                ).fetchone()["c"]
                if activity:
                    con.execute(
                        "UPDATE nextgen_lessons SET active=0, updated_at=? WHERE id=?", (iso(), lid)
                    )
                    continue
                con.execute("DELETE FROM nextgen_lessons WHERE id=?", (lid,))
                removed += 1
        con.execute(
            "INSERT OR IGNORE INTO nextgen_migrations(key, at) VALUES(?,?)", (key, iso())
        )
        con.commit()
        if removed:
            try:
                current_app.logger.info("nextgen: removed %d unwritten future week(s)", removed)
            except Exception:
                pass
        return removed

    def _seed_lessons(con):
        weeks = _load_seed_weeks()
        for i, w in enumerate(weeks):
            stage = w.get("stage") or {}
            con.execute(
                "INSERT OR IGNORE INTO nextgen_lessons(id,iso_date,date_label,sunday,title,en,passage,"
                "stage_n,stage_chip,stage_year,theme,verses_json,puzzle_json,quiz_json,mission_json,"
                "active,sort_no,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    w.get("id") or "w%d" % (i + 1),
                    w.get("iso") or "",
                    w.get("dateLabel") or "",
                    w.get("sunday") or "",
                    w.get("title") or "",
                    w.get("en") or "",
                    w.get("passage") or "",
                    int(stage.get("n") or 1),
                    stage.get("chip") or "",
                    stage.get("year") or "",
                    w.get("theme") or "",
                    json.dumps(w.get("verses") or [], ensure_ascii=False),
                    json.dumps(w.get("puzzle") or {}, ensure_ascii=False),
                    json.dumps(w.get("quiz") or {}, ensure_ascii=False),
                    json.dumps(w.get("mission") or {}, ensure_ascii=False),
                    1,
                    i,
                    iso(),
                    iso(),
                ),
            )
        con.commit()

    # ------------------------------------------------------------ 순 방문자 (Today N명)
    #
    # 새벽 말씀 앱(index.html)의 순 방문자와 같은 기준을 씀니다.
    #  · 점검 도구·봇·curl·X-No-Visit: 1·Headless 는 no_visit_request() 로 걸러 방문에 남기지 않습니다.
    #  · 방문자 구분은 브라우저마다 하나인 익명 키(shbtc_guest 쿠키 · X-Guest 헤더)입니다.
    #  · 같은 사람이 하루에 여러 번 들어와도 nextgen_visits 의 (day, guest_key) 한 줄만 남기고 views 만 늘립니다.
    #  · 새벽 말씀 앱(visit_logs)과 섮이지 않도록 /nextgen 전용 표(nextgen_visits)에만 상퇴합니다.

    def _ng_visit_gap_ok(stamp):
        """같은 방문자가 2분 안에 다시 열면 조회수(views)는 한 번만 세기 위한 검사."""
        try:
            import datetime as _dt
            t = _dt.datetime.fromisoformat((stamp or "").replace("Z", "+00:00"))
            return (_dt.datetime.now(_dt.timezone.utc) - t).total_seconds() >= 120
        except Exception:
            return True

    def _ng_record_visit(con):
        """지금 들어온 /nextgen 방문을 순 방문자 표에 남깁니다. 실패해도 화면에는 영향이 없습니다."""
        try:
            if no_visit_request():
                return
            key = guest_key(create=True)
            if not key:
                return
            day = today_str()
            stamp = iso()
            row = con.execute(
                "SELECT last_seen_at FROM nextgen_visits WHERE day=? AND guest_key=?", (day, key)
            ).fetchone()
            if row is None:
                con.execute(
                    "INSERT INTO nextgen_visits(day,guest_key,first_seen_at,last_seen_at,views) VALUES(?,?,?,?,1)",
                    (day, key, stamp, stamp),
                )
            else:
                con.execute(
                    "UPDATE nextgen_visits SET last_seen_at=?, views=views+? WHERE day=? AND guest_key=?",
                    (stamp, 1 if _ng_visit_gap_ok(row["last_seen_at"]) else 0, day, key),
                )
            con.commit()
        except Exception:
            pass

    def _ng_visit_stats(con):
        """오늘·전체·이번 달 순 방문자와 최근 7일 추이."""
        import datetime as _dt
        today = _dt.datetime.strptime(today_str(), "%Y-%m-%d").date()
        days = []
        for i in range(6, -1, -1):
            d = (today - _dt.timedelta(days=i)).strftime("%Y-%m-%d")
            c = con.execute("SELECT COUNT(*) c FROM nextgen_visits WHERE day=?", (d,)).fetchone()["c"]
            days.append({"date": d, "visitors": c})
        try:
            today_n = con.execute(
                "SELECT COUNT(*) c FROM nextgen_visits WHERE day=?", (today_str(),)
            ).fetchone()["c"]
            total = con.execute("SELECT COUNT(DISTINCT guest_key) c FROM nextgen_visits").fetchone()["c"]
            month_start = today.replace(day=1).strftime("%Y-%m-%d")
            month = con.execute(
                "SELECT COUNT(DISTINCT guest_key) c FROM nextgen_visits WHERE day>=?", (month_start,)
            ).fetchone()["c"]
        except Exception:
            today_n, total, month = 0, 0, 0
        return {"today": today_n, "total": total, "month": month, "days": days}

    def _phone_digits(raw):
        d = re.sub(r"[^0-9]", "", raw or "")
        if d.startswith("82") and len(d) > 10:
            d = "0" + d[2:]
        return d

    def _mask_phone(d):
        if len(d) < 7:
            return d
        return d[:3] + "-" + d[3:len(d) - 4] + "-" + d[-4:]

    def _mask_name(raw):
        """랭킹에 내려 줄 이름 — 서버에서 미리 가려, API 응답에 실제 이름이 남지 않게 합니다.

        1글자: 그대로 (철 → 철)
        2글자: 첫 글자 + * (양원 → 양*)
        3글자: 첫 글자 + * + 마지막 글자 (양혜연 → 양*연)
        4글자 이상: 가운데 2글자를 ** (선우은숙 → 선**숙, 남궁민수현 → 남**수현)
        """
        name = (raw or "").strip()
        n = len(name)
        if n <= 1:
            return name
        if n == 2:
            return name[0] + "*"
        if n == 3:
            return name[0] + "*" + name[2]
        mid = n // 2 - 1
        return name[:mid] + "**" + name[mid + 2:]

    def _token():
        return (request.headers.get("X-Nextgen") or request.args.get("ng") or "").strip()

    def _session(con):
        tok = _token()
        if not tok:
            return None, None, None
        s = con.execute("SELECT * FROM nextgen_sessions WHERE token=?", (tok,)).fetchone()
        if not s:
            return None, None, None
        fam = con.execute("SELECT * FROM nextgen_families WHERE id=?", (s["family_id"],)).fetchone()
        if not fam:
            return None, None, None
        return s, fam, tok

    def _need_family(con):
        s, fam, tok = _session(con)
        if not fam:
            return None, None, (jsonify(ok=False, code="need_login", message="가정으로 들어가 주세요."), 401)
        return s, fam, None

    def _children(con, family_id):
        rows = con.execute(
            "SELECT * FROM nextgen_children WHERE family_id=? ORDER BY sort_no, id", (family_id,)
        ).fetchall()
        return rows

    def _child_of_family(con, family_id, child_id=None):
        rows = _children(con, family_id)
        if not rows:
            return None
        if child_id:
            for r in rows:
                if int(r["id"]) == int(child_id):
                    return r
            return None
        return rows[0]

    def _balance(con, child_id):
        return con.execute(
            "SELECT COALESCE(SUM(amount),0) s FROM nextgen_talents WHERE child_id=?", (child_id,)
        ).fetchone()["s"]

    def _award(con, child_id, kind, label, amount, dedupe=None, actor="", also=None):
        """달란트 적립/차감. 같은 dedupe 가 이미 있으면 아무것도 하지 않고 0을 돌려줍니다.

        also: 예전에 쓰던 dedupe 모양(LIKE 패턴) 목록 — 코드를 고치기 전에 이미 적립된
              이력이 있어도 같은 달란트가 다시 쌓이지 않게 함께 확인합니다.
        동시에 같은 요청이 두 번 들어와도 UNIQUE(dedupe) 에 걸리므로 0을 돌려줍니다.
        """
        if dedupe:
            if con.execute("SELECT 1 FROM nextgen_talents WHERE dedupe=?", (dedupe,)).fetchone():
                return 0
        for pattern in also or ():
            if con.execute("SELECT 1 FROM nextgen_talents WHERE dedupe LIKE ?", (pattern,)).fetchone():
                return 0
        try:
            con.execute(
                "INSERT INTO nextgen_talents(child_id,kind,label,amount,dedupe,actor,created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (child_id, kind, label, amount, dedupe, actor, iso()),
            )
        except sqlite3.IntegrityError:
            # 같은 순간에 같은 적립이 먼저 들어갔습니다 — 이미 쌓였으니 이번 것은 없던 일로 합니다.
            return 0
        return amount

    # ------------------------------------------------------------ 주간 노출 규칙
    #  · 기본 활성 주간 : 오늘(Asia/Seoul) 기준 가장 최근에 지난(또는 오늘인) 주일
    #  · 아이 화면 : 지난 주간(2026-01-11 ~) 전부 + 다가오는 주일 최대 2개
    #    – 위쪽 주간 칩은 화면이 3개만 골라 보여 주고, 나머지 지난 주간은
    #      「📅 지난 말씀 선택」에서 고릅니다. (자료는 모두 내려 주고 화면에서 고릅니다.)
    #  · 아직 주일이 오지 않은 주간은 잠금 — 본문/퀴즈 대신 「N/M 주일 아침에 오픈 됩니다.」
    #  · 담임목사 관리자 화면에서는 전체 주간을 그대로 보여 줍니다.

    def _today_kst():
        import datetime as _dt

        return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).strftime("%Y-%m-%d")

    def _md(iso_date):
        """2026-12-20 → 12/20 (안내 문구용)"""
        try:
            return "%d/%d" % (int(iso_date[5:7]), int(iso_date[8:10]))
        except Exception:
            return iso_date or ""

    def _is_locked(iso_date):
        d = (iso_date or "").strip()
        return bool(d) and d > _today_kst()

    def _lock_note(iso_date):
        return "%s 주일 아침에 오픈 됩니다." % _md(iso_date)

    def _lesson_rows(con):
        return con.execute(
            "SELECT * FROM nextgen_lessons WHERE active=1 ORDER BY iso_date, sort_no"
        ).fetchall()

    def _week_window(con):
        """(보이는 주간 rows, 기본 활성 주간 row) — 보이는 주간은 최대 3개."""
        rows = _lesson_rows(con)
        today = _today_kst()
        past = [r for r in rows if (r["iso_date"] or "") <= today]
        future = [r for r in rows if (r["iso_date"] or "") > today]
        if past:
            base = past[-1]
            return [base] + future[:2], base
        # 아직 지난 주일 자료가 하나도 없으면 가장 가까운 주일을 기본으로 두고 잠급니다.
        return future[:3], (future[0] if future else None)

    def _visible_lessons(con):
        """아이 화면에 내려 줄 주간 — 지난 주간 전부 + 다가오는 주일(잠금) 최대 2개.

        2026년 1월부터 지난 주일 자료를 모두 내려, 아이·가정이 「📅 지난 말씀 선택」에서
        어느 주간이든 골라 그 주의 탐험(퀴즈·퍼즐·짝꿍 미션·주중 5단계)으로 돌아갈 수 있게 합니다.
        기본 활성 주간(가장 최근 지난 주일) 규칙은 _week_window 와 같습니다.
        """
        rows = _lesson_rows(con)
        today = _today_kst()
        past = [r for r in rows if (r["iso_date"] or "") <= today]
        future = [r for r in rows if (r["iso_date"] or "") > today]
        return past + future[:2]

    def _lesson_row(con, lesson_id):
        if lesson_id:
            row = con.execute("SELECT * FROM nextgen_lessons WHERE id=?", (lesson_id,)).fetchone()
            if row:
                return row
        visible, base = _week_window(con)
        if base:
            return base
        return visible[0] if visible else None

    def _lesson_public(row, today=None, lang="ko"):
        if not row:
            return None
        today = today or _today_kst()
        locked = bool(row["iso_date"]) and row["iso_date"] > today
        try:
            verses = json.loads(row["verses_json"] or "[]")
        except Exception:
            verses = []
        try:
            puzzle = json.loads(row["puzzle_json"] or "{}")
        except Exception:
            puzzle = {}
        try:
            quiz = json.loads(row["quiz_json"] or "{}")
        except Exception:
            quiz = {}
        try:
            mission = json.loads(row["mission_json"] or "{}")
        except Exception:
            mission = {}
        out = {
            "id": row["id"],
            "iso": row["iso_date"],
            "dateLabel": row["date_label"] or "",
            "sunday": row["sunday"] or "",
            "title": row["title"] or "",
            "en": row["en"] or "",
            "passage": row["passage"] or "",
            "stage": {"n": row["stage_n"] or 1, "chip": row["stage_chip"] or "", "year": row["stage_year"] or ""},
            "theme": row["theme"] or "",
            "verses": verses,
            "puzzle": puzzle,
            "quiz": quiz,
            "mission": mission,
            "active": bool(row["active"]),
            "locked": locked,
            "openNote": _lock_note(row["iso_date"]) if locked else "",
        }
        pg = _seed_pg_map().get(row["id"]) or _seed_pg_map().get("iso:" + (row["iso_date"] or ""))
        if pg:
            out["parentGuide"] = pg
        if lang == "en":
            out["enAll"] = _seed_en_map().get(row["id"]) or None
        return out

    def _stamp_lessons(con, child_id):
        rows = con.execute(
            "SELECT lesson_id FROM nextgen_course_done WHERE child_id=?"
            " GROUP BY lesson_id HAVING COUNT(DISTINCT course)>=3",
            (child_id,),
        ).fetchall()
        return [r["lesson_id"] for r in rows]

    def _norm_steps(raw, verified):
        """nextgen_missions.steps 를 지금의 5칸(1~5단계)으로 맞춥니다.

        · 새 기록은 5칸 그대로 씁니다.
        · 2026-12-17 이전에 쌓인 4칸 기록은 화면에서만 옮깁니다(DB 원본은 그대로).
          - 이미 인증까지 마친 주(`verified_at`)는 다섯 칸 모두 완료로 봅니다.
          - 아직인 주는 [읽기, 가족 나눔, (말씀 카드 뒤집기), 생활 미션, 감사 소감] 로 옮겨
            기존 3단계(생활 미션) 체크가 새 4단계로 이어지게 합니다.
        """
        if isinstance(raw, (list, tuple)):
            steps = list(raw)
        else:
            try:
                steps = json.loads(raw or "[]")
            except Exception:
                steps = []
        if not isinstance(steps, list):
            steps = []
        steps = [bool(x) for x in steps]
        if len(steps) < 4:
            steps = steps + [False] * (4 - len(steps))
        if verified:
            return [True, True, True, True, True]
        if len(steps) >= 5:
            return steps[:5]
        return [steps[0], steps[1], False, steps[2], steps[3]]

    def _progress(con, child_id):
        done = {}
        for r in con.execute(
            "SELECT lesson_id, course, created_at FROM nextgen_course_done WHERE child_id=?", (child_id,)
        ).fetchall():
            done.setdefault(r["lesson_id"], {"courses": {}, "quiz": {}})["courses"][r["course"]] = r["created_at"]
        for r in con.execute(
            "SELECT lesson_id, track, q_index, choice, correct FROM nextgen_quiz_answers WHERE child_id=?",
            (child_id,),
        ).fetchall():
            p = done.setdefault(r["lesson_id"], {"courses": {}, "quiz": {}})
            p["quiz"].setdefault(str(r["track"]), {})[str(r["q_index"])] = {
                "choice": r["choice"],
                "correct": bool(r["correct"]),
            }
        for r in con.execute(
            "SELECT lesson_id, steps, note, verified_at FROM nextgen_missions WHERE child_id=?", (child_id,)
        ).fetchall():
            p = done.setdefault(r["lesson_id"], {"courses": {}, "quiz": {}})
            try:
                steps = json.loads(r["steps"] or "[]")
            except Exception:
                steps = []
            p["mission"] = {
                "steps": _norm_steps(steps, bool(r["verified_at"])),
                "note": r["note"] or "",
                "paid": bool(r["verified_at"]),
                "verified_at": r["verified_at"] or "",
            }
        return done

    def _ladder_end(start, rungs):
        """출발 열(start)에서 가로줄을 따라 내려가 도착하는 열 번호.

        rungs: [(줄 번호, 왼쪽 열 번호), ...] — 열 n 과 n+1 을 잇는 가로줄.
        같은 줄에서 이웃한 가로줄은 만들지 않으므로(아래 _ladder_layout) 도착지가 겹치지 않습니다.
        """
        here = start
        pairs = {(int(r[0]), int(r[1])) for r in rungs if len(r) >= 2}
        for row in range(LADDER_ROWS):
            if (row, here) in pairs:
                here += 1
            elif (row, here - 1) in pairs:
                here -= 1
        return here

    def _ladder_layout():
        """(목적지 보상 배열, 가로줄 목록) — 한 판을 새로 만듭니다."""
        rng = secrets.SystemRandom()
        slots = list(LADDER_REWARDS)
        rng.shuffle(slots)
        rungs = []
        for row in range(LADDER_ROWS):
            col = 0
            while col < LADDER_COLS - 1:
                if rng.randrange(2):
                    rungs.append([row, col])
                    col += 2  # 이웃한 가로줄이 겹치지 않게 한 칸 띄웁니다
                else:
                    col += 1
        return slots, rungs

    def _bonus_dedupe(child_id, lesson_id):
        return "weekbonus:%s:%s" % (child_id, lesson_id)

    def _bonus_claimed(con, child_id, lesson_id):
        return bool(
            con.execute(
                "SELECT 1 FROM nextgen_talents WHERE dedupe=?",
                (_bonus_dedupe(child_id, lesson_id),),
            ).fetchone()
        )

    def _bonus_claimed_lessons(con, child_id):
        """이 아이가 사다리타기 보너스를 이미 받은 주일(lesson_id) 목록."""
        pref = "weekbonus:%s:" % child_id
        out = []
        for r in con.execute(
            "SELECT dedupe FROM nextgen_talents WHERE child_id=? AND dedupe LIKE ?",
            (child_id, pref + "%"),
        ).fetchall():
            d = r["dedupe"] or ""
            if d.startswith(pref) and d[len(pref):]:
                out.append(d[len(pref):])
        return out

    def _bonus_gate(con, child, lesson):
        """주일 3코스 + 주중 미션을 마쳤고 이번 주에 아직 안 받았는지 확인합니다.

        통과하면 None, 아니면 (jsonify(...), 상태 코드) 를 돌려줍니다.
        """
        done = con.execute(
            "SELECT COUNT(DISTINCT course) c FROM nextgen_course_done WHERE child_id=? AND lesson_id=?",
            (child["id"], lesson["id"]),
        ).fetchone()["c"]
        if int(done) < 3:
            return (
                jsonify(
                    ok=False,
                    code="need_sunday",
                    need="sunday",
                    done=int(done),
                    message="주일 성경탐험 3코스를 모두 마치면 받을 수 있어요.",
                ),
                409,
            )
        m = con.execute(
            "SELECT verified_at FROM nextgen_missions WHERE child_id=? AND lesson_id=?",
            (child["id"], lesson["id"]),
        ).fetchone()
        if not m or not m["verified_at"]:
            return (
                jsonify(
                    ok=False,
                    code="need_mission",
                    need="mission",
                    message="주중 말씀 미션을 먼저 마쳐 주세요.",
                ),
                409,
            )
        if _bonus_claimed(con, child["id"], lesson["id"]):
            return (
                jsonify(
                    ok=False,
                    code="already",
                    already=True,
                    message="이번 주 사다리타기 보너스는 이미 받았어요.",
                ),
                409,
            )
        return None

    def _talent_log(con, child_id, limit=60):
        rows = con.execute(
            "SELECT id, kind, label, amount, created_at FROM nextgen_talents WHERE child_id=?"
            " ORDER BY created_at DESC, id DESC LIMIT ?",
            (child_id, limit),
        ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "kind": r["kind"],
                    "label": r["label"],
                    "amount": r["amount"],
                    "ic": KIND_ICON.get(r["kind"], "🪙"),
                    "at": r["created_at"],
                }
            )
        return out

    def _ranking(con, child_id=None, limit=10):
        """🏆 달란트 랭킹 — 지금 보유한 달란트(적립 − 차감)가 많은 순서로 상위 10명.

        · 누적 획득량이 아니라 nextgen_talents 의 합계(교환 차감 포함)로 셉니다.
          담임목사님이 관리자 화면에서 달란트를 차감하면 그 즉시 순위가 바뀝니다.
        · 동점이면 최근 활동(마지막 달란트 기록)이 늦은 쪽, 그것도 같으면 등록순(id)입니다.
        · 이름은 _mask_name 으로 가려서 내려 주고, 아이 id 는 내보내지 않습니다(내 순위는 me 표시로만).
        · 아직 달란트가 0인 아이는 목록에 넣지 않습니다(모은 친구만 순위에 오릅니다).
        """
        rows = con.execute(
            "SELECT c.id, c.name, c.created_at,"
            " COALESCE(SUM(t.amount),0) AS bal,"
            " COALESCE(MAX(t.created_at),'') AS last_at"
            " FROM nextgen_children c LEFT JOIN nextgen_talents t ON t.child_id=c.id"
            " GROUP BY c.id"
            " ORDER BY bal DESC, last_at DESC, c.id ASC"
        ).fetchall()
        me_id = int(child_id) if child_id else None
        top = []
        my_rank = None
        my_balance = 0
        ranked = [r for r in rows if int(r["bal"]) > 0]
        for i, r in enumerate(ranked):
            rank = i + 1
            is_me = me_id is not None and int(r["id"]) == me_id
            if is_me:
                my_rank = rank
                my_balance = int(r["bal"])
            if rank <= limit:
                top.append(
                    {
                        "rank": rank,
                        "name": _mask_name(r["name"]),
                        "balance": int(r["bal"]),
                        "me": is_me,
                    }
                )
        if me_id is not None and my_rank is None:
            my_balance = int(_balance(con, me_id))
        return {
            "top": top,
            "my_rank": my_rank,
            "my_balance": int(my_balance),
            "count": len(ranked),
            "limit": limit,
        }

    def _week_total(con, child_id):
        import datetime as _dt

        cut = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=7)
        rows = con.execute(
            "SELECT COALESCE(SUM(amount),0) s FROM nextgen_talents WHERE child_id=? AND created_at>=?",
            (child_id, cut.replace(microsecond=0).isoformat().replace("+00:00", "Z")),
        ).fetchone()
        return rows["s"]

    def _family_public(con, fam):
        kids = [
            {"id": r["id"], "name": r["name"], "track": r["track"]}
            for r in _children(con, fam["id"])
        ]
        parent_name = ""
        if fam["parent_user_id"]:
            u = con.execute("SELECT name, position FROM users WHERE id=?", (fam["parent_user_id"],)).fetchone()
            if u:
                parent_name = u["name"]
        return {
            "id": fam["id"],
            "phone_masked": _mask_phone(fam["phone"]),
            "phone_digits": fam["phone"],
            "children": kids,
            "church_linked": bool(fam["parent_user_id"]),
            "parent_name": parent_name,
        }

    # ------------------------------------------------------------ 아이 화면 상태

    def _state(con, fam, child, tok, extra=None, lang="ko"):
        base = _week_window(con)[1]
        today = _today_kst()
        lessons = [_lesson_public(r, today, lang) for r in _visible_lessons(con)]
        stamps = _stamp_lessons(con, child["id"])
        data = {
            "family": _family_public(con, fam),
            "child": {"id": child["id"], "name": child["name"], "track": child["track"]},
            "lessons": lessons,
            "today": today,
            "default_lesson": base["id"] if base else "",
            "progress": _progress(con, child["id"]),
            "talents": {
                "balance": _balance(con, child["id"]),
                "week_total": _week_total(con, child["id"]),
                "log": _talent_log(con, child["id"]),
            },
            "stamps": {"count": len(stamps), "lessons": stamps},
            "week_bonus": {"claimed": _bonus_claimed_lessons(con, child["id"])},
            "ranking": _ranking(con, child["id"]),
            "rules": TALENT_RULES,
            "tracks": TRACKS,
        }
        if extra:
            data["last"] = extra
        return data

    def _touch(con, s, fam, child):
        t = iso()
        con.execute("UPDATE nextgen_sessions SET last_seen_at=? WHERE token=?", (t, s["token"]))
        con.execute("UPDATE nextgen_families SET last_seen_at=? WHERE id=?", (t, fam["id"]))
        if child:
            con.execute("UPDATE nextgen_children SET last_seen_at=? WHERE id=?", (t, child["id"]))
            con.execute("UPDATE nextgen_sessions SET child_id=? WHERE token=?", (child["id"], s["token"]))

    # ------------------------------------------------------------ 가정 시작 / 로그인

    def _code_locked(key):
        import time as _t

        nowt = _t.time()
        with _CODE_LOCK:
            arr = [x for x in _CODE_TRIES.get(key, []) if nowt - x < _CODE_WINDOW]
            _CODE_TRIES[key] = arr
            return len(arr) >= _CODE_LIMIT

    def _code_fail(key):
        import time as _t

        with _CODE_LOCK:
            _CODE_TRIES.setdefault(key, []).append(_t.time())

    @bp.post("/api/nextgen/start")
    def ng_start():
        con = get_db()
        _ensure(con)
        d = body_json()
        name = re.sub(r"\s+", " ", (d.get("name") or "")).strip()
        phone = _phone_digits(d.get("phone"))
        code = re.sub(r"[^0-9]", "", d.get("code") or "")
        if not NAME_RE.match(name):
            return jsonify(ok=False, code="bad_name", message="아이 이름을 한 글자 이상 적어 주세요."), 400
        if not PHONE_RE.match(phone):
            return jsonify(ok=False, code="bad_phone", message="부모님 전화번호를 정확히 적어 주세요."), 400
        if not CODE_RE.match(code):
            return jsonify(ok=False, code="bad_code", message="가족 확인 코드 4자리(숫자)를 정해 주세요."), 400

        key = "fam:%s" % phone
        if _code_locked(key):
            return jsonify(
                ok=False, code="too_many", message="가족 확인 코드를 여러 번 틀렸어요. 10분 뒤에 다시 시도해 주세요."
            ), 429

        fam = con.execute("SELECT * FROM nextgen_families WHERE phone=?", (phone,)).fetchone()
        is_new_family = False
        if fam is None:
            # 같은 전화번호로 어른 앱에 가입한 교인이 있으면 그 가정과 이어 줍니다.
            digits = re.sub(r"[^0-9]", "", phone)
            parent = con.execute(
                "SELECT id FROM users WHERE phone=? AND phone<>'' LIMIT 1", (digits,)
            ).fetchone()
            cur = con.execute(
                "INSERT INTO nextgen_families(phone,code,parent_user_id,created_at,last_seen_at)"
                " VALUES(?,?,?,?,?)",
                (phone, code, parent["id"] if parent else None, iso(), iso()),
            )
            fam = con.execute("SELECT * FROM nextgen_families WHERE id=?", (cur.lastrowid,)).fetchone()
            is_new_family = True
        elif fam["code"] != code:
            _code_fail(key)
            return jsonify(
                ok=False,
                code="wrong_code",
                message="이 전화번호로 등록된 가정의 가족 확인 코드 4자리와 달라요. 집에서 정한 코드를 확인해 주세요.",
            ), 403

        # 가정을 처음 만들 때 어른 앱에 없던 번호라도, 그 뒤 부모님이 교인으로 가입하셨다면 이어 줍니다.
        if not fam["parent_user_id"]:
            parent = con.execute("SELECT id FROM users WHERE phone=? AND phone<>'' LIMIT 1", (phone,)).fetchone()
            if parent:
                con.execute("UPDATE nextgen_families SET parent_user_id=? WHERE id=?", (parent["id"], fam["id"]))
                fam = con.execute("SELECT * FROM nextgen_families WHERE id=?", (fam["id"],)).fetchone()

        child = con.execute(
            "SELECT * FROM nextgen_children WHERE family_id=? AND name=?", (fam["id"], name)
        ).fetchone()
        is_new_child = False
        if child is None:
            n = con.execute(
                "SELECT COUNT(*) c FROM nextgen_children WHERE family_id=?", (fam["id"],)
            ).fetchone()["c"]
            track = int(d.get("track") or 0)
            if track not in (1, 2, 3):
                track = 2 if n else 2
            cur = con.execute(
                "INSERT INTO nextgen_children(family_id,name,track,sort_no,created_at,last_seen_at)"
                " VALUES(?,?,?,?,?,?)",
                (fam["id"], name, track, n, iso(), iso()),
            )
            child = con.execute("SELECT * FROM nextgen_children WHERE id=?", (cur.lastrowid,)).fetchone()
            is_new_child = True

        tok = secrets.token_urlsafe(28)
        con.execute(
            "INSERT INTO nextgen_sessions(token,family_id,child_id,created_at,last_seen_at) VALUES(?,?,?,?,?)",
            (tok, fam["id"], child["id"], iso(), iso()),
        )
        con.commit()
        return jsonify(
            ok=True,
            data=_state(
                con, fam, child, tok,
                {"is_new_family": is_new_family, "is_new_child": is_new_child},
                _req_lang(),
            ),
            token=tok,
        )

    @bp.post("/api/nextgen/select")
    def ng_select():
        """같은 가정 안에서 아이 전환·새 아이 추가."""
        con = get_db()
        _ensure(con)
        s, fam, err = _need_family(con)
        if err:
            return err
        d = body_json()
        child_id = d.get("child_id")
        child = _child_of_family(con, fam["id"], child_id)
        if not child:
            return jsonify(ok=False, code="not_child", message="이 가정의 아이가 아니에요."), 403
        _touch(con, s, fam, child)
        con.commit()
        return jsonify(ok=True, data=_state(con, fam, child, s["token"], None, _req_lang()))

    @bp.post("/api/nextgen/logout")
    def ng_logout():
        con = get_db()
        s, fam, tok = _session(con)
        if tok:
            con.execute("DELETE FROM nextgen_sessions WHERE token=?", (tok,))
            con.commit()
        return jsonify(ok=True)

    @bp.get("/api/nextgen/state")
    def ng_state():
        con = get_db()
        _ensure(con)
        s, fam, err = _need_family(con)
        if err:
            return err
        child = _child_of_family(con, fam["id"], request.args.get("child"))
        if not child:
            return jsonify(ok=False, code="no_child", message="아이를 먼저 등록해 주세요."), 400
        _touch(con, s, fam, child)
        con.commit()
        return jsonify(ok=True, data=_state(con, fam, child, s["token"], None, _req_lang()))

    # ------------------------------------------------------------ 게임 진행

    def _ctx(con, body):
        s, fam, err = _need_family(con)
        if err:
            return None, None, None, None, err
        child = _child_of_family(con, fam["id"], body.get("child_id") or request.args.get("child"))
        if not child:
            return None, None, None, None, (
                jsonify(ok=False, code="no_child", message="아이를 먼저 등록해 주세요."),
                400,
            )
        lesson = _lesson_row(con, body.get("lesson") or body.get("lesson_id"))
        if not lesson or not lesson["active"]:
            return None, None, None, None, (
                jsonify(ok=False, code="no_lesson", message="주일 자료가 아직 없습니다."),
                400,
            )
        # 아직 주일이 오지 않은 주간은 서버에서도 퀴즈·퍼즐·미션 제출을 막습니다.
        if _is_locked(lesson["iso_date"]):
            return None, None, None, None, (
                jsonify(
                    ok=False,
                    code="week_locked",
                    locked=True,
                    lesson_id=lesson["id"],
                    opens_on=lesson["iso_date"],
                    message=_lock_note(lesson["iso_date"]),
                ),
                403,
            )
        _touch(con, s, fam, child)
        return fam, child, lesson, s, None

    @bp.post("/api/nextgen/track")
    def ng_track():
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        track = int(d.get("track") or 0)
        if track not in (1, 2, 3):
            return jsonify(ok=False, code="bad_track", message="트랙을 다시 골라 주세요."), 400
        con.execute("UPDATE nextgen_children SET track=? WHERE id=?", (track, child["id"]))
        con.commit()
        child = con.execute("SELECT * FROM nextgen_children WHERE id=?", (child["id"],)).fetchone()
        return jsonify(ok=True, data=_state(con, fam, child, s["token"], None, _req_lang()))

    @bp.post("/api/nextgen/attend")
    def ng_attend():
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        got = _award(
            con,
            child["id"],
            "attend",
            "주일 오후 출석·참여",
            10,
            dedupe="attend:%s:%s" % (child["id"], lesson["id"]),
        )
        con.commit()
        return jsonify(ok=True, award=got, balance=_balance(con, child["id"]))

    @bp.post("/api/nextgen/quiz/answer")
    def ng_quiz_answer():
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        track = int(child["track"])
        try:
            quiz = json.loads(lesson["quiz_json"] or "{}")
            items = quiz.get(str(track)) or []
            qi = int(d.get("q_index"))
            choice = int(d.get("choice"))
            item = items[qi]
        except Exception:
            return jsonify(ok=False, code="bad_question", message="문제를 찾지 못했어요."), 400
        if choice < 0 or choice >= len(item.get("opts") or []):
            return jsonify(ok=False, code="bad_choice", message="보기를 다시 골라 주세요."), 400

        correct = 1 if choice == int(item.get("a") or 0) else 0
        prev = con.execute(
            "SELECT * FROM nextgen_quiz_answers WHERE child_id=? AND lesson_id=? AND track=? AND q_index=?",
            (child["id"], lesson["id"], track, qi),
        ).fetchone()
        # 주일 말씀 퀴즈를 이미 완료한 아이는, 트랙을 바꾸어 4·5번 문항을 새로 풀더라도
        # 퀴즈·콤보 달란트를 한 푼도 더 받지 않습니다. (트랙마다 문제 번호가 달라
        # 「아이+주일+문제 번호」 dedupe 만으로는 새 번호가 비어 보였습니다.)
        quiz_closed = bool(
            con.execute(
                "SELECT 1 FROM nextgen_course_done WHERE child_id=? AND lesson_id=? AND course='quiz'",
                (child["id"], lesson["id"]),
            ).fetchone()
        )
        # 퀴즈·콤보 달란트는 「아이 + 주일 + 문제 번호」로 한 번만 쌓습니다.
        # (예전에는 키에 트랙이 들어가, 트랙을 바꿔 같은 주일을 다시 풀면 또 쌓였습니다.)
        quiz_key = "quiz:%s:%s:%s" % (child["id"], lesson["id"], qi)
        quiz_old = ("quiz:%s:%s:%%:%s" % (child["id"], lesson["id"], qi),)
        combo_key = "combo:%s:%s:%s" % (child["id"], lesson["id"], qi)
        combo_old = ("combo:%s:%s:%%:%s" % (child["id"], lesson["id"], qi),)
        award = 0
        first_time = False
        if prev is None:
            try:
                con.execute(
                    "INSERT INTO nextgen_quiz_answers(child_id,lesson_id,track,q_index,choice,correct,created_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (child["id"], lesson["id"], track, qi, choice, correct, iso()),
                )
                first_time = True
            except sqlite3.IntegrityError:
                # 같은 순간 두 번 눌러 다른 요청이 먼저 기록했습니다.
                first_time = False
            if first_time and correct and not quiz_closed:
                award += _award(
                    con,
                    child["id"],
                    "quiz",
                    "말씀 퀴즈 정답",
                    2,
                    dedupe=quiz_key,
                    also=quiz_old,
                )
        elif not prev["correct"] and correct:
            con.execute(
                "UPDATE nextgen_quiz_answers SET choice=?, correct=1, created_at=? WHERE child_id=? AND lesson_id=?"
                " AND track=? AND q_index=?",
                (choice, iso(), child["id"], lesson["id"], track, qi),
            )
            if not quiz_closed:
                award += _award(
                    con,
                    child["id"],
                    "quiz",
                    "말씀 퀴즈 정답",
                    2,
                    dedupe=quiz_key,
                    also=quiz_old,
                )

        # 콤보: 이 트랙에서 이어서 맞힌 문제 수로 계산합니다 (서버가 셈).
        rows = con.execute(
            "SELECT q_index, correct FROM nextgen_quiz_answers WHERE child_id=? AND lesson_id=? AND track=?"
            " ORDER BY created_at, q_index",
            (child["id"], lesson["id"], track),
        ).fetchall()
        combo = 0
        for r in rows:
            combo = combo + 1 if r["correct"] else 0
        bonus = 0
        if correct and combo >= 3 and first_time and not quiz_closed:
            bonus = _award(
                con,
                child["id"],
                "combo",
                "퀴즈 콤보 보너스",
                1,
                dedupe=combo_key,
                also=combo_old,
            )
        con.commit()
        return jsonify(
            ok=True,
            correct=bool(correct),
            answer=int(item.get("a") or 0),
            why=item.get("why") or "",
            award=award + bonus,
            combo=combo,
            closed=quiz_closed,
            balance=_balance(con, child["id"]),
        )

    @bp.post("/api/nextgen/course/done")
    def ng_course_done():
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        course = (d.get("course") or "").strip()
        if course not in COURSE_IDS:
            return jsonify(ok=False, code="bad_course", message="코스를 찾지 못했어요."), 400

        existing = con.execute(
            "SELECT 1 FROM nextgen_course_done WHERE child_id=? AND lesson_id=? AND course=?",
            (child["id"], lesson["id"], course),
        ).fetchone()
        if not existing:
            try:
                con.execute(
                    "INSERT INTO nextgen_course_done(child_id,lesson_id,course,created_at) VALUES(?,?,?,?)",
                    (child["id"], lesson["id"], course, iso()),
                )
            except sqlite3.IntegrityError:
                # 같은 순간 두 번 눌러 다른 요청이 먼저 기록했습니다.
                pass

        award = 0
        perfect_award = 0
        perfect = bool(d.get("perfect"))
        if course == "puzzle":
            award += _award(
                con,
                child["id"],
                "puzzle",
                "말씀 순서 퍼즐 완성",
                10,
                dedupe="puzzle:%s:%s" % (child["id"], lesson["id"]),
            )
            # 한 번도 틀리지 않고 퍼즐을 다 맞히면 기본 10 + 보너스 10 = 2배
            if perfect:
                perfect_award += _award(
                    con,
                    child["id"],
                    "puzzle_perfect",
                    "말씀 순서 퍼즐 한 번에 완성 (2배)",
                    10,
                    dedupe="puzzle_perfect:%s:%s" % (child["id"], lesson["id"]),
                )
        if course == "quiz" and perfect and not existing:
            # 이 트랙의 모든 문제가 정답으로 기록되어 있을 때만 보너스를 줍니다.
            # (이미 퀴즈를 마친 주일에 트랙만 바꿔 다시 다 맞힌 경우는 보너스도 주지 않습니다.)
            try:
                q_quiz = json.loads(lesson["quiz_json"] or "{}")
                q_n = len(q_quiz.get(str(int(child["track"]))) or [])
            except Exception:
                q_n = 0
            q_ok = con.execute(
                "SELECT COUNT(*) c FROM nextgen_quiz_answers"
                " WHERE child_id=? AND lesson_id=? AND track=? AND correct=1",
                (child["id"], lesson["id"], int(child["track"])),
            ).fetchone()["c"]
            if q_n and q_ok >= q_n:
                # 이 주일 퀴즈로 모은 달란트(정답·콤보)를 그대로 한 번 더 → 정확히 2배
                earned_q = con.execute(
                    "SELECT COALESCE(SUM(amount),0) s FROM nextgen_talents"
                    " WHERE child_id=? AND (dedupe LIKE ? OR dedupe LIKE ?)",
                    (
                        child["id"],
                        "quiz:%s:%s:%%" % (child["id"], lesson["id"]),
                        "combo:%s:%s:%%" % (child["id"], lesson["id"]),
                    ),
                ).fetchone()["s"]
                bonus = int(earned_q) or q_n * 2
                perfect_award += _award(
                    con,
                    child["id"],
                    "quiz_perfect",
                    "말씀 퀴즈 한 번에 다 맞힘 (2배)",
                    bonus,
                    dedupe="quiz_perfect:%s:%s" % (child["id"], lesson["id"]),
                )
        if course == "buddy":
            award += _award(
                con,
                child["id"],
                "buddy",
                "짝꿍 미션 완성",
                10,
                dedupe="buddy:%s:%s" % (child["id"], lesson["id"]),
            )
            # 짝꿍 미션(도전자 + 힌트 도우미)을 함께 완성하면, 역할과 상관없이
            # 힌트 도우미 몫의 협동 보너스 +10 달란트를 함께 줍니다.
            # (같은 주일·같은 아이에게는 dedupe 로 한 번만 지급합니다.)
            award += _award(
                con,
                child["id"],
                "buddy_help",
                "짝꿍 미션 협동 보너스",
                10,
                dedupe="buddyhelp:%s:%s" % (child["id"], lesson["id"]),
            )

        stamp_award = 0
        complete = con.execute(
            "SELECT COUNT(DISTINCT course) c FROM nextgen_course_done WHERE child_id=? AND lesson_id=?",
            (child["id"], lesson["id"]),
        ).fetchone()["c"]
        stamps = _stamp_lessons(con, child["id"])
        if complete >= 3:
            stamp_award += _award(
                con,
                child["id"],
                "stamp",
                "오늘의 탐험 완주 스탬프",
                5,
                dedupe="stamp:%s:%s" % (child["id"], lesson["id"]),
            )
            if stamp_award and len(stamps) % 4 == 0:
                stamp_award += _award(
                    con,
                    child["id"],
                    "stamp4",
                    "네 주일 개근 보너스",
                    20,
                    dedupe="stamp4:%s:%s" % (child["id"], len(stamps)),
                )
        con.commit()
        return jsonify(
            ok=True,
            award=award + perfect_award + stamp_award,
            course_award=award,
            perfect_award=perfect_award,
            stamp_award=stamp_award,
            done=complete,
            stamps=len(stamps),
            balance=_balance(con, child["id"]),
        )

    # ------------------------------------------------------------ 주중 미션

    def _mission_row(con, child_id, lesson_id):
        r = con.execute(
            "SELECT * FROM nextgen_missions WHERE child_id=? AND lesson_id=?", (child_id, lesson_id)
        ).fetchone()
        if r:
            return r
        con.execute(
            "INSERT OR IGNORE INTO nextgen_missions(child_id,lesson_id,steps,note,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?)",
            (child_id, lesson_id, "[false,false,false,false,false]", "", iso(), iso()),
        )
        return con.execute(
            "SELECT * FROM nextgen_missions WHERE child_id=? AND lesson_id=?", (child_id, lesson_id)
        ).fetchone()

    @bp.post("/api/nextgen/mission/step")
    def ng_mission_step():
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        r = _mission_row(con, child["id"], lesson["id"])
        if r["verified_at"]:
            return jsonify(ok=True, paid=True, mission=_mission_payload(r))
        try:
            idx = int(d.get("step"))
        except Exception:
            idx = -1
        if idx not in (0, 1, 2, 3):
            return jsonify(ok=False, code="bad_step", message="1~4단계만 직접 체크할 수 있어요."), 400
        steps = _norm_steps(r["steps"], False)
        steps[idx] = bool(d.get("on"))
        con.execute(
            "UPDATE nextgen_missions SET steps=?, updated_at=? WHERE child_id=? AND lesson_id=?",
            (json.dumps(steps), iso(), child["id"], lesson["id"]),
        )
        con.commit()
        r = _mission_row(con, child["id"], lesson["id"])
        return jsonify(ok=True, paid=False, mission=_mission_payload(r))

    def _mission_payload(r):
        return {
            "steps": _norm_steps(r["steps"], bool(r["verified_at"])),
            "note": r["note"] or "",
            "paid": bool(r["verified_at"]),
            "verified_at": r["verified_at"] or "",
        }

    @bp.post("/api/nextgen/mission/note")
    def ng_mission_note():
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        note = (d.get("note") or "").strip()[:400]
        r = _mission_row(con, child["id"], lesson["id"])
        # 인증까지 마친 미션은 소감도 고치지 않습니다.
        # (트랙을 바꾸어 다시 들어와도 이번 주에 완료한 기록 그대로 둡니다.)
        if r["verified_at"]:
            return jsonify(ok=True, paid=True, note_locked=True, mission=_mission_payload(r))
        con.execute(
            "UPDATE nextgen_missions SET note=?, updated_at=? WHERE child_id=? AND lesson_id=?",
            (note, iso(), child["id"], lesson["id"]),
        )
        con.commit()
        return jsonify(ok=True, paid=False)

    @bp.post("/api/nextgen/mission/verify")
    def ng_mission_verify():
        """마지막 4단계 — 함께한 부모님이 전화번호 + 가족 확인 코드로 인증하면 +15 달란트."""
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        phone = _phone_digits(d.get("phone"))
        code = re.sub(r"[^0-9]", "", d.get("code") or "")
        if not PHONE_RE.match(phone) or not CODE_RE.match(code):
            return jsonify(
                ok=False, code="bad_input", message="부모님 전화번호와 가족 확인 코드 4자리를 적어 주세요."
            ), 400
        key = "mission:%s" % phone
        if _code_locked(key):
            return jsonify(
                ok=False, code="too_many", message="여러 번 맞지 않았어요. 10분 뒤에 다시 시도해 주세요."
            ), 429
        if phone != fam["phone"] or code != fam["code"]:
            _code_fail(key)
            return jsonify(
                ok=False, code="wrong_code", message="이 가정의 전화번호와 가족 확인 코드가 맞지 않아요."
            ), 403

        r = _mission_row(con, child["id"], lesson["id"])
        if r["verified_at"]:
            return jsonify(ok=True, paid=True, award=0, balance=_balance(con, child["id"]), mission=_mission_payload(r))
        steps = _mission_payload(r)["steps"]
        if not (steps[0] and steps[1] and steps[2] and steps[3]):
            return jsonify(
                ok=False, code="steps_left", message="1~4단계를 먼저 마쳐 주세요."
            ), 400
        note = (r["note"] or "").strip()
        if len(note) < 2:
            return jsonify(
                ok=False, code="need_note", message="5단계 — 오늘 나눈 감사·소감을 한 줄 적어 주세요."
            ), 400
        steps[4] = True
        con.execute(
            "UPDATE nextgen_missions SET steps=?, verified_at=?, updated_at=? WHERE child_id=? AND lesson_id=?",
            (json.dumps(steps), iso(), iso(), child["id"], lesson["id"]),
        )
        award = _award(
            con,
            child["id"],
            "mission",
            "주중 말씀 미션 완료",
            15,
            dedupe="mission:%s:%s" % (child["id"], lesson["id"]),
            actor="parent",
        )
        con.commit()
        r = _mission_row(con, child["id"], lesson["id"])
        return jsonify(ok=True, paid=True, award=award, balance=_balance(con, child["id"]), mission=_mission_payload(r))

    # ------------------------------------------------------------ 3단계 · 말씀 카드 뒤집기

    def _flip_dedupe(child_id, lesson_id):
        return "flip:%s:%s" % (child_id, lesson_id)

    def _flip_bonus(attempts):
        """8쌍을 모두 맞춘 시도 횟수 → 보너스 달란트 (13회부터는 0)."""
        return int(FLIP_BONUS.get(int(attempts), 0))

    @bp.post("/api/nextgen/mission/flip")
    def ng_mission_flip():
        """3단계 말씀 카드 뒤집기(16장/8쌍)를 다 맞췄을 때 — 3단계 완료 + 시도 횟수 보너스.

        · 시도(짝을 맞춰 보는 데 쓴 카드 두 장 = 1회)는 게임 화면이 세어 보냅니다.
          8쌍이므로 8회보다 적으면 있을 수 없는 값이라 받지 않습니다.
        · 보너스 달란트는 8회 +30 · 9회 +20 · 10회 +15 · 11회 +10 · 12회 +5,
          13회부터는 기본(+15)만 받습니다.
        · 한 주에 한 번만 적립합니다(dedupe=flip:아이:주일). 트랙을 바꾸거나 다시 풀어도
          같은 주에 또 쌓이지 않습니다.
        """
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        try:
            attempts = int(d.get("attempts"))
        except Exception:
            attempts = -1
        if attempts < FLIP_MIN_ATTEMPTS or attempts > FLIP_MAX_ATTEMPTS:
            return jsonify(
                ok=False,
                code="bad_attempts",
                message="시도 횟수를 확인하지 못했어요. 다시 한 번 놀아 주세요.",
            ), 400
        bonus = _flip_bonus(attempts)
        r = _mission_row(con, child["id"], lesson["id"])
        if r["verified_at"]:
            # 인증까지 마친 주에는 기록을 바꾸지 않고, 보너스도 더 쌓지 않습니다.
            return jsonify(
                ok=True,
                paid=True,
                steps_done=True,
                attempts=attempts,
                bonus=bonus,
                bonus_award=0,
                already=True,
                balance=_balance(con, child["id"]),
                mission=_mission_payload(r),
            )
        steps = _norm_steps(r["steps"], False)
        steps[2] = True
        con.execute(
            "UPDATE nextgen_missions SET steps=?, updated_at=? WHERE child_id=? AND lesson_id=?",
            (json.dumps(steps), iso(), child["id"], lesson["id"]),
        )
        con.commit()
        award = 0
        if bonus > 0:
            award = _award(
                con,
                child["id"],
                "flip",
                "말씀 카드 뒤집기 %d회 클리어" % attempts,
                bonus,
                dedupe=_flip_dedupe(child["id"], lesson["id"]),
                actor="child",
            )
            con.commit()
        r = _mission_row(con, child["id"], lesson["id"])
        return jsonify(
            ok=True,
            paid=False,
            steps_done=True,
            attempts=attempts,
            bonus=bonus,
            bonus_award=award,
            already=bool(bonus > 0 and award == 0),
            balance=_balance(con, child["id"]),
            mission=_mission_payload(r),
        )

    # ------------------------------------------------------------ 주일+주중 완주 보너스 (사다리타기)

    @bp.post("/api/nextgen/week/bonus")
    def ng_week_bonus_board():
        """사다리판을 내려 줍니다 — 5개 출발 · 5개 목적지(5/3/2/1/1 섞기).

        · 주일 3코스와 주중 미션을 모두 마친 아이에게만 열립니다.
        · 이미 이번 주 보너스를 받았으면 열지 않습니다(중복 적립 방지).
        · 같은 주일을 다시 열면 아직 쓰지 않은 판을 그대로 다시 내려 줍니다(새로고침에 흔들리지 않게).
        """
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        gate = _bonus_gate(con, child, lesson)
        if gate:
            return gate
        row = con.execute(
            "SELECT * FROM nextgen_ladder_rounds WHERE child_id=? AND lesson_id=? AND used_at IS NULL"
            " ORDER BY created_at DESC LIMIT 1",
            (child["id"], lesson["id"]),
        ).fetchone()
        if not row:
            slots, rungs = _ladder_layout()
            tok = secrets.token_urlsafe(18)
            con.execute(
                "INSERT INTO nextgen_ladder_rounds(token,child_id,lesson_id,slots_json,rungs_json,created_at)"
                " VALUES(?,?,?,?,?,?)",
                (
                    tok,
                    child["id"],
                    lesson["id"],
                    json.dumps(slots),
                    json.dumps(rungs),
                    iso(),
                ),
            )
            con.commit()
            row = con.execute("SELECT * FROM nextgen_ladder_rounds WHERE token=?", (tok,)).fetchone()
        try:
            slots = json.loads(row["slots_json"] or "[]")
            rungs = json.loads(row["rungs_json"] or "[]")
        except Exception:
            slots, rungs = list(LADDER_REWARDS), []
        return jsonify(
            ok=True,
            round=row["token"],
            slots=slots,
            rungs=rungs,
            cols=LADDER_COLS,
            rows=LADDER_ROWS,
        )

    @bp.post("/api/nextgen/week/bonus/claim")
    def ng_week_bonus_claim():
        """아이가 고른 출발 자리로 도착지를 서버가 계산해 보너스 달란트를 적립합니다.

        클라이언트가 보내는 것은 「출발 번호」와 「판 토큰」뿐이고, 지급액은 서버가 만든
        가로줄을 따라 계산한 도착지의 보상입니다. dedupe 로 한 주일에 한 번만 쌓입니다.
        """
        con = get_db()
        _ensure(con)
        d = body_json()
        fam, child, lesson, s, err = _ctx(con, d)
        if err:
            return err
        try:
            pick = int(d.get("pick"))
        except Exception:
            pick = -1
        if pick < 0 or pick >= LADDER_COLS:
            return jsonify(ok=False, code="bad_pick", message="출발 자리를 다시 골라 주세요."), 400
        balance = _balance(con, child["id"])
        # 이미 이번 주 보너스를 받았으면(새로고침·두 번 누름) 아무것도 더 쌓지 않습니다.
        if _bonus_claimed(con, child["id"], lesson["id"]):
            return jsonify(
                ok=True,
                already=True,
                award=0,
                balance=balance,
                message="이번 주 사다리타기 보너스는 이미 받았어요.",
            )
        gate = _bonus_gate(con, child, lesson)
        if gate:
            return gate
        tok = (d.get("round") or "").strip()
        row = con.execute(
            "SELECT * FROM nextgen_ladder_rounds WHERE token=? AND child_id=? AND lesson_id=?",
            (tok, child["id"], lesson["id"]),
        ).fetchone()
        if not row:
            return jsonify(
                ok=False, code="no_round", message="사다리판이 만료되었어요. 다시 열어 주세요."
            ), 409
        try:
            slots = json.loads(row["slots_json"] or "[]")
            rungs = json.loads(row["rungs_json"] or "[]")
        except Exception:
            slots, rungs = list(LADDER_REWARDS), []
        end = _ladder_end(pick, rungs)
        if not (0 <= end < len(slots)):
            end = 0
        amount = int(slots[end]) if slots else 1
        amount = amount if amount in (1, 2, 3, 5) else 1
        got = _award(
            con,
            child["id"],
            "weekbonus",
            "주일+주중 완주 보너스 (사다리타기)",
            amount,
            dedupe=_bonus_dedupe(child["id"], lesson["id"]),
            actor="ladder",
        )
        if got:
            con.execute(
                "UPDATE nextgen_ladder_rounds SET used_at=? WHERE token=?", (iso(), tok)
            )
        con.commit()
        return jsonify(
            ok=True,
            award=got,
            amount=amount,
            slot=end,
            pick=pick,
            slots=slots,
            already=not bool(got),
            balance=_balance(con, child["id"]),
        )

    # ------------------------------------------------------------ 담임목사 관리자

    def _admin_token():
        return (
            request.headers.get("X-Nextgen-Admin")
            or request.headers.get("X-Token")
            or ""
        ).strip()

    def _admin_user(con):
        tok = _admin_token()
        if not tok:
            return None
        u = con.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?", (tok,)
        ).fetchone()
        if not u:
            return None
        if (u["role"] or "") != "pastor" and (u["username"] or "") != pastor_username:
            return None
        return u

    def _need_admin(con):
        u = _admin_user(con)
        if not u:
            return None, (
                jsonify(ok=False, code="need_admin", message="담임목사 계정으로 로그인해 주세요."),
                401,
            )
        return u, None

    @bp.get("/api/nextgen/whoami")
    def ng_whoami():
        con = get_db()
        _ensure(con)
        u = _admin_user(con)
        if not u:
            return jsonify(ok=True, pastor=False)
        return jsonify(ok=True, pastor=True, name=u["name"], username=u["username"])

    @bp.post("/api/nextgen/admin/login")
    def ng_admin_login():
        con = get_db()
        _ensure(con)
        d = body_json()
        ident = (d.get("username") or "").strip()
        pw = (d.get("password") or "").strip()
        if not ident or not pw:
            return jsonify(ok=False, code="missing", message="아이디와 비밀번호를 적어 주세요."), 400
        digits = _phone_digits(ident)
        row = con.execute(
            "SELECT * FROM users WHERE username=? OR (phone=? AND phone<>'')", (ident, digits)
        ).fetchone()
        if not row or not check_pw(pw, row["pw_hash"], row["pw_salt"]):
            return jsonify(ok=False, code="bad_credentials", message="아이디 또는 비밀번호가 맞지 않아요."), 401
        if (row["role"] or "") != "pastor" and (row["username"] or "") != pastor_username:
            return jsonify(ok=False, code="not_admin", message="담임목사 계정만 관리할 수 있어요."), 403
        tok = secrets.token_urlsafe(32)
        con.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)", (tok, row["id"], iso()))
        con.commit()
        return jsonify(ok=True, token=tok, name=row["name"], username=row["username"])

    @bp.get("/api/nextgen/admin/overview")
    def ng_admin_overview():
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err
        fams = con.execute("SELECT * FROM nextgen_families ORDER BY id").fetchall()
        out = []
        total_kids = 0
        for f in fams:
            kids = []
            for c in _children(con, f["id"]):
                total_kids += 1
                done = con.execute(
                    "SELECT COUNT(*) c FROM nextgen_course_done WHERE child_id=?", (c["id"],)
                ).fetchone()["c"]
                missions = con.execute(
                    "SELECT COUNT(*) c FROM nextgen_missions WHERE child_id=? AND verified_at IS NOT NULL",
                    (c["id"],),
                ).fetchone()["c"]
                kids.append(
                    {
                        "id": c["id"],
                        "name": c["name"],
                        "track": c["track"],
                        "track_name": TRACKS.get(c["track"], TRACKS[2])["full"],
                        "balance": _balance(con, c["id"]),
                        "courses_done": done,
                        "stamps": len(_stamp_lessons(con, c["id"])),
                        "missions_done": missions,
                        "last_seen_at": c["last_seen_at"] or "",
                    }
                )
            out.append(
                {
                    "id": f["id"],
                    "phone_masked": _mask_phone(f["phone"]),
                    "phone_digits": f["phone"],
                    "church_linked": bool(f["parent_user_id"]),
                    "created_at": f["created_at"],
                    "children": kids,
                }
            )
        lessons = [
            {
                "id": r["id"],
                "iso": r["iso_date"],
                "title": r["title"],
                "passage": r["passage"],
                "active": bool(r["active"]),
            }
            for r in con.execute("SELECT * FROM nextgen_lessons ORDER BY iso_date, sort_no").fetchall()
        ]
        recent = con.execute(
            "SELECT t.id, t.child_id, c.name, t.kind, t.label, t.amount, t.created_at"
            " FROM nextgen_talents t JOIN nextgen_children c ON c.id=t.child_id"
            " ORDER BY t.created_at DESC, t.id DESC LIMIT 25"
        ).fetchall()
        return jsonify(
            ok=True,
            data={
                "pastor": u["name"],
                "families": out,
                "family_count": len(out),
                "child_count": total_kids,
                "lessons": lessons,
                "recent": [
                    {
                        "id": r["id"],
                        "child_id": r["child_id"],
                        "child_name": r["name"],
                        "kind": r["kind"],
                        "label": r["label"],
                        "amount": r["amount"],
                        "at": r["created_at"],
                    }
                    for r in recent
                ],
                "tracks": TRACKS,
                "visitors": _ng_visit_stats(con),
            },
        )

    @bp.get("/api/nextgen/admin/talent-audit")
    def ng_admin_talent_audit():
        """달란트 이중 적립 점검 (읽기만 — 담임목사만).

        예전 코드는 퀴즈·콤보 적립 키에 트랙(새싹·줄기·열매)이 들어 있어,
        트랙을 바꿔 같은 주일을 다시 풀면 달란트가 한 번 더 쌓일 수 있었습니다.
        여기서는 그렇게 같은 자리에 두 번 이상 쌓인 기록이 있는지 보여 줍니다.
        (아무것도 고치거나 지우지 않습니다.)
        """
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err

        def norm(kind, key):
            """quiz:5:w12:2:0(예전 키)과 quiz:5:w12:0(지금 키)을 같은 자리로 묶습니다."""
            parts = (key or "").split(":")
            if kind in ("quiz", "combo") and parts and parts[0] == kind:
                if len(parts) == 5:  # 아이:주일:트랙:문제 -> 아이:주일:문제
                    return ":".join([parts[0], parts[1], parts[2], parts[4]])
            return key or ""

        groups = {}
        rows = con.execute(
            "SELECT t.child_id, c.name, t.kind, t.dedupe, t.amount, t.created_at"
            " FROM nextgen_talents t JOIN nextgen_children c ON c.id=t.child_id"
            " WHERE t.dedupe IS NOT NULL AND t.dedupe != '' AND t.amount > 0"
            " ORDER BY t.id"
        ).fetchall()
        for r in rows:
            k = (r["child_id"], r["kind"], norm(r["kind"], r["dedupe"]))
            g = groups.setdefault(k, {"count": 0, "total": 0, "name": r["name"], "keys": [], "at": []})
            g["count"] += 1
            g["total"] += r["amount"]
            g["keys"].append(r["dedupe"])
            g["at"].append(r["created_at"])
        duplicates = []
        for (child_id, kind, key), g in groups.items():
            if g["count"] > 1:
                duplicates.append(
                    {
                        "child_id": child_id,
                        "child_name": g["name"],
                        "kind": kind,
                        "key": key,
                        "count": g["count"],
                        "total": g["total"],
                        "extra": g["total"] - (g["total"] // g["count"]),
                        "at": g["at"],
                    }
                )
        duplicates.sort(key=lambda d: (-d["extra"], d["child_id"]))

        kids = []
        for c in con.execute("SELECT id, name, track FROM nextgen_children ORDER BY id").fetchall():
            by_kind = {}
            for r in con.execute(
                "SELECT kind, COUNT(*) c, COALESCE(SUM(amount),0) s FROM nextgen_talents"
                " WHERE child_id=? GROUP BY kind",
                (c["id"],),
            ).fetchall():
                by_kind[r["kind"]] = {"count": r["c"], "sum": r["s"]}
            kids.append(
                {
                    "id": c["id"],
                    "name": c["name"],
                    "track": c["track"],
                    "balance": _balance(con, c["id"]),
                    "by_kind": by_kind,
                }
            )
        return jsonify(
            ok=True,
            data={
                "checked_rows": len(rows),
                "child_count": len(kids),
                "duplicate_groups": len(duplicates),
                "duplicates": duplicates,
                "children": kids,
                "note": "같은 자리에 두 번 이상 쌓인 기록만 보여 줍니다. 이 화면은 아무것도 고치지 않습니다.",
            },
        )

    @bp.post("/api/nextgen/admin/redeem")
    def ng_admin_redeem():
        """달란트를 상품으로 교환한 만큼 차감합니다 (담임목사만)."""
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err
        d = body_json()
        try:
            child_id = int(d.get("child_id"))
            amount = int(d.get("amount"))
        except Exception:
            return jsonify(ok=False, code="bad_input", message="아이와 차감할 달란트를 골라 주세요."), 400
        reason = re.sub(r"\s+", " ", (d.get("reason") or "")).strip()[:60]
        if amount <= 0:
            return jsonify(ok=False, code="bad_amount", message="차감할 달란트는 1개 이상이어야 해요."), 400
        if not reason:
            return jsonify(ok=False, code="need_reason", message="교환 사유를 적어 주세요."), 400
        child = con.execute("SELECT * FROM nextgen_children WHERE id=?", (child_id,)).fetchone()
        if not child:
            return jsonify(ok=False, code="no_child", message="아이를 찾지 못했어요."), 404
        balance = _balance(con, child_id)
        if amount > balance:
            return jsonify(
                ok=False,
                code="insufficient",
                message="%s 어린이의 남은 달란트는 %d개예요. 그보다 많이 차감할 수 없어요." % (child["name"], balance),
                balance=balance,
            ), 400
        cur = con.execute(
            "INSERT INTO nextgen_talents(child_id,kind,label,amount,dedupe,actor,created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (child_id, "exchange", reason, -amount, None, "admin:%s" % u["username"], iso()),
        )
        con.commit()
        return jsonify(
            ok=True,
            id=cur.lastrowid,
            balance=_balance(con, child_id),
            message="%s 어린이 달란트 %d개를 「%s」로 차감했어요." % (child["name"], amount, reason),
        )

    @bp.post("/api/nextgen/admin/redeem/undo")
    def ng_admin_redeem_undo():
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err
        d = body_json()
        try:
            tid = int(d.get("id"))
        except Exception:
            return jsonify(ok=False, code="bad_input", message="되돌릴 기록을 골라 주세요."), 400
        row = con.execute("SELECT * FROM nextgen_talents WHERE id=?", (tid,)).fetchone()
        if not row or row["kind"] != "exchange":
            return jsonify(ok=False, code="not_exchange", message="달란트 교환 기록만 되돌릴 수 있어요."), 400
        con.execute("DELETE FROM nextgen_talents WHERE id=?", (tid,))
        con.commit()
        return jsonify(ok=True, balance=_balance(con, row["child_id"]), message="교환 기록을 되돌렸어요.")

    @bp.post("/api/nextgen/admin/child/delete")
    def ng_admin_child_delete():
        """아이 한 명을 지웁니다 (담임목사만). 잘못 만든 계정이나 시험용 가정을 정리할 때 씁니다."""
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err
        d = body_json()
        try:
            child_id = int(d.get("child_id"))
        except Exception:
            return jsonify(ok=False, code="bad_input", message="지울 아이를 골라 주세요."), 400
        child = con.execute("SELECT * FROM nextgen_children WHERE id=?", (child_id,)).fetchone()
        if not child:
            return jsonify(ok=False, code="no_child", message="아이를 찾지 못했어요."), 404
        fam_id = child["family_id"]
        for table in (
            "nextgen_talents",
            "nextgen_quiz_answers",
            "nextgen_course_done",
            "nextgen_missions",
            "nextgen_ladder_rounds",
        ):
            con.execute("DELETE FROM %s WHERE child_id=?" % table, (child_id,))
        con.execute("DELETE FROM nextgen_sessions WHERE child_id=?", (child_id,))
        con.execute("DELETE FROM nextgen_children WHERE id=?", (child_id,))
        left = con.execute(
            "SELECT COUNT(*) c FROM nextgen_children WHERE family_id=?", (fam_id,)
        ).fetchone()["c"]
        if not left:
            con.execute("DELETE FROM nextgen_sessions WHERE family_id=?", (fam_id,))
            con.execute("DELETE FROM nextgen_families WHERE id=?", (fam_id,))
        con.commit()
        return jsonify(
            ok=True,
            family_removed=not bool(left),
            message="%s 어린이 기록을 지웠어요.%s" % (
                child["name"],
                " 남은 아이가 없어 가정도 함께 정리했습니다." if not left else "",
            ),
        )

    @bp.post("/api/nextgen/admin/child/reset")
    def ng_admin_child_reset():
        """아이 한 명의 진행 상황과 달란트만 0으로 되돌립니다 (담임목사만).

        nextgen_talents·nextgen_quiz_answers·nextgen_course_done·nextgen_missions 만 지우고,
        아이·가정·세션은 그대로 두어 목사님 기기에서 새로고침하면 바로 0 달란트로 다시 테스트할 수 있어요.
        """
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err
        d = body_json()
        try:
            child_id = int(d.get("child_id"))
        except Exception:
            return jsonify(ok=False, code="bad_input", message="초기화할 아이를 골라 주세요."), 400
        child = con.execute("SELECT * FROM nextgen_children WHERE id=?", (child_id,)).fetchone()
        if not child:
            return jsonify(ok=False, code="no_child", message="아이를 찾지 못했어요."), 404
        for table in (
            "nextgen_talents",
            "nextgen_quiz_answers",
            "nextgen_course_done",
            "nextgen_missions",
            "nextgen_ladder_rounds",
        ):
            con.execute("DELETE FROM %s WHERE child_id=?" % table, (child_id,))
        con.commit()
        return jsonify(ok=True, message="%s 어린이의 진행 상황과 달란트를 초기화했어요." % child["name"])

    @bp.post("/api/nextgen/admin/lesson")
    def ng_admin_lesson():
        """새 주간 본문을 더하거나 기존 주간을 고칩니다 (담임목사만)."""
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err
        d = body_json()
        title = (d.get("title") or "").strip()[:80]
        passage = (d.get("passage") or "").strip()[:60]
        iso_date = (d.get("iso") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", iso_date):
            return jsonify(ok=False, code="bad_date", message="주일 날짜를 2027-01-17 처럼 적어 주세요."), 400
        if not title or not passage:
            return jsonify(ok=False, code="missing", message="제목과 본문을 적어 주세요."), 400

        lid = (d.get("id") or "").strip()
        row = con.execute("SELECT * FROM nextgen_lessons WHERE id=?", (lid,)).fetchone() if lid else None
        if row is None:
            lid = "w" + iso_date.replace("-", "")
            row = con.execute("SELECT * FROM nextgen_lessons WHERE id=?", (lid,)).fetchone()

        base = None
        if row is None and d.get("copy_from"):
            base = con.execute("SELECT * FROM nextgen_lessons WHERE id=?", (d.get("copy_from"),)).fetchone()

        def pick(key, default=""):
            v = d.get(key)
            return (v if isinstance(v, str) else default).strip()

        verses = base["verses_json"] if base else "[]"
        if isinstance(d.get("verses"), list):
            verses = json.dumps(d["verses"], ensure_ascii=False)
        elif pick("verses_text"):
            arr = []
            for line in pick("verses_text").split("\n"):
                line = line.strip()
                if not line:
                    continue
                m = re.match(r"^(\d+)\s*[|.)]?\s*(.+)$", line)
                if m:
                    arr.append({"n": m.group(1), "t": m.group(2)})
                else:
                    arr.append({"n": str(len(arr) + 1), "t": line})
            verses = json.dumps(arr, ensure_ascii=False)
        puzzle = base["puzzle_json"] if base else "{}"
        quiz = base["quiz_json"] if base else "{}"
        mission = base["mission_json"] if base else "{}"
        if isinstance(d.get("quiz"), dict):
            quiz = json.dumps(d["quiz"], ensure_ascii=False)
        if isinstance(d.get("puzzle"), dict):
            puzzle = json.dumps(d["puzzle"], ensure_ascii=False)
        if isinstance(d.get("mission"), dict):
            mission = json.dumps(d["mission"], ensure_ascii=False)
        stage_n = d.get("stage_n")
        try:
            stage_n = int(stage_n)
        except Exception:
            stage_n = (base["stage_n"] if base else 4)
        if stage_n not in range(1, 10):
            stage_n = 4
        stage_chip = pick("stage_chip") or (base["stage_chip"] if base else "")
        stage_year = pick("stage_year") or iso_date[:4]

        if row is None:
            n = con.execute("SELECT COALESCE(MAX(sort_no),0)+1 s FROM nextgen_lessons").fetchone()["s"]
            con.execute(
                "INSERT INTO nextgen_lessons(id,iso_date,date_label,sunday,title,en,passage,stage_n,stage_chip,"
                "stage_year,theme,verses_json,puzzle_json,quiz_json,mission_json,active,sort_no,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    lid,
                    iso_date,
                    pick("date_label") or "%s년 %s월 %s일 (주일)" % (iso_date[:4], int(iso_date[5:7]), int(iso_date[8:10])),
                    pick("sunday") or (base["sunday"] if base else "주일"),
                    title,
                    pick("en") or (base["en"] if base else ""),
                    passage,
                    stage_n,
                    stage_chip or "%d단계" % stage_n,
                    stage_year,
                    pick("theme") or (base["theme"] if base else ""),
                    verses,
                    puzzle,
                    quiz,
                    mission,
                    1 if d.get("active", 1) else 0,
                    n,
                    iso(),
                    iso(),
                ),
            )
        else:
            con.execute(
                "UPDATE nextgen_lessons SET iso_date=?, title=?, passage=?, theme=?, stage_n=?, stage_chip=?,"
                " verses_json=?, quiz_json=?, puzzle_json=?, updated_at=? WHERE id=?",
                (
                    iso_date,
                    title,
                    passage,
                    pick("theme") or row["theme"],
                    stage_n,
                    stage_chip or row["stage_chip"],
                    verses,
                    quiz,
                    puzzle,
                    iso(),
                    row["id"],
                ),
            )
            lid = row["id"]
        con.commit()
        return jsonify(ok=True, id=lid)

    @bp.post("/api/nextgen/admin/lesson/toggle")
    def ng_admin_lesson_toggle():
        con = get_db()
        _ensure(con)
        u, err = _need_admin(con)
        if err:
            return err
        d = body_json()
        lid = (d.get("id") or "").strip()
        row = con.execute("SELECT * FROM nextgen_lessons WHERE id=?", (lid,)).fetchone()
        if not row:
            return jsonify(ok=False, code="no_lesson", message="주간 자료를 찾지 못했어요."), 404
        con.execute("UPDATE nextgen_lessons SET active=? WHERE id=?", (0 if row["active"] else 1, lid))
        con.commit()
        return jsonify(ok=True, active=not bool(row["active"]))

    # ------------------------------------------------------------ 페이지 · 폰트

    @bp.get("/nextgen", strict_slashes=False)
    def ng_page():
        # 화면을 여는 순간을 순 방문자(Today N명)에 남깁니다.
        try:
            con = get_db()
            _ensure(con)
            _ng_record_visit(con)
        except Exception:
            pass
        resp = send_from_directory(base_dir, "nextgen.html")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @bp.get("/api/nextgen/load")
    def ng_load():
        """화면을 열 때 필요한 가벼운 값 — 오늘·전체 순 방문자와 최근 7일 추이."""
        con = get_db()
        _ensure(con)
        _ng_record_visit(con)
        return jsonify(ok=True, data=_ng_visit_stats(con))

    @bp.get("/api/nextgen/visits")
    def ng_visits():
        con = get_db()
        _ensure(con)
        return jsonify(ok=True, data=_ng_visit_stats(con))

    @bp.get("/api/nextgen/ranking")
    def ng_ranking():
        """🏆 달란트 랭킹만 따로 — MY 달란트 탭을 열 때마다 새로 불러 순위를 바로 맞춥니다.

        가정으로 들어온 아이만 볼 수 있고, 이름은 이미 가려진 채로 나갑니다.
        """
        con = get_db()
        _ensure(con)
        s, fam, err = _need_family(con)
        if err:
            return err
        child = _child_of_family(con, fam["id"], request.args.get("child"))
        if not child:
            return jsonify(ok=False, code="no_child", message="아이를 먼저 등록해 주세요."), 400
        return jsonify(ok=True, data=_ranking(con, child["id"]))

    @bp.get("/nextgen/fonts/<filename>")
    def ng_font(filename):
        if filename not in NG_FONTS:
            return jsonify(ok=False, code="not_found", message="글꼴을 찾지 못했습니다."), 404
        resp = send_from_directory(font_dir, filename, mimetype="font/woff2")
        resp.headers["Cache-Control"] = "public, max-age=2592000"
        return resp

    asset_dir = os.path.join(base_dir, "assets")

    @bp.get("/nextgen/assets/<filename>")
    def ng_asset(filename):
        if filename not in ("nextgen-jesus-kids.webp", "nextgen-mascot-banner.webp"):
            return jsonify(ok=False, code="not_found", message="파일을 찾지 못했습니다."), 404
        resp = send_from_directory(asset_dir, filename, mimetype="image/webp")
        resp.headers["Cache-Control"] = "public, max-age=2592000"
        return resp

    return bp

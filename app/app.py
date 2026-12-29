"""FEM LAB PAYROLL v0.4.0 — 교수님 1인 전용 로컬 버전.

서버는 이 PC(127.0.0.1)에서만 열립니다. 다른 PC는 등록한 Tailscale 주소로만 접속하며,
교수님과 교수님이 등록한 사용자가 각자의 인증번호로 들어옵니다.
인건비·과제·연구원 데이터 및 계산 규칙은 이전 버전과 동일하게 유지합니다.
"""
from __future__ import annotations
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import unicodedata
import sqlite3
import threading
import zipfile
from contextvars import ContextVar
from contextlib import contextmanager, asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Depends, UploadFile, File, Form
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.formatting.rule import CellIsRule

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get('LABPAY_DATA_DIR', str(HERE / 'data')))
DB_PATH = Path(os.environ.get('LABPAY_DB', str(DATA_DIR / 'payroll.sqlite3')))
UPLOAD_DIR = DATA_DIR / 'attachments'
COOKIE = 'labpay_local_session'
PROFESSOR_NAME = '교수님'
START_MONTH = '2026-09'  # archived records and initial wage policy remain intact
OPERATIONS_START_MONTH = '2027-01'  # first month for new payroll calculations and allocations
MAX_UPLOAD = 12 * 1024 * 1024
TRACKS = ('MASTER', 'LINKED_MASTER', 'DOCTOR')
DEPTS = ('EE', 'IE')
KINDS = ('NATIONAL', 'COMPANY', 'OTHER', 'INSTITUTION', 'BK', 'STIPEND')
KIND_LABELS = {'NATIONAL':'국가과제','COMPANY':'기업과제','OTHER':'기타','INSTITUTION':'기관계정 균등지급',
               'BK':'BK 사업 장학금','STIPEND':'스타이펜드'}
ASSIGNMENT_ROLES = ('LEAD', 'PARTICIPANT', 'INTERN')
BASE_RATES = {'EE': {'MASTER': 500000, 'LINKED_MASTER': 800000, 'DOCTOR': 1500000},
              'IE': {'MASTER': 700000, 'LINKED_MASTER': 1000000, 'DOCTOR': 2500000}}
ROLE_RATES = {'LEAD': 600000, 'PARTICIPANT': 300000}
NATIONAL_LIMIT = {'MASTER': 2200000, 'LINKED_MASTER': 2200000, 'DOCTOR': 3000000}
INTERN_DEFAULT_KRW = 500000  # entry-preparation wage for each of two pre-admission months
INTERN_END_MONTH = '2027-03'  # from this month on, the pre-admission wage no longer exists
# Doctoral students selected for the NRF research scholarship use their own default base.
NRF_TRACK = 'DOCTOR_NRF'
RATE_TRACKS = TRACKS + (NRF_TRACK,)
NRF_RATES = {'EE': 500000, 'IE': 1500000}
# Per-person base-pay settings -> academic stages in which each applies.
BASE_SETTINGS = {'NRF': ('연구재단 연구장려금 선정', ('DOCTOR',)),
                 'TALENT': ('이공 우수인재 성장경로 지원', ('INTERN',)),
                 'EXCLUDE': ('입학 전 지원 제외', ('INTERN',)),
                 'MANUAL': ('기본급 직접 입력', ('INTERN','MASTER','DOCTOR'))}
SESSION_HOURS = 12
PIN_MIN_LEN, PIN_MAX_LEN = 4, 12
# The application operates from September 2026 onward. South Korea uses
# UTC+09:00 with no daylight-saving transitions during this period.
# Use the standard-library offset here: Windows often lacks the IANA
# time-zone database (tzdata), causing /api/researchers to return HTTP 500.
KOREA_TZ = timezone(timedelta(hours=9), name='KST')
WRITE_LOCK = threading.RLock()
@asynccontextmanager
async def lifespan(_app):
    init_db()
    threading.Thread(target=_backup_loop,daemon=True).start()
    yield

app = FastAPI(title='연구실 인건비 관리 (교수님 전용)', version='0.4.0', lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/static', StaticFiles(directory=str(HERE/'static')), name='static')


@app.get('/api/system/version')
def system_version():
    """Read-only backend compatibility handshake; no private payroll data."""
    available={route.path for route in app.routes if 'GET' in (getattr(route,'methods',set()) or set())}
    return {
        'version':app.version,
        'features':{
            'project_allocation_summary':'/api/projects/{pid}/allocation-summary' in available,
            'irim_workspace':'/api/projects/{pid}/irim-workspace' in available,
        },
    }


def birthday_checked(value):
    if value in (None, ''):
        return None
    day=date_checked(value)
    if date.fromisoformat(day)>datetime.now(KOREA_TZ).date():
        raise HTTPException(422,'미래 날짜는 생년월일로 사용할 수 없습니다.')
    return day


def add_months(month, offset):
    yy,mm=map(int,month.split('-'))
    idx=yy*12+mm-1+offset
    return f'{idx//12:04d}-{idx%12+1:02d}'


def create_academic_periods(c,rid,program,admission_date,start_month,graduate_month=None):
    base=admission_date[:7] if admission_date else start_month
    if program=='INTEGRATED':
        if not admission_date:
            # Exact admission month is essential to assign academic stages.
            return False
        if graduate_month and graduate_month<add_months(base,24):
            raise HTTPException(422,'석박통합 과정의 졸업예정월은 박사 단계 시작월보다 이전일 수 없습니다.')
        periods=[('MASTER',base,add_months(base,23),None),
                 ('DOCTOR',add_months(base,24),add_months(base,59),graduate_month)]
    else:
        periods=[('MASTER' if program=='MASTER' else 'DOCTOR',base,graduate_month,graduate_month)]
    for stage,start,end,grad in periods:
        c.execute("""INSERT INTO researcher_academic_periods
           (researcher_id,program_type,stage,start_month,end_month,graduation_month,admission_date)
           VALUES(?,?,?,?,?,?,?)""",(rid,program,stage,start,end,grad,admission_date))
    return True


def academic_period_at(c,rid,month):
    row=c.execute("""SELECT * FROM researcher_academic_periods
            WHERE researcher_id=? AND start_month<=? AND (end_month IS NULL OR end_month>=?)
            ORDER BY start_month DESC,id DESC LIMIT 1""",(rid,month,month)).fetchone()
    return dict(row) if row else None


def base_setting_at(c,rid,month,stage):
    '''Latest per-person base-pay setting covering this month that applies to the academic stage.'''
    kinds=[k for k,(_,stages) in BASE_SETTINGS.items() if stage in stages]
    if not kinds:return None
    found=c.execute(f'''SELECT * FROM researcher_base_settings WHERE researcher_id=? AND start_month<=?
        AND (end_month IS NULL OR end_month>=?) AND kind IN ({','.join('?'*len(kinds))})
        ORDER BY start_month DESC,id DESC LIMIT 1''',(rid,month,month,*kinds)).fetchone()
    return dict(found) if found else None


def period_profile(c,r,month):
    # First admission only; max two months before the first enrolled stage.
    # Doctoral re-entry never automatically creates another internship.
    entries=c.execute('SELECT COUNT(*) FROM researcher_academic_periods WHERE researcher_id=?',(r['id'],)).fetchone()[0]
    if not entries:return dict(r),None
    period=academic_period_at(c,r['id'],month)
    if period is None:
        first=c.execute('''SELECT * FROM researcher_academic_periods WHERE researcher_id=?
                 ORDER BY start_month,id LIMIT 1''',(r['id'],)).fetchone()
        internship_start = (r['internship_start'] or add_months(first['start_month'],-2)) if first else None
        talent=c.execute("SELECT MIN(start_month) FROM researcher_base_settings WHERE researcher_id=? AND kind='TALENT'",
                         (r['id'],)).fetchone()[0]
        if internship_start and talent: internship_start=min(internship_start,talent)
        if first and internship_start<=month<first['start_month']:
            copy=dict(r)
            copy['graduation_month']=None
            copy['expected_graduation']=None
            return copy,{'stage':'INTERN','program_type':'INTERN',
                         'start_month':internship_start,
                         'end_month':add_months(first['start_month'],-1)}
        return None,None
    copy=dict(r)
    if r['admission_profile_pending']:
        return copy, {**period, 'stage':'ADMISSION_PENDING'}
    copy['graduation_month']=period['graduation_month']
    copy['expected_graduation']=(period['graduation_month']+'-01') if period['graduation_month'] else None
    # The configured salary end month is independent of the academic stage.
    # Doctoral continuation explicitly reopens it in advance_doctorate().
    return copy,period


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def korea_current_month() -> str:
    """Current YYYY-MM in Korea, without requiring external tzdata on Windows."""
    return datetime.now(KOREA_TZ).strftime('%Y-%m')


def month_checked(value: str, allow_historical: bool = False) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', value):
        raise HTTPException(422, '월은 YYYY-MM 형식이어야 합니다.')
    if not allow_historical and value < START_MONTH:
        raise HTTPException(400, '2026년 9월 이후만 조회·수정할 수 있습니다.')
    return value


def operational_month(value: str) -> str:
    month = month_checked(value)
    if month < OPERATIONS_START_MONTH:
        raise HTTPException(409, '2026년 인건비는 이전 자료로 보존합니다. 2027년 1월부터 신규 편성하고, 2026년 차액은 이월란에 입력해 주세요.')
    return month


def date_checked(value: str) -> str:
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError()
        return value
    except Exception:
        raise HTTPException(422, '날짜는 YYYY-MM-DD 형식이어야 합니다.')


def money(value: Any, allow_negative: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or (not allow_negative and value < 0) or abs(value)>10**11:
        raise HTTPException(422, '금액은 원 단위의 정수여야 합니다.')
    return value


def required_text(value: Any, max_len: int = 500, field: str = '값') -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > max_len:
        raise HTTPException(422, f'{field}을(를) 입력해 주세요 (최대 {max_len}자).')
    return value.strip()


def enum(value: Any, allowed: tuple | list, label: str) -> str:
    if value not in allowed:
        raise HTTPException(422, f'{label}: 허용되는 값은 {", ".join(allowed)}입니다.')
    return value


def db_connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=8, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=8000')
    return c


# Concurrent editing: every committed save raises _REV. A save based on a screen loaded
# before another session's save is rejected here, so no endpoint can overwrite it silently.
_REV = 0
_LAST_WRITE: dict[str, dict] = {}   # session key -> {'rev','name'} of its latest save
_CLIENT: ContextVar = ContextVar('client', default=None)


def newer_change(key: str, seen: int):
    '''Latest save by another session after revision `seen`, or None.'''
    other=[w for k,w in list(_LAST_WRITE.items()) if k!=key and w['rev']>seen]
    return max(other,key=lambda w:w['rev']) if other else None


# Domain handlers in a merge must share one transaction, including their audit events.
_MERGE_DB=ContextVar('merge_transaction',default=None)
@contextmanager
def db(write=False):
    global _REV
    joined=_MERGE_DB.get()
    if joined is not None:
        yield joined
        return
    if write:
        WRITE_LOCK.acquire()
    c = db_connect()
    try:
        client=_CLIENT.get() if write else None
        if write:
            c.execute('BEGIN IMMEDIATE')
            conflict=client and newer_change(client['key'],client['seen'])
            if conflict:
                raise HTTPException(409,f"{conflict['name']}님이 먼저 저장한 변경사항이 있어 저장하지 않았습니다. 새로고침해 확인한 뒤 다시 저장해 주세요.")
        yield c
        if write:
            c.commit()
            if client and c.total_changes:
                _REV+=1
                _LAST_WRITE[client['key']]={'rev':_REV,'name':client['name']}
    except Exception:
        if write:
            c.rollback()
        raise
    finally:
        c.close()
        if write:
            WRITE_LOCK.release()


def one(c, sql, p=()):
    row = c.execute(sql,p).fetchone()
    if row is None:
        raise HTTPException(404, '대상을 찾을 수 없습니다.')
    return dict(row)


def rows(c, sql, p=()):
    return [dict(x) for x in c.execute(sql,p).fetchall()]


# The audit trail documents payroll mutations. Formal professor decisions attach
# to explicit payroll_change_proposals, not to the reference-only audit trail.
_CHANGE_PREFIXES = ('plan.', 'salary.', 'adjustment.', 'allocation.', 'refund.',
    'rate_policy.', 'payment.', 'registration.', 'irim.', 'track.',
    'month.snapshot', 'opening.', 'request.action', 'semester.', 'repayment.')

def audit(c, actor, action, target, details=None):
    event_id=c.execute('INSERT INTO audit_log(actor_id,operation,target,detail_json) VALUES(?,?,?,?)',
              (actor, action, str(target), json.dumps(details or {}, ensure_ascii=False))).lastrowid
    if action.startswith(_CHANGE_PREFIXES):
        # Single-user build: every change is made by the professor, so it is
        # recorded as reference information rather than awaiting review.
        c.execute('INSERT INTO change_log_reviews(audit_id,status) VALUES(?,?)',(event_id,'INFO'))
    return event_id


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    c = db_connect()
    try:
        c.executescript((HERE / 'schema.sql').read_text(encoding='utf-8'))
        # Manager-to-professor change reports; informational, not approval gates.
        c.execute('''CREATE TABLE IF NOT EXISTS manager_reports (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
            project_id INTEGER REFERENCES projects(id), researcher_id INTEGER REFERENCES researchers(id),
            month TEXT, status TEXT NOT NULL DEFAULT 'NEW' CHECK(status IN ('NEW','REVIEWED')),
            created_by INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS manager_report_comments (
            id INTEGER PRIMARY KEY, report_id INTEGER NOT NULL REFERENCES manager_reports(id),
            author_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS historical_salary_imports (
          id INTEGER PRIMARY KEY, researcher_id INTEGER NOT NULL REFERENCES researchers(id),
          month TEXT NOT NULL, amount_krw INTEGER NOT NULL CHECK(amount_krw>=0),
          origin TEXT NOT NULL, imported_by INTEGER NOT NULL REFERENCES users(id),
          imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(researcher_id,month))''')
        # Existing v0.1.5 databases keep their records. The new YYYY-MM field
        # is populated from the old optional graduation date without rewriting pay.
        columns={col[1] for col in c.execute('PRAGMA table_info(researchers)')}
        if 'graduation_month' not in columns:
            c.execute('ALTER TABLE researchers ADD COLUMN graduation_month TEXT')
        if 'birth_date' not in columns:
            c.execute('ALTER TABLE researchers ADD COLUMN birth_date TEXT')
        if 'official_program' not in columns:
            c.execute("ALTER TABLE researchers ADD COLUMN official_program TEXT")
            c.execute("UPDATE researchers SET official_program=degree WHERE official_program IS NULL")
        if 'internship_start' not in columns:
            c.execute('ALTER TABLE researchers ADD COLUMN internship_start TEXT')
        if 'admission_profile_pending' not in columns:
            c.execute('ALTER TABLE researchers ADD COLUMN admission_profile_pending INTEGER NOT NULL DEFAULT 0')
        upgrade_assignment_roles(c)
        c.executescript('''CREATE TABLE IF NOT EXISTS researcher_academic_periods (
          id INTEGER PRIMARY KEY,
          researcher_id INTEGER NOT NULL REFERENCES researchers(id),
          program_type TEXT NOT NULL CHECK(program_type IN ('MASTER','DOCTOR','INTEGRATED')),
          stage TEXT NOT NULL CHECK(stage IN ('MASTER','DOCTOR')),
          start_month TEXT NOT NULL,
          end_month TEXT,
          graduation_month TEXT,
          admission_date TEXT,
          note TEXT DEFAULT '',
          CHECK(end_month IS NULL OR end_month>=start_month)
        );
        CREATE INDEX IF NOT EXISTS idx_academic_researcher_month
          ON researcher_academic_periods(researcher_id,start_month,end_month);''')
        # Soft deletion is only for records linked to payment/evidence/history.
        # Mistakenly entered unused entities can be permanently deleted.
        if 'deleted_at' not in columns:
            c.execute('ALTER TABLE researchers ADD COLUMN deleted_at TEXT')
        # Independent display classification; never rewrite historical pay records.
        if 'manual_graduated' not in columns:
            c.execute('ALTER TABLE researchers ADD COLUMN manual_graduated INTEGER NOT NULL DEFAULT 0 CHECK(manual_graduated IN (0,1))')
        project_columns={col[1] for col in c.execute('PRAGMA table_info(projects)')}
        if 'deleted_at' not in project_columns:
            c.execute('ALTER TABLE projects ADD COLUMN deleted_at TEXT')
        upgrade_project_master_schema(c)
        # v0.3.15: legacy projects continue to require payroll-role assignments.
        # This is a visibility/workflow flag, not a historical salary recalculation.
        project_columns={col[1] for col in c.execute('PRAGMA table_info(projects)')}
        if 'pooling' not in project_columns:
            c.execute('ALTER TABLE projects ADD COLUMN pooling INTEGER NOT NULL DEFAULT 0 CHECK(pooling IN (0,1))')
            c.execute("UPDATE projects SET pooling=1 WHERE kind='NATIONAL'")
        if 'requires_assignment' not in project_columns:
            c.execute('''ALTER TABLE projects ADD COLUMN requires_assignment INTEGER NOT NULL
                         DEFAULT 1 CHECK(requires_assignment IN (0,1))''')
        c.execute('''UPDATE researchers SET graduation_month=substr(expected_graduation,1,7)
                     WHERE graduation_month IS NULL AND expected_graduation IS NOT NULL''')
        adjustment_columns={col[1] for col in c.execute('PRAGMA table_info(adjustments)')}
        if 'graduation_exception' not in adjustment_columns:
            c.execute('''ALTER TABLE adjustments ADD COLUMN graduation_exception INTEGER NOT NULL
                         DEFAULT 0 CHECK(graduation_exception IN (0,1))''')
        # Idempotent upgrade: existing payroll files and approved snapshots remain untouched.
        # Seed the six baseline rates only when this new policy table is empty.
        if not c.execute('SELECT 1 FROM salary_policies LIMIT 1').fetchone():
            cur=c.execute("""INSERT INTO salary_policies(start_month,end_month,status,reason,created_by,reviewed_by,reviewed_at)
                             VALUES(?,NULL,'PENDING',?,NULL,NULL,?)""",
                          (START_MONTH,'2026-09 시행 초기 기본급(기존 프로그램 값 이관)',now()))
            for dept, levels in BASE_RATES.items():
                for track, amount in levels.items():
                    c.execute('INSERT INTO salary_policy_rates(policy_id,department,track,base_krw) VALUES(?,?,?,?)',
                              (cur.lastrowid,dept,track,amount))
            c.execute("UPDATE salary_policies SET status='APPROVED' WHERE id=?",(cur.lastrowid,))
        # Internship rate is independent of department, versioned alongside the six
        # enrolled-track salary rates. Existing policies receive the initial 500,000 KRW.
        c.execute('''CREATE TABLE IF NOT EXISTS salary_policy_intern_rates (
            policy_id INTEGER PRIMARY KEY REFERENCES salary_policies(id),
            base_krw INTEGER NOT NULL CHECK(base_krw>0)
        )''')
        c.execute('''INSERT INTO salary_policy_intern_rates(policy_id,base_krw)
            SELECT sp.id,? FROM salary_policies sp
            WHERE NOT EXISTS(SELECT 1 FROM salary_policy_intern_rates ir WHERE ir.policy_id=sp.id)''',
            (INTERN_DEFAULT_KRW,))
        c.execute('''CREATE TABLE IF NOT EXISTS salary_policy_nrf_rates (
            policy_id INTEGER NOT NULL REFERENCES salary_policies(id),
            department TEXT NOT NULL CHECK(department IN ('EE','IE')),
            base_krw INTEGER NOT NULL CHECK(base_krw>0),
            PRIMARY KEY(policy_id,department)
        )''')
        for dept,amount in NRF_RATES.items():
            c.execute('''INSERT INTO salary_policy_nrf_rates(policy_id,department,base_krw)
                SELECT sp.id,?,? FROM salary_policies sp WHERE NOT EXISTS(
                  SELECT 1 FROM salary_policy_nrf_rates n WHERE n.policy_id=sp.id AND n.department=?)''',
                (dept,amount,dept))
        c.execute('''CREATE TABLE IF NOT EXISTS researcher_base_settings (
            id INTEGER PRIMARY KEY,
            researcher_id INTEGER NOT NULL REFERENCES researchers(id),
            kind TEXT NOT NULL CHECK(kind IN ('NRF','TALENT','EXCLUDE','MANUAL')),
            start_month TEXT NOT NULL,
            end_month TEXT CHECK(end_month IS NULL OR end_month>=start_month),
            amount_krw INTEGER CHECK(amount_krw IS NULL OR amount_krw>=0),
            note TEXT NOT NULL DEFAULT '',
            created_by INTEGER NOT NULL REFERENCES users(id),
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(researcher_id,kind,start_month)
        )''')
        c.executescript('''
            CREATE TRIGGER IF NOT EXISTS nrf_policy_rate_freeze_update
            BEFORE UPDATE ON salary_policy_nrf_rates
            WHEN (SELECT status FROM salary_policies WHERE id=OLD.policy_id)!='PENDING'
            BEGIN SELECT RAISE(ABORT,'nrf_rate_immutable'); END;
            CREATE TRIGGER IF NOT EXISTS nrf_policy_rate_freeze_delete
            BEFORE DELETE ON salary_policy_nrf_rates
            WHEN (SELECT status FROM salary_policies WHERE id=OLD.policy_id)!='PENDING'
            BEGIN SELECT RAISE(ABORT,'nrf_rate_immutable'); END;
            CREATE TRIGGER IF NOT EXISTS intern_policy_rate_freeze_update
            BEFORE UPDATE ON salary_policy_intern_rates
            WHEN (SELECT status FROM salary_policies WHERE id=OLD.policy_id)!='PENDING'
            BEGIN SELECT RAISE(ABORT,'intern_rate_immutable'); END;
            CREATE TRIGGER IF NOT EXISTS intern_policy_rate_freeze_delete
            BEFORE DELETE ON salary_policy_intern_rates
            WHEN (SELECT status FROM salary_policies WHERE id=OLD.policy_id)!='PENDING'
            BEGIN SELECT RAISE(ABORT,'intern_rate_immutable'); END;
            CREATE TRIGGER IF NOT EXISTS intern_policy_rate_freeze_insert
            BEFORE INSERT ON salary_policy_intern_rates
            WHEN (SELECT status FROM salary_policies WHERE id=NEW.policy_id)!='PENDING'
            BEGIN SELECT RAISE(ABORT,'intern_rate_immutable'); END;
        ''')
        # v0.3.1: primary professor review submissions, separated from audit events.
        c.executescript('''
        CREATE TABLE IF NOT EXISTS payroll_change_proposals (
          id INTEGER PRIMARY KEY,
          category TEXT NOT NULL CHECK(category IN ('PAYROLL','REFUND','RETROACTIVE')),
          researcher_id INTEGER REFERENCES researchers(id),
          project_id INTEGER REFERENCES projects(id),
          refund_case_id INTEGER REFERENCES refund_cases(id),
          month TEXT NOT NULL CHECK(month >= '2027-01'),
          previous_amount_krw INTEGER,
          proposed_amount_krw INTEGER,
          title TEXT NOT NULL,
          reason TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING','ACCEPTED','REJECTED')),
          created_by INTEGER NOT NULL REFERENCES users(id),
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          reviewer_id INTEGER REFERENCES users(id),
          reviewed_at TEXT,
          feedback TEXT NOT NULL DEFAULT '',
          replaces_id INTEGER REFERENCES payroll_change_proposals(id)
        );
        CREATE INDEX IF NOT EXISTS idx_payroll_proposals_status ON payroll_change_proposals(status,id);
        CREATE INDEX IF NOT EXISTS idx_payroll_proposals_researcher ON payroll_change_proposals(researcher_id,id);
        CREATE TABLE IF NOT EXISTS notification_acknowledgements (
          user_id INTEGER NOT NULL REFERENCES users(id),
          notice_key TEXT NOT NULL,
          acknowledged_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY(user_id,notice_key)
        );
        CREATE TABLE IF NOT EXISTS carryforward_2026_final (
          researcher_id INTEGER PRIMARY KEY REFERENCES researchers(id),
          shortfall_krw INTEGER NOT NULL,
          note TEXT NOT NULL DEFAULT '',
          entered_by INTEGER NOT NULL REFERENCES users(id),
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        ''')
        # Existing audit records predate post-change review: keep as read-only INFO.
        c.execute('''INSERT OR IGNORE INTO change_log_reviews(audit_id,status)
              SELECT a.id,'INFO' FROM audit_log a
              WHERE (a.operation LIKE 'researcher.%' OR a.operation LIKE 'project.%'
                OR a.operation LIKE 'plan.%' OR a.operation LIKE 'allocation.%'
                OR a.operation LIKE 'salary.%' OR a.operation LIKE 'track.%'
                OR a.operation LIKE 'refund.%' OR a.operation LIKE 'rate_policy.%'
                OR a.operation LIKE 'assignment.%'
                OR a.operation LIKE 'opening.%' OR a.operation LIKE 'payment.%'
                OR a.operation LIKE 'registration.%' OR a.operation LIKE 'irim.%')''')
        # v0.1.7 removes the required professor decision workflow. Never silently
        # apply old outstanding requests: retain them as historical non-effective records.
        c.execute("""UPDATE track_changes SET status='REJECTED' WHERE status='PENDING'""")
        c.execute("""UPDATE salary_policies SET status='REJECTED',
                     decision_note='기존 승인 대기 요청: 새 운영방식에서 담당자가 재등록해야 함'
                     WHERE status='PENDING'""")
        c.execute("""UPDATE month_versions SET status='SUPERSEDED',
                     note='기존 교수 승인 대기본 - 새 작성본에서 계속 작업'
                     WHERE status='SUBMITTED'""")
        c.execute('DELETE FROM irim_preview_tokens WHERE expires_at<?',(now(),))
        for kind,name in [('INSTITUTION','기관계정 균등지급'),('BK','BK 사업 장학금'),('STIPEND','스타이펜드')]:
            c.execute('INSERT INTO sources(name,kind,project_id) SELECT ?,?,NULL WHERE NOT EXISTS(SELECT 1 FROM sources WHERE kind=?)',
                      (name,kind,kind))
        c.commit()
        migrate_to_single_user(c)
        load_remote_host(c)
        # One self-contained DB file: WAL side files break when a synced (Google Drive) folder copies them separately.
        c.execute('PRAGMA journal_mode=DELETE')
    finally:
        c.close()




def _table_names(c) -> set:
    return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def upgrade_assignment_roles(c):
    definition=c.execute("SELECT sql FROM sqlite_master WHERE name='assignments'").fetchone()[0]
    if "'INTERN'" in definition:
        return
    c.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE assignments_with_interns (
            id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
            researcher_id INTEGER NOT NULL REFERENCES researchers(id),
            role TEXT NOT NULL CHECK(role IN ('LEAD','PARTICIPANT','INTERN')),
            start_month TEXT NOT NULL, end_month TEXT NOT NULL,
            note TEXT DEFAULT '', created_by INTEGER NOT NULL REFERENCES users(id),
            CHECK(start_month <= end_month)
        );
        INSERT INTO assignments_with_interns
            SELECT id,project_id,researcher_id,role,start_month,end_month,note,created_by FROM assignments;
        DROP TABLE assignments;
        ALTER TABLE assignments_with_interns RENAME TO assignments;
        CREATE INDEX idx_assignment_month ON assignments(project_id,start_month,end_month);
        COMMIT;
    """)


def _needs_single_user_migration(c) -> bool:
    tables=_table_names(c)
    user_cols={col[1] for col in c.execute('PRAGMA table_info(users)')}
    researcher_cols={col[1] for col in c.execute('PRAGMA table_info(researchers)')}
    return bool({'password_hash','username','role'} & user_cols
                or {'sessions','login_attempts','project_users','credential_migration_events'} & tables
                or 'initials_code' in researcher_cols
                or 'app_settings' not in tables)


def migrate_to_single_user(c: sqlite3.Connection) -> None:
    """Convert a multi-account database into the professor-only local format.

    Kept:   every payroll, project, researcher, allocation, refund, iRIMS and
            audit record (the users table keeps only id + display name so the
            "who changed this" history of existing records stays readable).
    Removed: login IDs, password hashes, roles, sessions, login attempts,
            project delegation (permission) rows, the English initials code that
            existed only to build login IDs, and log entries that only
            recorded logins or account administration.
    A one-time backup of the original file is written before any change.
    """
    c.execute('CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT, '
              'updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
    c.commit()
    if not _needs_single_user_migration(c) and get_setting(c,'professor_user_id'):
        return
    user_cols={col[1] for col in c.execute('PRAGMA table_info(users)')}
    legacy=bool({'password_hash','username','role'} & user_cols)
    if legacy:
        backup_path=DATA_DIR / ('before_local_single_user_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '.sqlite3')
        with sqlite3.connect(str(backup_path)) as snapshot:
            c.backup(snapshot)
    c.execute('PRAGMA foreign_keys=OFF')
    try:
        c.execute('BEGIN IMMEDIATE')
        prof=None
        if 'role' in user_cols:
            row=c.execute("""SELECT id FROM users WHERE role='APPROVER'
                             ORDER BY deleted_at IS NOT NULL, active DESC, id LIMIT 1""").fetchone()
            prof=row[0] if row else None
        if prof is None:
            stored=c.execute("SELECT value FROM app_settings WHERE key='professor_user_id'").fetchone()
            if stored and c.execute('SELECT 1 FROM users WHERE id=?',(int(stored[0]),)).fetchone():
                prof=int(stored[0])
        if legacy:
            # Log entries that only document logins/account administration.
            account_ops="(operation IN ('login','logout') OR operation LIKE 'user.%')"
            c.execute(f'DELETE FROM change_log_comments WHERE audit_id IN (SELECT id FROM audit_log WHERE {account_ops})')
            c.execute(f'DELETE FROM change_log_reviews WHERE audit_id IN (SELECT id FROM audit_log WHERE {account_ops})')
            c.execute(f'DELETE FROM audit_log WHERE {account_ops}')
            c.execute('''CREATE TABLE users_local (
                id INTEGER PRIMARY KEY, display_name TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('INSERT INTO users_local(id,display_name,created_at) SELECT id,display_name,created_at FROM users')
            c.execute('DROP TABLE users')
            c.execute('ALTER TABLE users_local RENAME TO users')
        for table in ('sessions','login_attempts','project_users','credential_migration_events'):
            c.execute(f'DROP TABLE IF EXISTS {table}')
        c.execute('DROP INDEX IF EXISTS ix_user_researcher_link')
        if prof is None:
            prof=c.execute('INSERT INTO users(display_name) VALUES(?)',(PROFESSOR_NAME,)).lastrowid
        c.execute('UPDATE users SET display_name=? WHERE id=?',(PROFESSOR_NAME,prof))
        # Per-recipient UI state and short-lived upload tokens of other accounts.
        c.execute('DELETE FROM irim_preview_tokens')
        c.execute('DELETE FROM notification_acknowledgements WHERE user_id<>?',(prof,))
        c.execute('DELETE FROM action_notifications WHERE user_id<>?',(prof,))
        # Remove name rows no longer referenced by any record (e.g. login-only accounts).
        refs=[]
        for table in _table_names(c):
            if table=='users':
                continue
            for fk in c.execute(f'PRAGMA foreign_key_list("{table}")').fetchall():
                if fk[2]=='users':
                    refs.append((table,fk[3]))
        used={prof}
        for table,col in refs:
            used.update(r[0] for r in c.execute(f'SELECT DISTINCT "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL'))
        used.update(r[0] for r in c.execute('SELECT DISTINCT actor_id FROM audit_log WHERE actor_id IS NOT NULL'))
        for (uid,) in c.execute('SELECT id FROM users').fetchall():
            if uid not in used:
                c.execute('DELETE FROM users WHERE id=?',(uid,))
        if 'initials_code' in {col[1] for col in c.execute('PRAGMA table_info(researchers)')}:
            c.execute('ALTER TABLE researchers DROP COLUMN initials_code')
        c.execute("INSERT INTO app_settings(key,value) VALUES('professor_user_id',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(prof),))
        invalid=c.execute('PRAGMA foreign_key_check').fetchall()
        if invalid:
            raise RuntimeError('단일 사용자 변환 중 외래키 불일치: '+repr(invalid[:5]))
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.execute('PRAGMA foreign_keys=ON')
    if legacy:
        # Physically purge deleted password hashes from free pages.
        c.execute('VACUUM')


def upgrade_project_master_schema(c: sqlite3.Connection) -> None:
    # Transactional migration: IDs preserved; backup taken before FK-checked rewrite.
    project_ddl=one(c, "SELECT sql FROM sqlite_master WHERE type='table' AND name='projects'")['sql']
    source_ddl=one(c, "SELECT sql FROM sqlite_master WHERE type='table' AND name='sources'")['sql']
    needs_project="'OTHER'" not in project_ddl or "'ENDED'" in project_ddl
    needs_source="'STIPEND'" not in source_ddl
    if not needs_project and not needs_source:
        return
    c.commit()
    backup_path=DATA_DIR / ('pre_v021_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.sqlite3')
    with sqlite3.connect(str(backup_path)) as snapshot:
        c.backup(snapshot)
    try:
        os.chmod(backup_path, 0o600)
    except OSError:
        pass
    # PRAGMA must be issued OUTSIDE a transaction, or SQLite silently ignores it.
    c.execute('PRAGMA foreign_keys=OFF')
    # Views (e.g. payroll_refund_entries) name `sources`; legacy rename skips re-validating them mid-swap.
    c.execute('PRAGMA legacy_alter_table=ON')
    try:
        c.execute('BEGIN IMMEDIATE')
        if needs_project:
            c.execute('''CREATE TABLE projects_v021 (
                id INTEGER PRIMARY KEY, sponsor TEXT NOT NULL, name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('NATIONAL','COMPANY','OTHER')),
                start_date TEXT NOT NULL, end_date TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('PLANNED','ACTIVE','COMPLETED')) DEFAULT 'PLANNED',
                note TEXT DEFAULT '', deleted_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CHECK(start_date <= end_date)
            )''')
            c.execute('''INSERT INTO projects_v021
                (id,sponsor,name,kind,start_date,end_date,status,note,deleted_at,created_at)
                SELECT id,sponsor,name,kind,start_date,end_date,
                CASE WHEN status='ENDED' THEN 'COMPLETED' ELSE status END,
                note,deleted_at,created_at FROM projects''')
            c.execute('DROP TABLE projects')
            c.execute('ALTER TABLE projects_v021 RENAME TO projects')
        else:
            c.execute("UPDATE projects SET status='COMPLETED' WHERE status='ENDED'")
        if needs_source:
            c.execute('''CREATE TABLE sources_v021 (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('NATIONAL','COMPANY','OTHER','INSTITUTION','BK','STIPEND')),
                project_id INTEGER UNIQUE REFERENCES projects(id),
                CHECK((kind IN ('NATIONAL','COMPANY','OTHER') AND project_id IS NOT NULL) OR
                      (kind IN ('INSTITUTION','BK','STIPEND') AND project_id IS NULL))
            )''')
            c.execute('INSERT INTO sources_v021(id,name,kind,project_id) SELECT id,name,kind,project_id FROM sources')
            c.execute('DROP TABLE sources')
            c.execute('ALTER TABLE sources_v021 RENAME TO sources')
        invalid=c.execute('PRAGMA foreign_key_check').fetchall()
        if invalid:
            raise RuntimeError('과제 DB 변경 중 외래키 불일치 감지. 이전 DB가 복원 가능한 상태로 남아 있습니다: '+repr(invalid[:4]))
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.execute('PRAGMA legacy_alter_table=OFF')
        c.execute('PRAGMA foreign_keys=ON')

# ---------------------------------------------------------------------------
# Single-user local access: one professor, one PIN, no accounts or roles.
# The PIN is stored only as a salted PBKDF2 digest in app_settings.  Sessions
# are kept in memory, so closing the program always requires the PIN again.
# ---------------------------------------------------------------------------
_SESSIONS: dict[str, dict] = {}
_SESSION_LOCK = threading.Lock()
_PIN_GUARD: dict[int, dict] = {}   # per user, so one person's typos never lock out the other
_LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1'}
_REMOTE_HOST = None   # the one Tailscale name allowed besides this PC


def load_remote_host(c) -> None:
    global _REMOTE_HOST
    _REMOTE_HOST=get_setting(c,'remote_host')


def request_host(request) -> str:
    raw=(request.headers.get('host') or '').strip().lower()
    if raw.startswith('[') and ']' in raw: return raw[1:raw.index(']')]
    return raw.rsplit(':',1)[0]


def is_local(request) -> bool:
    '''Typed on the server PC itself, not forwarded by the Tailscale proxy.'''
    return request_host(request) in _LOCAL_HOSTS and not request.headers.get('x-forwarded-for')


def pin_key(c, uid: int) -> str:
    return 'pin_hash' if uid==professor_user_id(c) else f'pin_hash:{uid}'


def login_users(c) -> list:
    '''The professor first, then everyone the professor gave a PIN.'''
    prof=professor_user_id(c)
    return rows(c,'''SELECT u.id,u.display_name name FROM users u WHERE u.id=? OR EXISTS(
        SELECT 1 FROM app_settings s WHERE s.key='pin_hash:'||u.id AND s.value IS NOT NULL)
        ORDER BY u.id<>?,u.id''',(prof,prof))


def end_sessions(uid: int) -> None:
    with _SESSION_LOCK:
        for key in [k for k,v in _SESSIONS.items() if v['uid']==uid]: _SESSIONS.pop(key)


def hash_pin(pin: str) -> str:
    salt=secrets.token_bytes(16)
    key=hashlib.pbkdf2_hmac('sha256',pin.encode(),salt,240000)
    return f'pbkdf2_sha256$240000${salt.hex()}${key.hex()}'


def verify_pin(pin: str, stored: str | None) -> bool:
    try:
        algo, rounds, salt, digest=(stored or '').split('$')
        if algo!='pbkdf2_sha256': return False
        key=hashlib.pbkdf2_hmac('sha256',pin.encode(),bytes.fromhex(salt),int(rounds))
        return hmac.compare_digest(key,bytes.fromhex(digest))
    except (ValueError,TypeError):
        return False


def pin_checked(value) -> str:
    if not isinstance(value,str) or not re.fullmatch(r'\d{%d,%d}' % (PIN_MIN_LEN,PIN_MAX_LEN), value):
        raise HTTPException(422,f'인증번호는 숫자 {PIN_MIN_LEN}~{PIN_MAX_LEN}자리로 입력해 주세요.')
    return value


def get_setting(c, key: str):
    row=c.execute('SELECT value FROM app_settings WHERE key=?',(key,)).fetchone()
    return row['value'] if row else None


def set_setting(c, key: str, value) -> None:
    c.execute('INSERT INTO app_settings(key,value,updated_at) VALUES(?,?,?) '
              'ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at',
              (key,None if value is None else str(value),now()))


def professor_user_id(c) -> int:
    value=get_setting(c,'professor_user_id')
    if value is None:
        raise HTTPException(500,'교수님 작업자 정보가 없습니다. 프로그램을 다시 시작해 주세요.')
    return int(value)


def _new_session(response, request: Request, uid: int) -> str:
    token=secrets.token_urlsafe(40)
    csrf=secrets.token_urlsafe(24)
    expires=datetime.now(timezone.utc)+timedelta(hours=SESSION_HOURS)
    with _SESSION_LOCK:
        key=hashlib.sha256(token.encode()).hexdigest()
        _SESSIONS[key]={'key':key,'uid':uid,'csrf':csrf,'expires':expires}
    # No max_age: the cookie disappears when the browser closes.
    response.set_cookie(COOKIE,token,httponly=True,secure=(request.url.scheme=='https' or request_host(request)==_REMOTE_HOST),
                        samesite='strict',path='/')
    return csrf


def _session(request: Request):
    token=request.cookies.get(COOKIE,'')
    if not token:
        return None
    key=hashlib.sha256(token.encode()).hexdigest()
    with _SESSION_LOCK:
        item=_SESSIONS.get(key)
        if item and item['expires']<=datetime.now(timezone.utc):
            _SESSIONS.pop(key,None)
            item=None
    return item


def current_user(request: Request):
    item=_session(request)
    if not item:
        raise HTTPException(401,'인증번호를 입력해 주세요.')
    if request.method not in ('GET','HEAD','OPTIONS'):
        csrf=request.headers.get('X-CSRF-Token','')
        if not csrf or not hmac.compare_digest(csrf,item['csrf']):
            raise HTTPException(403,'요청 확인 토큰이 유효하지 않습니다. 화면을 새로고침해 주세요.')
    uid=item['uid']
    with db() as c:
        name=one(c,'SELECT display_name FROM users WHERE id=?',(uid,))['display_name']
        is_professor=uid==professor_user_id(c)
    # 'APPROVER' is kept only as an internal label: every registered user may use
    # all payroll functions; only the professor manages users and access.
    return {'id':uid,'role':'APPROVER','display_name':name,'is_professor':is_professor,'researcher_id':None,
            'project_admin':0,'csrf':item['csrf']}


def allowed(u, *roles):
    """Every registered user may use every payroll function."""
    return None


def project_access(c,u,project_id):
    return None


def writable_project(c,u,project_id):
    return None


from fastapi.responses import JSONResponse as _JSONResponse


@app.middleware('http')
async def local_only_guard(request:Request, call_next):
    # The server listens on 127.0.0.1 only; Tailscale forwards the one registered name.
    # Rejecting every other Host header also blocks DNS-rebinding pages.
    host=request_host(request)
    if host not in _LOCAL_HOSTS and not (_REMOTE_HOST and host==_REMOTE_HOST):
        return _JSONResponse(status_code=403,content={'detail':'허용되지 않은 주소입니다. 서버 PC의 관리 · 설정에서 접속 주소를 등록해 주세요.'})
    path=request.url.path
    seen=request.headers.get('x-data-rev','')
    session=_session(request)
    # Sign-in/access settings and previews change no payroll data another user is editing.
    if (session and seen.isdigit() and request.method not in ('GET','HEAD','OPTIONS')
            and not path.startswith(('/api/auth/','/api/access')) and not path.endswith('preview')):
        with db() as c: name=one(c,'SELECT display_name FROM users WHERE id=?',(session['uid'],))['display_name']
        _CLIENT.set({'key':session['key'],'seen':int(seen),'name':name})
    response=await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control']='no-store'
    return response


@app.get('/')
def root():
    return FileResponse(HERE/'static'/'index.html',headers={'Cache-Control':'no-store'})


@app.get('/api/auth/status')
def auth_status(request:Request):
    with db() as c:
        pin_set=bool(get_setting(c,'pin_hash'))
        users=login_users(c)
    return {'pin_set':pin_set,'unlocked':bool(pin_set and _session(request)),
            'display_name':PROFESSOR_NAME,'users':users}


@app.get('/api/changes')
def changes(seen:int=0,u=Depends(current_user),request:Request=None):
    '''Polled by every open screen: has someone else saved since this screen was loaded?'''
    rev=_REV
    other=newer_change(_session(request)['key'],seen)
    return {'rev':rev,'changed_by':other['name'] if other else None}


def professor_only(u):
    if not u['is_professor']:raise HTTPException(403,'교수님만 바꿀 수 있는 설정입니다.')


@app.get('/api/access')
def access_settings(request:Request,u=Depends(current_user)):
    with db() as c:
        return {'users':login_users(c),'professor_id':professor_user_id(c),'can_manage':u['is_professor'],
                'is_server_pc':is_local(request),'remote_host':_REMOTE_HOST,
                'backup_dir':str(backup_dir(c)),'last_backup':last_backup(c),'backup_error':_BACKUP_ERROR}


@app.post('/api/access/users')
def save_access_user(p:dict,u=Depends(current_user)):
    '''Register a user, or give an existing one a new PIN.'''
    professor_only(u)
    name=required_text(p.get('name'),50,'이름');pin=pin_checked(p.get('pin'))
    if len(pin)<6:raise HTTPException(422,'추가 사용자의 인증번호는 숫자 6자리 이상이어야 합니다.')
    if p.get('pin_confirm')!=pin:raise HTTPException(422,'확인용 인증번호가 일치하지 않습니다.')
    with db(write=True) as c:
        found=c.execute('SELECT id FROM users WHERE display_name=? ORDER BY id LIMIT 1',(name,)).fetchone()
        uid=found['id'] if found else c.execute('INSERT INTO users(display_name) VALUES(?)',(name,)).lastrowid
        if uid==professor_user_id(c):raise HTTPException(422,'교수님 인증번호는 [인증번호 변경]에서 바꿔 주세요.')
        set_setting(c,f'pin_hash:{uid}',hash_pin(pin))
        audit(c,u['id'],'access.user.save',uid,{'name':name})
    end_sessions(uid)
    return {'ok':True}


@app.delete('/api/access/users/{uid}')
def remove_access_user(uid:int,u=Depends(current_user)):
    professor_only(u)
    with db(write=True) as c:
        if not get_setting(c,f'pin_hash:{uid}'):raise HTTPException(404,'등록된 사용자가 아닙니다.')
        c.execute('DELETE FROM app_settings WHERE key=?',(f'pin_hash:{uid}',))
        audit(c,u['id'],'access.user.remove',uid)
    end_sessions(uid)
    return {'ok':True}


@app.post('/api/access/server')
def save_server_settings(p:dict,request:Request,u=Depends(current_user)):
    professor_only(u)
    if not is_local(request):raise HTTPException(403,'접속 주소와 백업 폴더는 서버 PC에서만 바꿀 수 있습니다.')
    host=re.sub(r'^https?://|/.*$','',str(p.get('remote_host') or '').strip().lower())
    if host and not re.fullmatch(r'[a-z0-9-]+(\.[a-z0-9-]+)*\.ts\.net',host):
        raise HTTPException(422,'Tailscale 주소(…ts.net)만 등록할 수 있습니다.')
    folder=str(p.get('backup_dir') or '').strip()
    if folder and not (Path(folder).is_absolute() and Path(folder).is_dir()):
        raise HTTPException(422,'백업 폴더를 찾을 수 없습니다. 이미 있는 폴더의 전체 경로를 입력해 주세요.')
    if folder and Path(folder)==DATA_DIR.parent/'backups':folder=''   # default moves along with the program folder
    with db(write=True) as c:
        set_setting(c,'remote_host',host or None);set_setting(c,'backup_dir',folder or None)
        audit(c,u['id'],'access.server','server',{'remote_host':host,'backup_dir':folder})
        load_remote_host(c)
    daily_backup()
    return {'ok':True,'backup_error':_BACKUP_ERROR}


AUTO_BACKUPS_KEPT = 30
_BACKUP_ERROR = None


def backup_dir(c) -> Path:
    return Path(get_setting(c,'backup_dir') or DATA_DIR.parent/'backups')


def last_backup(c):
    found=sorted(backup_dir(c).glob('payroll_auto_*.zip'))
    return found[-1].name if found else None


def write_backup(target: Path) -> Path:
    '''Consistent database copy plus attachments; the zip appears only once complete.'''
    target.parent.mkdir(parents=True,exist_ok=True)
    tmp=DATA_DIR/f'.backup_{secrets.token_hex(4)}.sqlite3';part=target.with_suffix('.part')
    try:
        src=db_connect();dst=sqlite3.connect(str(tmp))
        try:src.backup(dst)
        finally:dst.close();src.close()
        with zipfile.ZipFile(part,'w',zipfile.ZIP_DEFLATED) as z:
            z.write(tmp,'data/payroll.sqlite3')
            for f in UPLOAD_DIR.iterdir():
                if f.is_file():z.write(f,f'data/attachments/{f.name}')
        part.replace(target)
    finally:
        tmp.unlink(missing_ok=True);part.unlink(missing_ok=True)
    return target


def daily_backup() -> None:
    '''One automatic backup per day; manual backups are never pruned.'''
    global _BACKUP_ERROR
    try:
        with db() as c:folder=backup_dir(c)
        target=folder/f"payroll_auto_{datetime.now(KOREA_TZ):%Y%m%d}.zip"
        if not target.exists():write_backup(target)
        for old in sorted(folder.glob('payroll_auto_*.zip'))[:-AUTO_BACKUPS_KEPT]:old.unlink()
        _BACKUP_ERROR=None
    except Exception as exc:
        _BACKUP_ERROR=f'{type(exc).__name__}: {exc}';print('backup failed',_BACKUP_ERROR)


def _backup_loop() -> None:
    import time
    while True:
        daily_backup();time.sleep(3600)


@app.post('/api/auth/setup')
def setup_pin(p:dict,request:Request):
    """First launch only: the professor chooses the PIN, on the server PC itself."""
    if not is_local(request):raise HTTPException(403,'처음 인증번호는 서버 PC에서 정해 주세요.')
    pin=pin_checked(p.get('pin'))
    if p.get('pin_confirm')!=pin:
        raise HTTPException(422,'확인용 인증번호가 일치하지 않습니다.')
    with db(write=True) as c:
        if get_setting(c,'pin_hash'):
            raise HTTPException(409,'인증번호가 이미 설정되어 있습니다. 인증번호를 입력해 주세요.')
        set_setting(c,'pin_hash',hash_pin(pin))
        uid=professor_user_id(c)
        audit(c,uid,'access.pin.setup','local')
    resp=_JSONResponse({'ok':True})
    resp.headers['X-CSRF-Token']=_new_session(resp,request,uid)
    return resp


@app.post('/api/auth/unlock')
def unlock(p:dict,request:Request):
    import time
    with db() as c:
        uid=p.get('user_id') or professor_user_id(c)
        if uid not in [x['id'] for x in login_users(c)]:raise HTTPException(401,'등록된 사용자가 아닙니다.')
        stored=get_setting(c,pin_key(c,uid))
    guard=_PIN_GUARD.setdefault(uid,{'failures':0,'locked_until':0.0})
    wait=guard['locked_until']-time.monotonic()
    if wait>0:
        raise HTTPException(429,f'인증번호를 여러 번 틀렸습니다. {int(wait)+1}초 후 다시 시도해 주세요.')
    pin=p.get('pin')
    if not stored:
        raise HTTPException(409,'아직 인증번호가 설정되지 않았습니다.')
    if not isinstance(pin,str) or not verify_pin(pin,stored):
        guard['failures']+=1
        if guard['failures']>=5:
            # 30 s after five failures, doubling for each further failure (max 15 min).
            delay=min(900,30*2**(guard['failures']-5))
            guard['locked_until']=time.monotonic()+delay
            raise HTTPException(429,f'인증번호를 {guard["failures"]}회 틀렸습니다. {delay}초 후 다시 시도해 주세요.')
        raise HTTPException(401,'인증번호가 올바르지 않습니다.')
    guard.update(failures=0,locked_until=0.0)
    resp=_JSONResponse({'ok':True})
    resp.headers['X-CSRF-Token']=_new_session(resp,request,uid)
    return resp


@app.post('/api/auth/lock')
def lock(request:Request):
    token=request.cookies.get(COOKIE,'')
    if token:
        with _SESSION_LOCK:
            _SESSIONS.pop(hashlib.sha256(token.encode()).hexdigest(),None)
    resp=_JSONResponse({'ok':True})
    resp.delete_cookie(COOKIE,path='/')
    return resp


@app.post('/api/auth/change-pin')
def change_pin(p:dict,u=Depends(current_user)):
    current=p.get('current_pin')
    new=pin_checked(p.get('new_pin'))
    if p.get('new_pin_confirm')!=new:
        raise HTTPException(422,'새 인증번호 확인이 일치하지 않습니다.')
    with db(write=True) as c:
        if not isinstance(current,str) or not verify_pin(current,get_setting(c,pin_key(c,u['id']))):
            raise HTTPException(403,'현재 인증번호가 올바르지 않습니다.')
        if current==new:
            raise HTTPException(422,'현재와 다른 인증번호를 입력해 주세요.')
        if not u['is_professor'] and len(new)<6:
            raise HTTPException(422,'추가 사용자의 인증번호는 숫자 6자리 이상이어야 합니다.')
        set_setting(c,pin_key(c,u['id']),hash_pin(new))
        audit(c,u['id'],'access.pin.change','local')
    return {'ok':True}


@app.get('/api/me')
def me(u=Depends(current_user)):
    return {'id':u['id'],'display_name':u['display_name'],'role':u['role'],'is_professor':u['is_professor'],'csrf':u['csrf']}


def cascade_researcher_soft_delete(c,rid,actor):
    one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
    c.execute('UPDATE researchers SET deleted_at=? WHERE id=?',(now(),rid))
    audit(c,actor,'researcher.delete',rid,{'mode':'hidden'})
    return []


def academic_stage_display(stage: str, program: str) -> str:
    """Display the academic stage separately from the lab's internship track."""
    if stage == 'ADMISSION_PENDING':
        return '입학 정보 확인 필요'
    if stage == 'INTERN':
        return '학사' if program in ('MASTER','INTEGRATED') else '입학 전'
    if stage == 'NOT_ENROLLED':
        return '입학예정'
    if stage == 'GRADUATED':
        return '졸업'
    if program == 'INTEGRATED' and stage == 'MASTER':
        return '석박통합(석사)'
    if program == 'INTEGRATED' and stage == 'DOCTOR':
        return '석박통합(박사)'
    return {'MASTER': '석사', 'DOCTOR': '박사'}.get(stage, stage)


def researcher_is_graduated(r, today_month: str | None = None) -> bool:
    '''Explicit graduation or end of the registered graduation month.

    The UI stores graduation as a YYYY-MM value, not an exact day; it becomes
    graduated on day 1 of the following month in Korea. Classification does
    not alter immutable payroll, payment or refund documents.
    '''
    month=today_month or korea_current_month()
    g=graduation_month_of(r)
    return bool(('manual_graduated' in r.keys() and r['manual_graduated']) or (g and g<month))


# Explicit cohort positions take precedence within a degree and admission month.
# Use fingerprints so the public client does not contain the lab roster.
_COHORT_POSITIONS = {
    '2ac7e308e2a960931a6f8789406d2d24b388025580bbd1e210944336be2f5396': 0,
    '870284711cac450962beef01fa2eb6e8009b17fe81b103604a7b59e15822c72e': 1,
    '8664e800b42cd4fc5f57e6c37c925a73d6e045021e0fc722f4c3b0b14cd6ca39': 2,
    'e466c1404730c56dec34ba0e29d38f25591a2874807c418e30911de2c5cf3f02': 3,
    '7620885dfb06bfd5c08a60f40cd752cf9c13c98f1d2ff553b71fba5a9f64d0b1': 3,
    'f366e3e416e51e966a2e1032a51b3025ca8b5c19545bfbd69689245328788aab': 4,
    '0baf967b988843170fff59c230cb5d59bf9b952d09541b5e75425df7dbe576f9': 0,
    '5d810b44766756dcda8c19c5b50c4fb5a2ffba4342556ff41c03f4c62f018e54': 1,
    '110cfcb161750135bff414f3dc694f5825e5b1de1d2a059823142d8c29fcd4c2': 2,
    '2f1e5f0886a9b512b162ae1ec9bec177421688972128cf7df12145b4e546b755': 3,
    '8094802886d42f46ab9500089fc584f436c7c71a40c0f4bae6bc230779634395': 4,
}


def researcher_order(c):
    today=korea_current_month()
    profiles={}
    for period in rows(c,'''SELECT researcher_id,stage,program_type,admission_date
        FROM researcher_academic_periods WHERE start_month<=? ORDER BY start_month,id''',(today,)):
        profiles[period['researcher_id']]=period
    def key(r):
        profile=profiles.get(r['id'],{})
        degree=profile.get('stage') or r['degree']
        admission=(profile.get('admission_date') or r['admission_date'] or '9999-12')[:7]
        integrated=(profile.get('program_type') or r['official_program'])=='INTEGRATED'
        fingerprint=hashlib.sha256((admission+'|'+r['name'].strip()).encode()).hexdigest()
        return (degree!='DOCTOR',admission,_COHORT_POSITIONS.get(fingerprint,100),
                not integrated,r['id'])
    roster=rows(c,'SELECT id,name,degree,admission_date,official_program FROM researchers')
    return {r['id']:i for i,r in enumerate(sorted(roster,key=key))}


def ordered_people(c,people):
    rank=researcher_order(c)
    return sorted(people,key=lambda r:rank.get(r.get('researcher_id',r.get('id')),len(rank)))


@app.get('/api/researchers')
def list_researchers(sort:str='doctor_admission',degree:str='ALL',include_deleted:bool=False,
                     hide_graduated:bool=False,graduation_view:str='ALL',u=Depends(current_user)):
    '''Return researcher records with separate active/graduated/deleted views.'''
    enum(sort,('doctor_admission','registered','recent','masters','doctors','name'),'연구원 정렬')
    enum(degree,('ALL','MASTER','DOCTOR'),'학위 필터')
    enum(graduation_view,('ALL','ACTIVE','GRADUATED'),'졸업자 표시 대상')
    orders={'doctor_admission':'r.id ASC','registered':'r.id ASC','recent':'r.id DESC',
            'masters':"CASE r.degree WHEN 'MASTER' THEN 0 ELSE 1 END,r.id ASC",
            'doctors':"CASE r.degree WHEN 'DOCTOR' THEN 0 ELSE 1 END,r.id ASC",
            'name':'r.name COLLATE NOCASE ASC,r.id ASC'}
    with db() as c:
        params=[]
        clauses=[]
        query='SELECT r.* FROM researchers r'
        if not include_deleted:
            clauses.append('r.deleted_at IS NULL')
        # Degree filtering is based on the CURRENT academic stage below,
        # not the degree originally registered for an integrated student.
        if clauses: query+=' WHERE '+' AND '.join(clauses)
        found=rows(c,query+' ORDER BY '+orders[sort],tuple(params))
    view='ACTIVE' if hide_graduated else graduation_view
    result=[]
    today=korea_current_month()
    for r in found:
        with db() as c:
            _,stage=period_profile(c,r,today)
            current_salary=salary_detail(c,r,today) if today>=OPERATIONS_START_MONTH else None
            grad=researcher_is_graduated(r,today)
            # Preserve the last recorded degree for graduated researchers; do
            # not create payroll entries merely to display historical status.
            displayed_stage=stage
            last=None
            if displayed_stage is None and grad:
                last=c.execute('''SELECT stage,program_type FROM researcher_academic_periods
                     WHERE researcher_id=? AND start_month<=?
                     ORDER BY start_month DESC,id DESC LIMIT 1''',(r['id'],today)).fetchone()
            if last:
                displayed_stage=dict(last)
            initial_month=(r['admission_date'][:7] if r.get('admission_date') else r['payroll_start'])
            pending_track='DOCTOR' if r.get('official_program')=='DOCTOR' else raw_track(c,r['id'],initial_month)
            enrolled_track=(effective_track(c,r['id'],today) if stage and stage['stage']=='MASTER' else None)
            pre_admission=base_setting_at(c,r['id'],today,'INTERN') if stage and stage['stage']=='INTERN' else None
        live_degree=('DOCTOR' if displayed_stage and displayed_stage['stage']=='DOCTOR' else
                     'DOCTOR' if displayed_stage and displayed_stage['stage']=='INTERN' and r['official_program']=='DOCTOR' else
                     'MASTER' if displayed_stage and displayed_stage['stage'] in ('MASTER','INTERN') else r['degree'])
        if degree!='ALL' and live_degree!=degree: continue
        if view=='ACTIVE' and grad: continue
        if view=='GRADUATED' and not grad: continue
        # An explicitly recorded internship can be shown before its paid period.
        eligible_intern=(stage and stage['stage']=='INTERN'
                         and (r['internship_start'] or today>=max(r['payroll_start'],OPERATIONS_START_MONTH)))
        effective_stage=(('NOT_ENROLLED' if not eligible_intern else 'INTERN') if
                         stage and stage['stage']=='INTERN' else stage['stage'] if stage else
                         'NOT_ENROLLED' if r.get('admission_date') and today<r['admission_date'][:7]
                         else displayed_stage['stage'] if displayed_stage else r['degree'])
        current_track=(current_salary.get('track') if current_salary else
                       'TALENT' if pre_admission and pre_admission['kind']=='TALENT'
                       else 'INTERN' if effective_stage=='INTERN'
                       else 'DOCTOR' if effective_stage=='DOCTOR'
                       else enrolled_track if effective_stage=='MASTER'
                       else None)
        # Planned master's track is retained even while the researcher is an
        # intern; integrated doctoral phase is always DOCTOR regardless of it.
        planned_track=(None if r['admission_profile_pending'] else
                       'DOCTOR' if effective_stage=='DOCTOR' else pending_track)
        result.append({**r,'current_academic_stage':effective_stage,
                       'current_degree':live_degree,
                       'current_academic_label':academic_stage_display(effective_stage,r['official_program']),
                       'current_internal_track':current_track,
                       'planned_internal_track':planned_track,
                       'current_base_krw':current_salary.get('base_krw') if current_salary else None,
                       'is_graduated':grad,'graduation_status':('GRADUATED' if grad else 'ACTIVE'),
                       'graduation_method':('MANUAL' if r.get('manual_graduated') else ('DATE' if grad else None))})
    if sort=='doctor_admission':
        with db() as c:
            result=ordered_people(c,result)
    if sort in ('masters','doctors'):
        preferred='MASTER' if sort=='masters' else 'DOCTOR'
        result.sort(key=lambda p:(p['current_degree']!=preferred,p['id']))
    return result


@app.patch('/api/researchers/{rid}/graduate')
def mark_researcher_graduated(rid:int,p:dict,u=Depends(current_user)):
    '''Manually group/ungroup a person as a graduate; never modify pay ledgers.'''
    allowed(u,'ADMIN')
    graduated=p.get('graduated')
    if not isinstance(graduated,bool):
        raise HTTPException(422,'졸업 처리 여부는 true 또는 false여야 합니다.')
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if r['deleted_at']:
            raise HTTPException(409,'삭제된 연구원은 먼저 복구해 주세요.')
        if not graduated and graduation_month_of(r) and graduation_month_of(r)<korea_current_month():
            raise HTTPException(409,'졸업예정월이 이미 지났습니다. 기본정보의 졸업월을 정정하면 자동 분류가 바뀝니다.')
        if bool(r['manual_graduated'])!=graduated:
            c.execute('UPDATE researchers SET manual_graduated=? WHERE id=?',(int(graduated),rid))
        updated=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if bool(r['manual_graduated'])!=graduated:
            audit(c,u['id'],'researcher.graduation',rid,{'old':bool(r['manual_graduated']),'new':graduated})
    return {'researcher_id':rid,'is_graduated':researcher_is_graduated(updated),
            'manual_graduated':graduated,
            'notice':'졸업자 표시 분류를 변경했습니다. 과거 지급·결정인건비·환수 기록은 변경되지 않습니다.'}


@app.post('/api/researchers')
def add_researcher(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    name=required_text(p.get('name'),100,'이름')
    dept=enum(p.get('department'),DEPTS,'소속')
    program=enum(p.get('official_program',p.get('degree','MASTER')),
                 ('MASTER','DOCTOR','INTEGRATED'),'공식 학위과정')
    # DOCTOR is not a selectable internal track for master's enrollment.
    # For a doctorate the academic stage owns the track; input cannot override it.
    track='DOCTOR' if program=='DOCTOR' else enum(p.get('track','MASTER'),('MASTER','LINKED_MASTER'),'석사 단계 연구실 트랙')
    degree=enum(p.get('degree','DOCTOR' if program=='DOCTOR' else 'MASTER'),('MASTER','DOCTOR'),'현재 학위단계')
    birth=birthday_checked(p.get('birth_date'))
    adm=date_checked(p['admission_date']) if p.get('admission_date') else None
    start=month_checked(adm[:7] if adm else p.get('start_month',OPERATIONS_START_MONTH),allow_historical=True)
    ps=month_checked(p.get('payroll_start',start),allow_historical=True)
    if adm and ps < add_months(adm[:7],-2):
        raise HTTPException(422,'입학 전 인턴 인건비 시작월은 입학월 최대 2개월 전부터 설정할 수 있습니다.')
    pe=month_checked(p['payroll_end'],allow_historical=True) if p.get('payroll_end') else None
    if pe and pe<ps: raise HTTPException(422,'급여 종료월은 시작월 이후여야 합니다.')
    if p.get('graduation_month'):
        grad_month=month_checked(p['graduation_month'],allow_historical=True)
        graduation=f'{grad_month}-01'  # legacy date field, month is authoritative
    else:
        graduation=date_checked(p['expected_graduation']) if p.get('expected_graduation') else None
        grad_month=graduation[:7] if graduation else None
    if grad_month and grad_month<start:
        raise HTTPException(422,'졸업예정월은 입학월보다 이전일 수 없습니다.')
    with db(write=True) as c:
        cur=c.execute('''INSERT INTO researchers(name,department,degree,admission_date,
                expected_graduation,graduation_month,payroll_start,payroll_end,
                birth_date,official_program) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                     (name,dept,degree,adm,graduation,grad_month,ps,pe,birth,program))
        rid=cur.lastrowid
        c.execute('INSERT INTO track_changes(researcher_id,from_month,to_track,action,status,reason,created_by,decided_by,decided_at) VALUES(?,?,?,?,?,?,?,?,?)',
                  (rid,start,track,'SET','APPROVED','최초 등록',u['id'],u['id'],now()))
        if program=='INTEGRATED' and not adm:
            raise HTTPException(422,'석박통합 과정은 석사 24개월·박사 36개월을 정하려면 입학일이 필요합니다.')
        create_academic_periods(c,rid,program,adm,ps,grad_month)
        audit(c,u['id'],'researcher.create',rid,{'department':dept,'track':track,'official_program':program})
    return {'id':rid}


@app.patch('/api/researchers/{rid}')
def edit_researcher(rid:int,p:dict,u=Depends(current_user)):
    """Directly overwrite normal researcher profile data. Only track switches are periodized.

    This endpoint never mutates paid records, archived payroll snapshots, or
    historical tracking events. Correcting the original payroll start may move
    the FIRST track effective month backwards, without adding a switch event.
    """
    allowed(u,'ADMIN')
    accepted={'name','department','degree','birth_date','official_program','admission_date','graduation_month','internship_start',
              'payroll_start','payroll_end','archived'}
    unknown=set(p)-accepted
    if unknown:
        raise HTTPException(422,'\uC218\uC815\uD560 \uC218 \uC5C6\uB294 \uC5F0\uAD6C\uC6D0 \uC815\uBCF4\uAC00 \uD3EC\uD568\uB418\uC5B4 \uC788\uC2B5\uB2C8\uB2E4.')
    if not p:
        raise HTTPException(422,'\uC218\uC815\uD560 \uD56D\uBAA9\uC744 \uC120\uD0DD\uD558\uC138\uC694.')
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if r['deleted_at']:
            raise HTTPException(409,'삭제 목록에 있는 연구원을 먼저 복구해 주세요.')
        updated=dict(r)
        if 'name' in p: updated['name']=required_text(p['name'],100,'\uC774\uB984')
        if 'department' in p: updated['department']=enum(p['department'],DEPTS,'\uC18C\uC18D')
        if 'degree' in p: updated['degree']=enum(p['degree'],('MASTER','DOCTOR'),'현재 학위단계')
        if 'birth_date' in p: updated['birth_date']=birthday_checked(p['birth_date'])
        if 'official_program' in p:
            updated['official_program']=enum(p['official_program'],('MASTER','DOCTOR','INTEGRATED'),'공식 학위과정')
        if 'admission_date' in p:
            updated['admission_date']=date_checked(p['admission_date']) if p['admission_date'] else None
        if r['admission_profile_pending'] and not updated['admission_date']:
            raise HTTPException(422,'입학 예정월을 입력해 주세요.')
        if 'internship_start' in p:
            updated['internship_start']=month_checked(p['internship_start'],allow_historical=True) if p['internship_start'] else None
        if updated['internship_start'] and (not updated['admission_date'] or
                updated['internship_start']>=updated['admission_date'][:7]):
            raise HTTPException(422,'인턴 시작월은 입학월보다 앞서야 합니다.')
        if r['admission_profile_pending'] and {'department','official_program'}<=p.keys():
            updated['admission_profile_pending']=0
        if 'payroll_start' in p: updated['payroll_start']=month_checked(p['payroll_start'],allow_historical=True)
        if 'payroll_end' in p:
            updated['payroll_end']=month_checked(p['payroll_end'],allow_historical=True) if p['payroll_end'] else None
        if 'graduation_month' in p:
            updated['graduation_month']=month_checked(p['graduation_month'],allow_historical=True) if p['graduation_month'] else None
            updated['expected_graduation']=(updated['graduation_month']+'-01') if updated['graduation_month'] else None
        if 'archived' in p:
            if p['archived'] not in (True,False,0,1):
                raise HTTPException(422,'\uC0AC\uC6A9 \uC0C1\uD0DC\uB97C \uD655\uC778\uD558\uC138\uC694.')
            updated['archived']=1 if p['archived'] else 0
        if updated['payroll_end'] and updated['payroll_end']<updated['payroll_start']:
            raise HTTPException(422,'\uC778\uAC74\uBE44 \uC885\uB8CC\uC6D4\uC740 \uC2DC\uC791\uC6D4\uBCF4\uB2E4 \uC774\uB97C \uC218 \uC5C6\uC2B5\uB2C8\uB2E4.')
        if updated['graduation_month'] and updated['admission_date'] and updated['graduation_month']<updated['admission_date'][:7]:
            raise HTTPException(422,'졸업예정월은 입학월보다 이전일 수 없습니다.')
        if updated['admission_date'] and updated['payroll_start']<add_months(updated['admission_date'][:7],-2):
            raise HTTPException(422,'입학 전 인턴은 최대 두 달 전에만 급여를 시작할 수 있습니다.')
        # If initially registered too late, correct its initial effective date
        # instead of adding a fictitious track change to the history.
        first=c.execute("""SELECT * FROM track_changes WHERE researcher_id=? AND status='APPROVED'
                            ORDER BY from_month,id LIMIT 1""",(rid,)).fetchone()
        moved_initial=False
        aligned_start=(updated['admission_date'][:7] if updated['admission_date'] else updated['payroll_start'])
        if first and aligned_start<first['from_month']:
            if first['action']!='SET' or c.execute("""SELECT 1 FROM track_changes
                    WHERE researcher_id=? AND status='APPROVED' AND from_month=?""",
                    (rid,aligned_start)).fetchone():
                raise HTTPException(409,'\uCD5C\uCD08 \uD2B8\uB799 \uC774\uB825\uACFC \uC2DC\uC791\uC6D4\uC744 \uD655\uC778\uD558\uC138\uC694.')
            if c.execute('SELECT 1 FROM legacy_months WHERE researcher_id=? AND month>=? AND month<?',
                         (rid,aligned_start,first['from_month'])).fetchone():
                raise HTTPException(409,'\uAE30\uC874 \uACFC\uAC70 \uAE09\uC5EC \uC790\uB8CC\uC640 \uAE30\uAC04\uC774 \uACB9\uCE69\uB2C8\uB2E4.')
            c.execute('UPDATE track_changes SET from_month=? WHERE id=?',
                      (aligned_start,first['id']))
            moved_initial=True
        if not first and updated['payroll_start']!=r['payroll_start']:
            raise HTTPException(409,'\uC801\uC6A9\uD560 \uCD5C\uCD08 \uD2B8\uB799 \uC815\uBCF4\uAC00 \uC5C6\uC2B5\uB2C8\uB2E4.')
        fields=['name','department','degree','birth_date','official_program','admission_date','expected_graduation',
                'graduation_month','payroll_start','payroll_end','archived','internship_start','admission_profile_pending']
        c.execute('UPDATE researchers SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',
                  tuple(updated[k] for k in fields)+(rid,))
        changed=[k for k in fields if updated[k]!=r[k]]
        if {'official_program','admission_date'} & set(changed) or ('payroll_start' in changed and not updated['admission_date']):
            # Explicit profile correction: rewrite only academic classification rows.
            # Salary snapshots and payment ledgers are never mutated.
            if updated['official_program']=='INTEGRATED' and not updated['admission_date']:
                raise HTTPException(422,'석박통합 과정은 정확한 입학일이 필요합니다.')
            c.execute('DELETE FROM researcher_academic_periods WHERE researcher_id=?',(rid,))
            create_academic_periods(c,rid,updated['official_program'],updated['admission_date'],
                                    updated['payroll_start'],updated['graduation_month'])
        elif 'graduation_month' in changed:
            # The latest enrolled academic stage owns the expected graduation.
            latest=c.execute('''SELECT id FROM researcher_academic_periods
                  WHERE researcher_id=? ORDER BY start_month DESC LIMIT 1''',(rid,)).fetchone()
            if latest:
                c.execute('UPDATE researcher_academic_periods SET graduation_month=? WHERE id=?',
                          (updated['graduation_month'],latest['id']))
        if changed or moved_initial:
            audit(c,u['id'],'researcher.update',rid,{
                k:{'before':r.get(k),'after':updated[k]} for k in changed})
        historical=bool(set(changed)&{'department','payroll_start','payroll_end','graduation_month','archived'})
        finalized=rows(c,"""SELECT DISTINCT month FROM month_versions
                      WHERE status='APPROVED' ORDER BY month""") if historical else []
    return {'researcher_id':rid,'updated_fields':changed,'initial_track_start_aligned':moved_initial,
            'existing_finalized_months':[x['month'] for x in finalized],
            'record':{k:updated[k] for k in fields}}


@app.get('/api/researchers/{rid}/monthly-status')
def researcher_monthly_status(rid:int,year:int=2027,u=Depends(current_user)):
    """Explain phase, internal track and pay for each month, without changing data."""
    allowed(u,'ADMIN','APPROVER')
    if year<2027 or year>2100:
        raise HTTPException(422,'학적·인건비 미리보기는 2027년부터 가능합니다.')
    with db() as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        months=[]
        for mm in range(1,13):
            month=f'{year:04d}-{mm:02d}'
            profile,stage=period_profile(c,r,month)
            status=(stage['stage'] if stage else 'NOT_ENROLLED')
            after_graduation=bool(graduation_month_of(r) and month>graduation_month_of(r))
            version=best_version(c,month)
            effective=salary_detail(c,r,month,version['id'] if version else None)
            if after_graduation:
                status='GRADUATED'
            months.append({'month':month,'academic_stage':status,
                           'academic_label':academic_stage_display(status, r['official_program']),
                           'internal_track':effective.get('track') if effective else ('INTERN' if status=='INTERN' else None),
                           'base_label':effective.get('base_label') if effective else None,
                           'base_krw':effective.get('base_krw') if effective else (0 if after_graduation else None),
                           'incentive_krw':(effective.get('lead_bonus_krw',0)+effective.get('participant_bonus_krw',0)) if effective else None,
                           'salary_krw':effective.get('salary_krw') if effective else None,
                           'payable':bool(effective),
                           'no_pay_reason':'졸업 후에는 월별 상세 결정인건비에서 예외로 입력할 수 있습니다.' if after_graduation and not effective else None,
                           'error':effective.get('error') if effective else None})
        current=korea_current_month()
        return {'researcher_id':rid,'year':year,'as_of':current,'months':months,
                'note':'입학 전 2개월 월 50만원 지원은 2027년 2월까지만 적용됩니다.'}


@app.get('/api/researchers/{rid}/base-settings')
def list_base_settings(rid:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        return rows(c,'SELECT * FROM researcher_base_settings WHERE researcher_id=? ORDER BY start_month,id',(rid,))


@app.post('/api/researchers/{rid}/base-settings')
def save_base_setting(rid:int,p:dict,u=Depends(current_user)):
    '''Add a per-person base-pay setting; the same kind and start month is overwritten.'''
    allowed(u,'ADMIN')
    kind=enum(p.get('kind'),tuple(BASE_SETTINGS),'기본급 설정 종류')
    start=month_checked(p.get('start_month'))
    end=month_checked(p['end_month']) if p.get('end_month') else None
    if end and end<start:raise HTTPException(422,'종료월은 시작월보다 이전일 수 없습니다.')
    amount=money(p['amount_krw']) if p.get('amount_krw') is not None and kind!='EXCLUDE' else None
    if kind in ('TALENT','MANUAL') and amount is None:raise HTTPException(422,'월 금액을 입력해 주세요.')
    note=str(p.get('note') or '').strip()
    if len(note)>500:raise HTTPException(422,'메모는 500자 이하입니다.')
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if r['deleted_at']:raise HTTPException(409,'삭제된 연구원은 먼저 복구해 주세요.')
        periods=rows(c,'SELECT stage,start_month,end_month FROM researcher_academic_periods WHERE researcher_id=?',(rid,))
        if kind=='NRF' and not any(x['stage']=='DOCTOR' and (not end or x['start_month']<=end)
                                   and (not x['end_month'] or x['end_month']>=start) for x in periods):
            raise HTTPException(422,'연구재단 연구장려금은 박사 단계인 기간에만 설정할 수 있습니다.')
        if kind in ('TALENT','EXCLUDE') and not (periods and start<min(x['start_month'] for x in periods)):
            raise HTTPException(422,'이 설정은 입학 전 기간에만 적용됩니다. 시작월은 입학월보다 앞서야 합니다.')
        c.execute('''INSERT INTO researcher_base_settings(researcher_id,kind,start_month,end_month,amount_krw,note,created_by)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(researcher_id,kind,start_month) DO UPDATE SET end_month=excluded.end_month,
            amount_krw=excluded.amount_krw,note=excluded.note,created_by=excluded.created_by,updated_at=CURRENT_TIMESTAMP''',
            (rid,kind,start,end,amount,note,u['id']))
        audit(c,u['id'],'salary.base_setting',rid,{'kind':kind,'from':start,'to':end,'amount_krw':amount})
    return {'ok':True}


@app.delete('/api/researchers/{rid}/base-settings/{sid}')
def delete_base_setting(rid:int,sid:int,u=Depends(current_user)):
    allowed(u,'ADMIN')
    with db(write=True) as c:
        old=one(c,'SELECT * FROM researcher_base_settings WHERE id=? AND researcher_id=?',(sid,rid))
        c.execute('DELETE FROM researcher_base_settings WHERE id=?',(sid,))
        audit(c,u['id'],'salary.base_setting.delete',rid,{k:old[k] for k in ('kind','start_month','end_month','amount_krw')})
    return {'ok':True}


@app.get('/api/researchers/{rid}/academic-history')
def academic_history(rid:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        return rows(c,'SELECT * FROM researcher_academic_periods WHERE researcher_id=? ORDER BY start_month,id',(rid,))


@app.post('/api/researchers/{rid}/advance-doctorate')
def advance_doctorate(rid:int,p:dict,u=Depends(current_user)):
    # Same person, new doctoral stage; earlier history remains intact.
    allowed(u,'ADMIN')
    start=operational_month(p.get('start_month'))
    adm=date_checked(p.get('admission_date'))
    grad=month_checked(p['graduation_month']) if p.get('graduation_month') else None
    if grad and grad<start:raise HTTPException(422,'박사 졸업예정월은 진학월보다 빠를 수 없습니다.')
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if r['deleted_at']:raise HTTPException(409,'삭제된 연구원은 진학 처리할 수 없습니다.')
        current=c.execute('''SELECT * FROM researcher_academic_periods
          WHERE researcher_id=? ORDER BY start_month DESC,id DESC LIMIT 1''',(rid,)).fetchone()
        if current and current['stage']=='DOCTOR':
            raise HTTPException(409,'이미 박사 단계로 등록되어 있습니다.')
        if current and start<=current['start_month']:
            raise HTTPException(422,'새 진학월은 기존 석사 입학월 이후여야 합니다.')
        if c.execute('SELECT 1 FROM track_changes WHERE researcher_id=? AND from_month=?',(rid,start)).fetchone():
            raise HTTPException(409,'이 월에 이미 트랙 변경이 있습니다.')
        if current:
            c.execute('UPDATE researcher_academic_periods SET end_month=? WHERE id=?',
                      (add_months(start,-1),current['id']))
        else:
            create_academic_periods(c,rid,'MASTER',r['admission_date'],r['payroll_start'],r['graduation_month'])
            c.execute('''UPDATE researcher_academic_periods SET end_month=? WHERE researcher_id=?''',
                      (add_months(start,-1),rid))
        c.execute('''INSERT INTO researcher_academic_periods
             (researcher_id,program_type,stage,start_month,end_month,graduation_month,admission_date,note)
             VALUES(?,'DOCTOR','DOCTOR',?,NULL,?,?,'석사 졸업 후 박사 진학')''',
             (rid,start,grad,adm))
        c.execute('''INSERT INTO track_changes
             (researcher_id,from_month,to_track,action,status,reason,created_by,decided_at)
             VALUES(?,?,'DOCTOR','SET','APPROVED','박사 진학',?,?)''',(rid,start,u['id'],now()))
        c.execute('''UPDATE researchers SET degree='DOCTOR',official_program='DOCTOR',
             admission_date=?,graduation_month=?,expected_graduation=?,payroll_end=NULL,
             archived=0,manual_graduated=0 WHERE id=?''',
             (adm,grad,grad+'-01' if grad else None,rid))
        audit(c,u['id'],'track.applied',rid,{'action':'DOCTORATE_ENTRY','month':start})
    return {'researcher_id':rid,'doctoral_start':start,'same_researcher_id':True}


@app.patch('/api/researchers/{rid}/track/{tid}')
def correct_track_record(rid:int,tid:int,p:dict,u=Depends(current_user)):
    """Correct a mistakenly entered SET track event in-place; no new switch event."""
    allowed(u,'ADMIN')
    target=enum(p.get('to_track'),TRACKS,'\uD2B8\uB799')
    # Historical admissions may predate 2027. Track correction is distinct
    # from new payroll calculation and may reference original enrolment months.
    target_month=month_checked(p.get('from_month'),allow_historical=True)
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        _,academic=period_profile(c,r,target_month)
        if academic and academic['stage']=='DOCTOR' and target!='DOCTOR':
            raise HTTPException(422,'박사 단계는 연구실 트랙이 자동 박사이므로 다른 트랙으로 정정할 수 없습니다.')
        if academic and academic['stage']=='MASTER' and target=='DOCTOR':
            raise HTTPException(422,'석사 단계는 석사 또는 박사연계 석사 트랙만 지정할 수 있습니다.')
        event=one(c,'SELECT * FROM track_changes WHERE id=? AND researcher_id=?',(tid,rid))
        if event['status']!='APPROVED' or event['action']!='SET':
            raise HTTPException(409,'\uD2B8\uB799 \uD3EC\uAE30 \uB4F1 \uD658\uC218 \uAD00\uB828 \uAE30\uB85D\uC740 \uC9C1\uC811 \uC815\uC815\uD560 \uC218 \uC5C6\uC2B5\uB2C8\uB2E4.')
        if target_month<r['payroll_start']:
            raise HTTPException(422,'\uD2B8\uB799 \uC2DC\uC791\uC6D4\uC744 \uD655\uC778\uD558\uC138\uC694.')
        if c.execute("""SELECT 1 FROM track_changes WHERE researcher_id=? AND id<>? AND
                       from_month=? AND status='APPROVED'""",(rid,tid,target_month)).fetchone():
            raise HTTPException(409,'\uD574\uB2F9 \uC6D4\uC758 \uD2B8\uB799 \uAE30\uB85D\uC774 \uC774\uBBF8 \uC788\uC2B5\uB2C8\uB2E4.')
        # A refund depends on exact past effective tracks: never silently rewrite
        # its calculation by editing a prior record.
        if c.execute("""SELECT 1 FROM refund_cases WHERE researcher_id=? AND
                       case_type='TRACK_WITHDRAWAL'""",(rid,)).fetchone() or c.execute("""SELECT 1 FROM track_changes
                       WHERE researcher_id=? AND action='WITHDRAW' AND status='APPROVED'""",(rid,)).fetchone():
            raise HTTPException(409,'\uC774\uBBF8 \uD2B8\uB799 \uD3EC\uAE30 \uD658\uC218 \uB0B4\uC5ED\uC774 \uC788\uC5B4 \uC870\uD68C\uC640 \uC7AC\uC0B0\uC815\uC774 \uD544\uC694\uD569\uB2C8\uB2E4.')
        original=c.execute("""SELECT id,from_month FROM track_changes WHERE researcher_id=?
                          AND status='APPROVED' ORDER BY from_month,id LIMIT 1""",(rid,)).fetchone()
        if original and original['id']==tid and target_month>r['payroll_start']:
            raise HTTPException(422,'\uCD5C\uCD08 \uD2B8\uB799\uC740 \uC778\uAC74\uBE44 \uC2DC\uC791\uC6D4\uBD80\uD130 \uC801\uC6A9\uB418\uC5B4\uC57C \uD569\uB2C8\uB2E4.')
        if event['from_month']==target_month and event['to_track']==target:
            return {'id':tid,'corrected':False}
        c.execute('UPDATE track_changes SET from_month=?,to_track=? WHERE id=?',(target_month,target,tid))
        audit(c,u['id'],'track.entry.corrected',tid,{'from_month':target_month,'to_track':target})
    return {'id':tid,'corrected':True}


@app.patch('/api/researchers/{rid}/graduation')
def update_graduation(rid:int,p:dict,u=Depends(current_user)):
    """Legacy compatibility route. Graduation is a directly editable profile field.

    Existing approved payroll snapshots remain immutable. Impacted months must
    be reviewed in a new payroll revision, never silently overwritten.
    """
    allowed(u,'ADMIN')
    requested=p.get('graduation_month')
    grad=month_checked(requested) if requested else None
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        old=graduation_month_of(r)
        if grad and grad < r['payroll_start']:
            raise HTTPException(422,'졸업예정월은 급여 시작월보다 이전일 수 없습니다.')
        if old==grad:
            raise HTTPException(409,'이미 동일한 졸업예정월로 등록되어 있습니다.')
        c.execute("UPDATE researchers SET graduation_month=?,expected_graduation=? WHERE id=?",
                  (grad,f'{grad}-01' if grad else None,rid))
        audit(c,u['id'],'researcher.graduation',rid,{'before':old,'after':grad})
        months=[previous_month(x) for x in (old,grad) if x]
        affected=rows(c,"""SELECT DISTINCT month FROM month_versions
                   WHERE status IN ('APPROVED','SUPERSEDED') AND month>=?
                   ORDER BY month""",(min(months),)) if months else []
    return {'researcher_id':rid,'graduation_month':grad,
            'hold_months':[previous_month(grad),grad] if grad else [],
            'existing_finalized_months':[v['month'] for v in affected],
            'notice':'기존 확정기록은 보존합니다. 영향을 받는 월은 현재 작업본에서 다시 계산해 확인하세요.'}


@app.post('/api/researchers/{rid}/extend-start')
def extend_researcher_start(rid:int,p:dict,u=Depends(current_user)):
    """Compatibility alias for previously registered users with a late start.

    No new track event and no researcher profile audit record are created.
    """
    allowed(u,'ADMIN')
    start=month_checked(p.get('start_month'))
    with db() as c:
        r=one(c,'SELECT payroll_start FROM researchers WHERE id=?',(rid,))
        if start>=r['payroll_start']:
            raise HTTPException(422,'\uAE30\uC874 \uC778\uAC74\uBE44 \uC2DC\uC791\uC6D4\uBCF4\uB2E4 \uC774\uC804\uC744 \uC120\uD0DD\uD558\uC138\uC694.')
        first=c.execute("""SELECT to_track FROM track_changes WHERE researcher_id=?
                           AND status='APPROVED' ORDER BY from_month,id LIMIT 1""",(rid,)).fetchone()
        if p.get('track') and first and p['track']!=first['to_track']:
            raise HTTPException(422,'\uCD5C\uCD08 \uD2B8\uB799 \uC624\uB4F1\uB85D\uC740 \uB530\uB85C \uC815\uC815\uD558\uC138\uC694.')
    info=edit_researcher(rid,{'payroll_start':start},u)
    return {'researcher_id':rid,'requested_payroll_start':start,'status':'APPLIED',
            'initial_track_start_aligned':info['initial_track_start_aligned']}

@app.get('/api/researchers/{rid}/track')
def track_history(rid:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        data=rows(c,'SELECT * FROM track_changes WHERE researcher_id=? ORDER BY from_month,id',(rid,))
        for x in data:
            if x['status']=='APPROVED':x['status']='APPLIED'
        return data


@app.post('/api/researchers/{rid}/track')
def request_track(rid:int,p:dict,u=Depends(current_user)):
    """Track changes take effect when the payroll administrator records them."""
    allowed(u,'ADMIN')
    from_m=operational_month(p.get('from_month'))
    kind=enum(p.get('action','SET'),('SET','WITHDRAW'),'변경 종류')
    target=enum(p.get('to_track','MASTER'),TRACKS,'트랙')
    if kind=='WITHDRAW' and target!='MASTER':
        raise HTTPException(422,'박사연계 포기는 석사 트랙으로만 변경할 수 있습니다.')
    reason=required_text(p.get('reason'),600,'변경 사유')
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if from_m<r['payroll_start']:
            raise HTTPException(422,'급여 시작월 이전에는 시작월 변경 기능을 사용하세요.')
        if c.execute("""SELECT 1 FROM track_changes WHERE researcher_id=? AND from_month=?
                        AND status='APPROVED'""",(rid,from_m)).fetchone():
            raise HTTPException(409,'해당 월에 이미 적용된 트랙 변경 기록이 있습니다. 기존 기록을 확인하세요.')
        _,academic=period_profile(c,r,from_m)
        if academic and academic['stage']=='DOCTOR':
            raise HTTPException(422,'박사 단계는 연구실 트랙이 자동으로 박사로 설정됩니다. 트랙을 따로 변경할 수 없습니다.')
        if target=='DOCTOR':
            raise HTTPException(422,'석사 단계에서는 석사 또는 박사연계 석사 트랙만 선택합니다. 박사 진학은 학위과정에서 등록하세요.')
        old=raw_track(c,rid,from_m)
        if kind=='WITHDRAW' and old!='LINKED_MASTER':
            raise HTTPException(422,'박사연계 석사 트랙에서만 포기 처리할 수 있습니다.')
        retro=historical_linked_months(c,rid,from_m) if kind=='WITHDRAW' else []
        cur=c.execute("""INSERT INTO track_changes(researcher_id,from_month,to_track,action,status,reason,created_by,decided_at)
                          VALUES(?,?,?,?,'APPROVED',?,?,?)""",(rid,from_m,target,kind,reason,u['id'],now()))
        audit(c,u['id'],'track.applied',cur.lastrowid,
              {'researcher_id':rid,'month':from_m,'track':target,'kind':kind,'reason':reason,
               'retro_months':len(retro),'retroactive_differences':retro})
    return {'id':cur.lastrowid,'status':'APPLIED','retro_month_count':len(retro)}

def raw_track(c,rid,month):
    r=c.execute('''SELECT to_track FROM track_changes WHERE researcher_id=? AND status='APPROVED' AND from_month<=?
                   ORDER BY from_month DESC,id DESC LIMIT 1''',(rid,month)).fetchone()
    if r: return r['to_track']
    hist=c.execute('SELECT track FROM legacy_months WHERE researcher_id=? AND month=?',(rid,month)).fetchone()
    return hist['track'] if hist else None


def effective_track(c,rid,month):
    raw=raw_track(c,rid,month)
    if raw=='LINKED_MASTER' and c.execute('''SELECT 1 FROM track_changes WHERE researcher_id=? AND action='WITHDRAW'
               AND status='APPROVED' AND from_month>? LIMIT 1''',(rid,month)).fetchone():
        return 'MASTER'
    return raw


def historical_linked_months(c,rid,withdraw_month):
    r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
    froms=rows(c,"SELECT from_month FROM track_changes WHERE researcher_id=? AND to_track='LINKED_MASTER' AND status='APPROVED'",(rid,))
    leg=rows(c,"SELECT month FROM legacy_months WHERE researcher_id=? AND track='LINKED_MASTER'",(rid,))
    if not froms and not leg: return []
    first=min([x['from_month'] for x in froms]+[x['month'] for x in leg])
    months=[]
    # This wage rule began in September 2026; earlier legacy history has no
    # authoritative base-rate conversion under this policy.
    curr=max(first,START_MONTH)
    while curr<withdraw_month:
        if (raw_track(c,rid,curr)=='LINKED_MASTER' and effective_track(c,rid,curr)=='LINKED_MASTER'
                and researcher_is_active(r,curr,c) and not graduation_hold(r,curr)):
            hist=c.execute('SELECT confirmed_base_krw FROM legacy_months WHERE researcher_id=? AND month=?',(rid,curr)).fetchone()
            old_base, rate_policy_id = base_rate_at(c,r['department'],'LINKED_MASTER',curr)
            new_base, _ = base_rate_at(c,r['department'],'MASTER',curr)
            if old_base is None or new_base is None:
                raise HTTPException(409,f'{curr}에 당시 적용한 기본급 규칙이 없습니다. 소급 검토 전에 확인해 주세요.')
            difference=max(0,old_base-new_base)
            months.append({'month':curr,'old_base':old_base,'new_base':new_base,
                           'difference':difference,'rate_policy_id':rate_policy_id,
                           'confirmed_base_krw':hist['confirmed_base_krw'] if hist else None,
                           'paid_verified':False})
        year,mo=map(int,curr.split('-'))
        curr=f'{year+1:04d}-01' if mo==12 else f'{year:04d}-{mo+1:02d}'
    return months


@app.get('/api/researchers/{rid}/withdrawal-preview')
def withdrawal_preview(rid:int,month:str,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    m=month_checked(month)
    with db() as c:
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        breakdown=historical_linked_months(c,rid,m)
        return {'researcher_id':rid,'withdraw_month':m,'months':breakdown,
                'estimated_base_difference':sum(x['difference'] for x in breakdown),
                'warning':'기본급 차이 추산입니다. 실제 지급·반납 여부는 증빙 확인 후 확정해야 합니다.'}


@app.post('/api/track-changes/{tid}/decision')
def decision_track(tid:int,p:dict,u=Depends(current_user)):
    raise HTTPException(410,'교수님 승인 절차가 제거되었습니다. 인건비 담당자가 트랙을 직접 적용합니다.')

@app.post('/api/legacy-months')
def add_legacy_month(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    rid=int(p.get('researcher_id'))
    m=month_checked(p.get('month'),True)
    if m>=START_MONTH:raise HTTPException(422,'과거 트랙 이관은 2026년 8월 이전만 가능합니다.')
    dept=enum(p.get('department'),DEPTS,'소속')
    track=enum(p.get('track'),TRACKS,'트랙')
    base=money(p['confirmed_base_krw']) if p.get('confirmed_base_krw') is not None else None
    note=required_text(p.get('origin_note'),400,'이관 근거')
    with db(write=True) as c:
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        if c.execute('SELECT 1 FROM legacy_months WHERE researcher_id=? AND month=?',(rid,m)).fetchone():
            raise HTTPException(409,'과거 자료가 이미 있습니다. 기존 기록을 임의로 덮어쓰지 않습니다.')
        c.execute('INSERT INTO legacy_months(researcher_id,month,track,department,confirmed_base_krw,origin_note) VALUES(?,?,?,?,?,?)',
                  (rid,m,track,dept,base,note))
        audit(c,u['id'],'legacy.add',rid,{'month':m})
    return {'ok':True}

def direct_relations(c, target_table:str, target_id:int, ignored=()):
    'Find FK references using DB metadata; catches new dependent tables too.'
    found=[]
    tables=[x[0] for x in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        if table in ignored: continue
        quoted='"'+table.replace('"','""')+'"'
        for fk in c.execute('PRAGMA foreign_key_list('+quoted+')').fetchall():
            if fk['table']!=target_table or fk['to'] not in ('id',''):continue
            column='"'+fk['from'].replace('"','""')+'"'
            if c.execute(f'SELECT 1 FROM {quoted} WHERE {column}=? LIMIT 1',(target_id,)).fetchone():
                found.append(table)
                break
    return sorted(set(found))


@app.delete('/api/researchers/{rid}')
def delete_researcher(rid:int,u=Depends(current_user)):
    allowed(u,'ADMIN')
    with db(write=True) as c:
        person=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if person['deleted_at']:
            raise HTTPException(409,'이미 삭제된 연구원입니다.')
        linked=cascade_researcher_soft_delete(c,rid,u['id'])
    return {'ok':True,'mode':'hidden',
            'notice':'연구원을 삭제 목록에 옮겼습니다. 기존 급여 자료는 보존됩니다.'}


@app.post('/api/researchers/{rid}/restore')
def restore_researcher(rid:int,u=Depends(current_user)):
    allowed(u,'ADMIN')
    with db(write=True) as c:
        person=one(c,'SELECT id,deleted_at FROM researchers WHERE id=?',(rid,))
        if not person['deleted_at']:
            raise HTTPException(409,'삭제된 연구원이 아닙니다.')
        c.execute('UPDATE researchers SET deleted_at=NULL WHERE id=?',(rid,))
        audit(c,u['id'],'researcher.restore',rid)
    return {'ok':True,'notice':'연구원을 복구했습니다.'}


def safe_permanent_delete(c,rid):
    """Delete only profiles with no pay, official payroll snapshots or evidence."""
    refs=direct_relations(c,'researchers',rid,ignored=('track_changes','researcher_academic_periods','project_irim_recipients','researcher_base_settings'))
    snapshots=c.execute('SELECT salary_snapshot FROM month_versions WHERE salary_snapshot IS NOT NULL').fetchall()
    for item in snapshots:
        try:
            if any(x.get('researcher_id')==rid for x in json.loads(item['salary_snapshot'])):
                refs.append('month_versions.salary_snapshot')
        except Exception:
            refs.append('unreadable_salary_snapshot')
    if refs:raise HTTPException(409,'급여·환수·참여·증빙 기록이 있어 영구 삭제할 수 없습니다. 백업 후 기록 정리가 필요합니다.')
    c.execute('DELETE FROM project_irim_recipients WHERE researcher_id=?',(rid,))
    c.execute('DELETE FROM researcher_base_settings WHERE researcher_id=?',(rid,))
    c.execute('DELETE FROM researcher_academic_periods WHERE researcher_id=?',(rid,))
    c.execute('DELETE FROM track_changes WHERE researcher_id=?',(rid,))
    c.execute('DELETE FROM researchers WHERE id=?',(rid,))


@app.delete('/api/researchers/{rid}/permanent')
def permanently_delete_researcher(rid:int,u=Depends(current_user)):
    allowed(u,'APPROVER')
    with db(write=True) as c:
        person=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if not person['deleted_at']:raise HTTPException(409,'먼저 삭제 목록으로 이동하세요.')
        safe_permanent_delete(c,rid)
    return {'ok':True,'mode':'permanent'}


@app.get('/api/projects')
def list_projects(include_deleted:bool=False,u=Depends(current_user)):
    with db() as c:
        sql='''SELECT p.*, s.id source_id,
          (SELECT COUNT(*) FROM project_files f WHERE f.project_id=p.id) file_count
          FROM projects p JOIN sources s ON s.project_id=p.id'''
        cond=[];args=[]
        if not include_deleted:
            cond.append('p.deleted_at IS NULL')
        if cond:sql+=' WHERE '+' AND '.join(cond)
        return rows(c,sql+' ORDER BY p.start_date DESC,p.id DESC',tuple(args))


def pooling_flag(kind,value):
    if kind!='NATIONAL':return 0
    if value not in (0,1,'0','1'):raise HTTPException(422,'풀링제 여부를 확인해 주세요.')
    return int(value)


def required_assignment_flag(value):
    if value in (True, 1, '1', 'true', 'True'):
        return 1
    if value in (False, 0, '0', 'false', 'False'):
        return 0
    raise HTTPException(422,'참여인력 배정 여부를 필요 또는 불필요로 선택해 주세요.')


def project_dates(start, end, status):
    if not start and not end and status=='PLANNED':
        return '', ''
    start=date_checked(start)
    end=date_checked(end)
    if end<start:
        raise HTTPException(422,'종료일이 시작일보다 빠릅니다.')
    return start, end


@app.post('/api/projects')
def add_project(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    sponsor=required_text(p.get('sponsor'),160,'수행기관')
    name=required_text(p.get('name'),240,'과제명')
    kind=enum(p.get('kind'),('NATIONAL','COMPANY','OTHER'),'과제 구분')
    status=enum(p.get('status','PLANNED'),('PLANNED','ACTIVE','COMPLETED'),'진행상태')
    start,end=project_dates(p.get('start_date'),p.get('end_date'),status)
    requires_assignment=required_assignment_flag(p.get('requires_assignment',1))
    with db(write=True) as c:
        cur=c.execute('''INSERT INTO projects(sponsor,name,kind,start_date,end_date,status,note,requires_assignment,pooling)
                         VALUES(?,?,?,?,?,?,?,?,?)''',
                      (sponsor,name,kind,start,end,status,str(p.get('note',''))[:2000],requires_assignment,pooling_flag(kind,p.get('pooling',1))))
        rid=cur.lastrowid
        c.execute('INSERT INTO sources(name,kind,project_id) VALUES(?,?,?)',(name,kind,rid))
        audit(c,u['id'],'project.create',rid,{'kind':kind})
    return {'id':rid}


def annotate_intern_assignments(c,assignments):
    """Return role and date intervals, including the transition at admission."""
    for assignment in assignments:
        start,end=assignment['start_month'],assignment['end_month']
        role=assignment['role']
        periods=[{'role':role,'start_month':start,'end_month':end}]
        if role=='INTERN':
            first=c.execute('''SELECT MIN(MAX(ap.start_month,?))
                FROM researcher_academic_periods ap JOIN researchers r ON r.id=ap.researcher_id
                WHERE ap.researcher_id=? AND r.admission_profile_pending=0
                  AND ap.start_month<=? AND (ap.end_month IS NULL OR ap.end_month>=?)''',
                (start,assignment['researcher_id'],end,start)).fetchone()[0]
            assignment['participant_from_month']=first
            if first:
                periods=[{'role':'PARTICIPANT','start_month':first,'end_month':end}]
                if start<first:
                    periods.insert(0,{'role':'INTERN','start_month':start,'end_month':month_before(first)})
        assignment['role_periods']=periods
    return assignments


@app.get('/api/projects/participation-overview')
def project_participation_overview(u=Depends(current_user)):
    """Participation-only view across the projects visible to this account.

    It must never expose the payroll plans of other project teams.
    """
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        projects=rows(c,'''SELECT p.id,p.name,p.sponsor,p.kind,p.status,p.start_date,p.end_date
                         FROM projects p WHERE p.deleted_at IS NULL AND p.requires_assignment=1
                         ORDER BY p.kind,p.sponsor,p.name,p.id''')
        for project in projects:
            project['assignments']=annotate_intern_assignments(c,rows(c,'''SELECT a.researcher_id,r.name researcher_name,a.role,
                                     a.start_month,a.end_month
                                     FROM assignments a
                                     JOIN researchers r ON r.id=a.researcher_id
                                     WHERE a.project_id=?
                                     ORDER BY r.name,a.start_month,a.role''',(project['id'],)))
        return {'projects':projects}


@app.get('/api/projects/{pid}')
def detail_project(pid:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER','PROJECT')
    with db() as c:
        project=one(c,'SELECT * FROM projects WHERE id=?',(pid,))
        project_access(c,u,pid)
        project['assignments']=annotate_intern_assignments(c,rows(c,'''SELECT a.*,r.name researcher_name FROM assignments a
                                JOIN researchers r ON r.id=a.researcher_id WHERE a.project_id=?
                                ORDER BY a.start_month,a.role,r.name''',(pid,)))
        project['assignment_snapshot']=assignment_snapshot(c,pid)
        project['files']=rows(c,'''SELECT f.id,f.original_name,f.file_kind,f.size_bytes,f.uploaded_at,COALESCE(u.display_name,'이전 자료') uploaded_by
                              FROM project_files f LEFT JOIN users u ON u.id=f.uploaded_by
                              WHERE f.project_id=? ORDER BY f.id DESC''',(pid,))
        return project


@app.patch('/api/projects/{pid}')
def change_project(pid:int,p:dict,u=Depends(current_user)):
    'Correct every project master field in place, including name and kind.'
    allowed(u,'ADMIN')
    accepted={'sponsor','name','kind','start_date','end_date','status','note','requires_assignment','pooling'}
    if not p or set(p)-accepted:
        extras=sorted(set(p)-accepted)
        raise HTTPException(422,('지원되지 않는 과제 항목: '+', '.join(extras)) if extras else '수정할 과제 정보를 입력해 주세요.')
    with db(write=True) as c:
        old=one(c,'SELECT * FROM projects WHERE id=?',(pid,))
        if old['deleted_at']:
            raise HTTPException(409,'삭제 목록의 과제를 먼저 복구해 주세요.')
        data={k:old[k] for k in accepted}
        data.update(p)
        data['sponsor']=required_text(data['sponsor'],160,'수행기관')
        data['name']=required_text(data['name'],240,'과제명')
        data['kind']=enum(data['kind'],('NATIONAL','COMPANY','OTHER'),'과제 종류')
        data['status']=enum(data['status'],('PLANNED','ACTIVE','COMPLETED'),'진행상태')
        data['start_date'],data['end_date']=project_dates(
            data['start_date'],data['end_date'],data['status'])
        data['note']=str(data['note'] or '')[:2000]
        data['requires_assignment']=required_assignment_flag(data['requires_assignment'])
        data['pooling']=pooling_flag(data['kind'],p.get('pooling',old['pooling'] if old['kind']=='NATIONAL' else 1))
        c.execute('''UPDATE projects SET sponsor=?,name=?,kind=?,start_date=?,end_date=?,status=?,note=?,requires_assignment=?,pooling=?
                     WHERE id=?''',(data['sponsor'],data['name'],data['kind'],data['start_date'],
                                  data['end_date'],data['status'],data['note'],data['requires_assignment'],data['pooling'],pid))
        c.execute('UPDATE sources SET name=?,kind=? WHERE project_id=?',
                  (data['name'],data['kind'],pid))
        changes={k:{'before':old.get(k),'after':data[k]} for k in accepted if old.get(k)!=data[k]}
        if changes:audit(c,u['id'],'project.update',pid,changes)
        existing_assignment_count=c.execute('SELECT COUNT(*) FROM assignments WHERE project_id=?',(pid,)).fetchone()[0]
        # Do not rewrite periodized salary snapshots or payment/refund evidence.
        outside=c.execute('''SELECT COUNT(*) FROM assignments
                  WHERE project_id=? AND (start_month<? OR end_month>?)''',
                  (pid,data['start_date'][:7],data['end_date'][:7])).fetchone()[0]
        money_linked=bool(direct_relations(c,'sources',one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))['id']))
    return {'ok':True,'warning':('기존 참여기간 중 새 과제기간을 벗어나는 기록이 있습니다. 개별 참여기간을 확인하세요.' if outside else ''),
            'financial_recheck':money_linked and (old['kind']!=data['kind'] or old['start_date']!=data['start_date'] or old['end_date']!=data['end_date']),
            'assignment_notice':('참여인력 배정 불필요로 변경했습니다. 기존 배정·인건비 계산 기록은 삭제하거나 변경하지 않습니다. 과거 배정은 기록으로 보존됩니다.'
                                  if old['requires_assignment'] and not data['requires_assignment'] and existing_assignment_count else '')}


def _project_snapshot_references(c, pid: int, source_id: int) -> bool:
    """Guard approved or draft materialized salary reports, not only SQL FK rows."""
    def points_to_project(obj):
        if isinstance(obj, list):
            return any(points_to_project(x) for x in obj)
        if not isinstance(obj, dict):
            return False
        for k,v in obj.items():
            if k == 'project_id' and str(v) == str(pid):
                return True
            if k == 'source_id' and str(v) == str(source_id):
                return True
            if points_to_project(v):
                return True
        return False
    for snap, in c.execute('SELECT salary_snapshot FROM month_versions WHERE salary_snapshot IS NOT NULL'):
        try:
            if points_to_project(json.loads(snap)):
                return True
        except (ValueError, TypeError):
            # Bad historical data is not a reason to destroy its potential provenance.
            return True
    return False


def project_delete_blockers(c, pid: int) -> list[str]:
    """Do not remove projects tied to official payroll, evidence or decisions."""
    source=c.execute('SELECT id FROM sources WHERE project_id=?',(pid,)).fetchone()
    source_id=source['id'] if source else -1
    direct=direct_relations(c,'projects',pid,
                            ignored=('sources','assignments','irim_preview_tokens','project_irim_recipients'))
    via_source=direct_relations(c,'sources',source_id) if source else []
    if _project_snapshot_references(c,pid,source_id):
        direct.append('month_versions.salary_snapshot')
    return sorted(set(direct+via_source))


def purge_unlinked_project(c, pid: int, actor_id: int) -> dict:
    """Called inside a write transaction after verifying blockers (no partial purge)."""
    blockers=project_delete_blockers(c,pid)
    if blockers:
        raise HTTPException(409, '급여·지급·환수·증빙 또는 행정 기록이 연결되어 영구 삭제할 수 없습니다. '
                                 '보존 대상: '+', '.join(blockers))
    n=c.execute('SELECT COUNT(*) FROM assignments WHERE project_id=?',(pid,)).fetchone()[0]
    c.execute('DELETE FROM irim_preview_tokens WHERE project_id=?',(pid,))
    c.execute('DELETE FROM project_irim_recipients WHERE project_id=?',(pid,))
    c.execute('DELETE FROM assignments WHERE project_id=?',(pid,))
    c.execute('DELETE FROM sources WHERE project_id=?',(pid,))
    c.execute('DELETE FROM projects WHERE id=?',(pid,))
    audit(c,actor_id,'project.delete',pid,{'mode':'permanent','cleared_assignments':n})
    return {'ok':True,'mode':'permanent','removed_assignments':n,
            'notice':'과제 및 관련 참여 배정을 영구 삭제했습니다. 복구할 수 없습니다.'}


def _backup_before_project_reset() -> str:
    """Make an SQLite-consistent local backup before an irreversible bulk reset."""
    directory=DATA_DIR/'project_reset_backups'
    directory.mkdir(parents=True,exist_ok=True)
    filename='before-project-reset-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.sqlite3'
    path=directory/filename
    source=db_connect()
    try:
        destination=sqlite3.connect(str(path))
        try:
            source.backup(destination)
        finally:
            destination.close()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        source.close()
    return filename


@app.post('/api/projects/reset-all')
def reset_all_projects(p: dict, u=Depends(current_user)):
    """Explicitly requested reset; NEVER run as an automatic DB migration."""
    allowed(u,'ADMIN')
    if p.get('confirm_text') != '초기화':
        raise HTTPException(422,'전체 초기화하려면 초기화 확인 문구가 필요합니다.')
    # Check blockers for the entire set first: financial references must survive,
    # and one problematic project must not cause a partially cleared registry.
    with WRITE_LOCK:
      with db() as c:
        existing=rows(c,'SELECT id,name FROM projects ORDER BY id')
        preblocked=[(project,project_delete_blockers(c,project['id'])) for project in existing]
        preblocked=[(project,refs) for project,refs in preblocked if refs]
        if preblocked:
            sample='; '.join(f"{pr['name']}(#{pr['id']}: {', '.join(refs[:3])})"
                             for pr,refs in preblocked[:3])
            raise HTTPException(409,f'재무·증빙 기록이 연결된 과제 {len(preblocked)}개가 있어 전체 초기화를 취소했습니다. '
                                    f'삭제된 과제는 없습니다. {sample}')
      backup_file=_backup_before_project_reset() if existing else None
      with db(write=True) as c:
        projects=rows(c,'SELECT id,name FROM projects ORDER BY id')
        blocked=[(project,project_delete_blockers(c,project['id'])) for project in projects]
        blocked=[(project,refs) for project,refs in blocked if refs]
        if blocked:
            sample='; '.join(f"{p['name']}(#{p['id']}: {', '.join(refs[:3])})"
                             for p,refs in blocked[:3])
            raise HTTPException(409,f'재무·증빙 기록이 연결된 과제 {len(blocked)}개가 있어 전체 초기화를 취소했습니다. '
                                    f'삭제된 과제는 없습니다. {sample}')
        for project in projects:
            purge_unlinked_project(c,project['id'],u['id'])
        audit(c,u['id'],'project.reset_all',0,{'count':len(projects)})
        return {'ok':True,'mode':'permanent','deleted_count':len(projects),'backup_file':backup_file}


@app.delete('/api/projects/{pid}')
def delete_project(pid:int,u=Depends(current_user)):
    allowed(u,'ADMIN')
    with db(write=True) as c:
        one(c,'SELECT * FROM projects WHERE id=?',(pid,))
        return purge_unlinked_project(c,pid,u['id'])


@app.post('/api/projects/{pid}/restore')
def restore_project(pid:int,u=Depends(current_user)):
    allowed(u,'ADMIN')
    with db(write=True) as c:
        p=one(c,'SELECT id,deleted_at FROM projects WHERE id=?',(pid,))
        if not p['deleted_at']:
            raise HTTPException(409,'삭제된 과제가 아닙니다.')
        c.execute('UPDATE projects SET deleted_at=NULL WHERE id=?',(pid,))
        audit(c,u['id'],'project.restore',pid)
    return {'ok':True}


@app.post('/api/projects/{pid}/assignments')
def add_assignment(pid:int,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    rid=int(p.get('researcher_id'))
    role=enum(p.get('role'),ASSIGNMENT_ROLES,'참여역할')
    start=month_checked(p.get('start_month'),allow_historical=True)
    end=month_checked(p.get('end_month'),allow_historical=True)
    if start>end:raise HTTPException(422,'시작월은 종료월 이전이어야 합니다.')
    with db(write=True) as c:
        proj=one(c,'SELECT * FROM projects WHERE id=?',(pid,))
        one(c,'SELECT id FROM researchers WHERE id=? AND deleted_at IS NULL',(rid,))
        if proj['deleted_at']:raise HTTPException(409,'삭제된 과제에 참여인력을 추가할 수 없습니다.')
        if not proj['requires_assignment']:
            raise HTTPException(409,'이 과제는 참여인력 배정 불필요로 설정되어 있습니다.')
        if start<proj['start_date'][:7] or end>proj['end_date'][:7]:
            raise HTTPException(422,'참여기간은 과제 수행기간 안에 있어야 합니다.')
        overlaps=rows(c,'''SELECT * FROM assignments WHERE project_id=? AND start_month<=? AND end_month>=?
                     AND (role='LEAD' OR researcher_id=?)''',(pid,end,start,rid))
        if role!='LEAD':
            if any(x['researcher_id']==rid for x in overlaps):
                raise HTTPException(409,'해당 기간에 이미 동일 연구원이 참여 중입니다.')
        else:
            if any(x['researcher_id']==rid and x['role']!='LEAD' for x in overlaps):
                raise HTTPException(409,'해당 연구원이 다른 역할로 등록되어 있습니다. 중복 역할을 먼저 정리하세요.')
            # Replace existing lead only over requested months, preserve surrounding intervals.
            for a in overlaps:
                if a['role']!='LEAD': continue
                c.execute('DELETE FROM assignments WHERE id=?',(a['id'],))
                if a['start_month']<start:
                    c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                                 VALUES(?,?,?,?,?,?,?)''',
                              (pid,a['researcher_id'],'LEAD',a['start_month'],month_before(start),a['note'],u['id']))
                if a['end_month']>end:
                    c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                                 VALUES(?,?,?,?,?,?,?)''',
                              (pid,a['researcher_id'],'LEAD',month_after(end),a['end_month'],a['note'],u['id']))
        cur=c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                         VALUES(?,?,?,?,?,?,?)''',
                      (pid,rid,role,start,end,str(p.get('note',''))[:300],u['id']))
        audit(c,u['id'],'assignment.set',cur.lastrowid,{'project_id':pid,'role':role,'from':start,'to':end})
    return {'id':cur.lastrowid}


def month_after(m):
    year,mo=map(int,m.split('-'))
    return f'{year+1:04d}-01' if mo==12 else f'{year:04d}-{mo+1:02d}'


def month_before(m):
    year,mo=map(int,m.split('-'))
    return f'{year-1:04d}-12' if mo==1 else f'{year:04d}-{mo-1:02d}'



def assignment_snapshot(c,project_id:int)->str:
    '''Optimistic concurrency token, independent from any payment data.'''
    parts=rows(c,'''SELECT id,researcher_id,role,start_month,end_month,note FROM assignments
                    WHERE project_id=? ORDER BY id''',(project_id,))
    raw=json.dumps(parts,sort_keys=True,ensure_ascii=False,separators=(',',':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _month_segments(months):
    """Coalesce sorted YYYY-MM values, including December-to-January transitions."""
    groups=[]
    for month in months:
        if not groups or month_after(groups[-1][1])!=month:
            groups.append([month,month])
        else:
            groups[-1][1]=month
    return groups


@app.post('/api/projects/{pid}/assignments/months')
def apply_assignment_month_cells(pid:int,p:dict,u=Depends(current_user)):
    """Atomically apply a disjoint multi-year selection from the timeline editor."""
    allowed(u,'ADMIN')
    rid=int(p.get('researcher_id') or 0)
    requested=p.get('months')
    if not isinstance(requested,list) or not requested or len(requested)>600:
        raise HTTPException(422,'참여기간 월 칸을 1~600개 선택해 주세요.')
    if any(not isinstance(m,str) for m in requested) or len(set(requested))!=len(requested):
        raise HTTPException(422,'월 선택값이 중복되거나 올바르지 않습니다.')
    months=sorted(month_checked(m,allow_historical=True) for m in requested)
    action=enum(p.get('action','SET'),('SET','CLEAR'),'참여기간 작업')
    role=enum(p.get('role','PARTICIPANT'),ASSIGNMENT_ROLES,'참여 역할')
    expected=p.get('expected_snapshot')
    if not isinstance(expected,str) or not re.fullmatch(r'[0-9a-f]{64}',expected):
        raise HTTPException(422,'참여인력 최신 버전 정보가 필요합니다. 새로고침 후 다시 시도하세요.')
    segments=_month_segments(months)
    changed=[]
    with db(write=True) as c:
        project=one(c,'SELECT * FROM projects WHERE id=?',(pid,))
        one(c,'SELECT id FROM researchers WHERE id=? AND deleted_at IS NULL',(rid,))
        if project['deleted_at']:
            raise HTTPException(409,'삭제된 과제는 수정할 수 없습니다.')
        if action=='SET' and not project['requires_assignment']:
            raise HTTPException(409,'이 과제는 참여인력 배정 불필요로 설정되어 있습니다.')
        for month in months:
            if month<project['start_date'][:7] or month>project['end_date'][:7]:
                raise HTTPException(422,f'{month}: 과제 수행기간 밖입니다.')
        if assignment_snapshot(c,pid)!=expected:
            raise HTTPException(409,'다른 담당자가 참여인력을 수정했습니다. 새로고침해 주세요.')
        # All selected months are validated before any write. One transaction owns all segments.
        for start,end in segments:
            overlaps=rows(c,'''SELECT * FROM assignments WHERE project_id=?
                               AND start_month<=? AND end_month>=? ORDER BY id''',
                           (pid,end,start))
            for a in overlaps:
                conflict=(a['researcher_id']==rid or
                          (action=='SET' and role=='LEAD' and a['role']=='LEAD'))
                if not conflict:
                    continue
                changed.append(a['id'])
                c.execute('DELETE FROM assignments WHERE id=?',(a['id'],))
                if a['start_month']<start:
                    c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                                  VALUES(?,?,?,?,?,?,?)''',
                              (pid,a['researcher_id'],a['role'],a['start_month'],month_before(start),a['note'],u['id']))
                if a['end_month']>end:
                    c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                                  VALUES(?,?,?,?,?,?,?)''',
                              (pid,a['researcher_id'],a['role'],month_after(end),a['end_month'],a['note'],u['id']))
            if action=='SET':
                c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                             VALUES(?,?,?,?,?,?,?)''',(pid,rid,role,start,end,'',u['id']))
        updated=rows(c,'SELECT researcher_id,role,start_month,end_month FROM assignments WHERE project_id=?',(pid,))
        for month in months:
            active=[a for a in updated if a['start_month']<=month<=a['end_month']]
            if sum(a['role']=='LEAD' for a in active)>1 or len({a['researcher_id'] for a in active})!=len(active):
                raise HTTPException(409,'참여기간 충돌이 있습니다. 저장이 취소되었습니다.')
        audit(c,u['id'],'assignment.timeline.multiyear',pid,{'researcher_id':rid,'role':role,
              'action':action,'months':months,'segments':segments,'replaced':changed})
        next_hash=assignment_snapshot(c,pid)
    return {'ok':True,'assignment_snapshot':next_hash,'updated_months':months,
            'segment_count':len(segments),'action':action,
            'notice':f'{len(months)}개월 참여기간을 반영했습니다. 지급 편성내역은 변경하지 않았습니다.'}


@app.post('/api/projects/{pid}/assignments/range')
def apply_assignment_range(pid:int,p:dict,u=Depends(current_user)):
    '''Draw an inclusive month range on the participation chart; preserves surrounding months.
    This intentionally DOES NOT modify project payouts or iRIMS/payment records.
    '''
    allowed(u,'ADMIN')
    rid=int(p.get('researcher_id') or 0)
    start=month_checked(p.get('start_month'),allow_historical=True)
    end=month_checked(p.get('end_month'),allow_historical=True)
    if start>end:raise HTTPException(422,'시작월은 종료월 이전이어야 합니다.')
    action=enum(p.get('action','SET'),('SET','CLEAR'),'참여기간 작업')
    role=enum(p.get('role','PARTICIPANT'),ASSIGNMENT_ROLES,'참여 역할')
    expected=p.get('expected_snapshot')
    if not isinstance(expected,str) or not re.fullmatch(r'[0-9a-f]{64}',expected):
        raise HTTPException(422,'참여인력 최신 버전 정보가 필요합니다. 새로고침 후 다시 시도하세요.')
    with db(write=True) as c:
        project=one(c,'SELECT * FROM projects WHERE id=?',(pid,))
        one(c,'SELECT id FROM researchers WHERE id=? AND deleted_at IS NULL',(rid,))
        if project['deleted_at']:
            raise HTTPException(409,'삭제된 과제는 수정할 수 없습니다.')
        if action=='SET' and not project['requires_assignment']:
            raise HTTPException(409,'이 과제는 참여인력 배정 불필요로 설정되어 있습니다.')
        if start<project['start_date'][:7] or end>project['end_date'][:7]:
            raise HTTPException(422,'선택한 기간이 과제 수행기간을 벗어납니다.')
        if assignment_snapshot(c,pid)!=expected:
            raise HTTPException(409,'다른 담당자가 참여인력을 수정했습니다. 화면을 새로고침해 주세요.')
        overlaps=rows(c,'''SELECT * FROM assignments WHERE project_id=?
                          AND start_month<=? AND end_month>=? ORDER BY id''',(pid,end,start))
        changed=[]
        for a in overlaps:
            # CLEAR only clears the selected person's role. SET removes conflicts:
            # that person's previous roles, plus any other lead in the selected range.
            conflict=a['researcher_id']==rid or (action=='SET' and role=='LEAD' and a['role']=='LEAD')
            if not conflict:continue
            changed.append(a['id'])
            c.execute('DELETE FROM assignments WHERE id=?',(a['id'],))
            if a['start_month']<start:
                c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                             VALUES(?,?,?,?,?,?,?)''',
                          (pid,a['researcher_id'],a['role'],a['start_month'],month_before(start),a['note'],u['id']))
            if a['end_month']>end:
                c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                             VALUES(?,?,?,?,?,?,?)''',
                          (pid,a['researcher_id'],a['role'],month_after(end),a['end_month'],a['note'],u['id']))
        if action=='SET':
            c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                         VALUES(?,?,?,?,?,?,?)''',(pid,rid,role,start,end,'',u['id']))
        # CHECK that for any month there is no more than one lead, or a person with two roles.
        all_assignments=rows(c,'SELECT * FROM assignments WHERE project_id=?',(pid,))
        cursor=start
        while cursor<=end:
            active=[a for a in all_assignments if a['start_month']<=cursor<=a['end_month']]
            if sum(a['role']=='LEAD' for a in active)>1 or len({a['researcher_id'] for a in active})!=len(active):
                raise HTTPException(409,'참여기간 충돌이 있습니다. 기존 기간을 확인해 주세요.')
            cursor=month_after(cursor)
        audit(c,u['id'],'assignment.timeline',pid,{'researcher_id':rid,'role':role,'action':action,
            'from':start,'to':end,'replaced':changed})
        next_hash=assignment_snapshot(c,pid)
    return {'ok':True,'assignment_snapshot':next_hash,'replaced_count':len(changed),'action':action,
            'notice':'참여기간을 변경했습니다. 인건비 지급계획은 별개로 유지됩니다.'}


def retain_other_assignment_periods(c,assignment,selected):
    if selected is None:
        return assignment
    periods=annotate_intern_assignments(c,[dict(assignment)])[0]['role_periods']
    if not isinstance(selected,dict) or selected.get('researcher_id')!=assignment['researcher_id']:
        raise HTTPException(409,'참여 연구원이나 배정이 바뀌었습니다. 목록을 다시 열어 주세요.')
    selected={key:value for key,value in selected.items() if key!='researcher_id'}
    if selected not in periods:
        raise HTTPException(409,'참여기간이나 역할이 바뀌었습니다. 목록을 다시 열어 주세요.')
    for period in periods:
        if period!=selected:
            # Keep the original assignment rule for the untouched period.
            c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                VALUES(?,?,?,?,?,?,?)''',(assignment['project_id'],assignment['researcher_id'],assignment['role'],
                period['start_month'],period['end_month'],assignment['note'],assignment['created_by']))
    return selected


@app.patch('/api/assignments/{aid}')
def edit_assignment(aid:int,p:dict,u=Depends(current_user)):
    """Edit a saved assignment or one of its displayed role periods."""
    allowed(u,'ADMIN')
    keys={'researcher_id','role','start_month','end_month','note'}
    if not set(p)&keys or set(p)-(keys|{'original_period'}):
        raise HTTPException(422,'참여인력 수정 항목을 확인해 주세요.')
    with db(write=True) as c:
        old=one(c,'SELECT * FROM assignments WHERE id=?',(aid,))
        assignment_project=one(c,'SELECT requires_assignment FROM projects WHERE id=?',(old['project_id'],))
        if not assignment_project['requires_assignment']:
            raise HTTPException(409,'이 과제는 참여인력 배정 불필요로 설정되어 있습니다.')
        project=one(c,'SELECT * FROM projects WHERE id=?',(old['project_id'],))
        if project['deleted_at']:raise HTTPException(409,'삭제 목록에 있는 과제는 먼저 복구해 주세요.')
        rid=int(p.get('researcher_id',old['researcher_id']))
        one(c,'SELECT id FROM researchers WHERE id=? AND deleted_at IS NULL',(rid,))
        selected=retain_other_assignment_periods(c,old,p.get('original_period'))
        role=enum(p.get('role',selected['role']),ASSIGNMENT_ROLES,'참여 역할')
        start=month_checked(p.get('start_month',selected['start_month']),allow_historical=True)
        end=month_checked(p.get('end_month',selected['end_month']),allow_historical=True)
        if start>end:raise HTTPException(422,'참여기간을 확인해 주세요.')
        if start<project['start_date'][:7] or end>project['end_date'][:7]:
            raise HTTPException(422,'참여기간은 과제 수행기간 안에 있어야 합니다.')
        overlaps=rows(c,'''SELECT * FROM assignments WHERE project_id=? AND id<>?
                          AND start_month<=? AND end_month>=? AND
                          (role='LEAD' OR researcher_id=?)''',
                      (old['project_id'],aid,end,start,rid))
        if any(x['researcher_id']==rid for x in overlaps):
            raise HTTPException(409,'해당 기간에 동일 연구원이 이미 다른 역할로 등록되어 있습니다.')
        if role=='LEAD':
            # Maintain precisely one lead for each month; split surrounding intervals.
            for a in overlaps:
                if a['role']!='LEAD':continue
                c.execute('DELETE FROM assignments WHERE id=?',(a['id'],))
                if a['start_month']<start:
                    c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                       VALUES(?,?,?,?,?,?,?)''',(old['project_id'],a['researcher_id'],'LEAD',a['start_month'],month_before(start),a['note'],u['id']))
                if a['end_month']>end:
                    c.execute('''INSERT INTO assignments(project_id,researcher_id,role,start_month,end_month,note,created_by)
                       VALUES(?,?,?,?,?,?,?)''',(old['project_id'],a['researcher_id'],'LEAD',month_after(end),a['end_month'],a['note'],u['id']))
        c.execute('''UPDATE assignments SET researcher_id=?,role=?,start_month=?,end_month=?,note=? WHERE id=?''',
                  (rid,role,start,end,str(p.get('note',old['note']) or '')[:300],aid))
        audit(c,u['id'],'assignment.update',aid,{'project_id':old['project_id'],'researcher_id':rid,
            'role':role,'start_month':start,'end_month':end,
            'original_period':{k:selected[k] for k in ('role','start_month','end_month')}})
    return {'ok':True}


@app.delete('/api/assignments/{aid}')
def delete_assignment(aid:int,p:dict|None=None,u=Depends(current_user)):
    allowed(u,'ADMIN')
    if p is not None and (set(p)!={'original_period'} or p['original_period'] is None):
        raise HTTPException(422,'삭제할 참여기간을 확인해 주세요.')
    with db(write=True) as c:
        a=one(c,'SELECT * FROM assignments WHERE id=?',(aid,))
        removed=retain_other_assignment_periods(c,a,p['original_period'] if p else None)
        c.execute('DELETE FROM assignments WHERE id=?',(aid,))
        audit(c,u['id'],'assignment.delete',aid,{**a,**removed})
    return {'ok':True}


@app.get('/api/sources')
def list_sources(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        return rows(c,'''SELECT s.*,p.sponsor,p.start_date,p.end_date,p.status FROM sources s LEFT JOIN projects p ON p.id=s.project_id
                         WHERE s.project_id IS NULL OR p.deleted_at IS NULL ORDER BY s.kind,s.name''')


@app.post('/api/projects/{pid}/files')
async def upload_project_file(pid:int,request:Request,file:UploadFile=File(...),file_kind:str=Form('OTHER'),u=Depends(current_user)):
    with db() as c:
        project_access(c,u,pid)
        one(c,'SELECT id FROM projects WHERE id=?',(pid,))
    file_kind=enum(file_kind,('OTHER','PROJECT_INFO','REGISTRATION','PAYMENT_PROOF'),'자료 종류')
    filename=Path(file.filename or '').name
    suffix=Path(filename).suffix.lower()
    types={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.pdf':'application/pdf',
           '.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
    if suffix not in types:raise HTTPException(422,'PNG/JPG/PDF/XLSX 파일만 업로드할 수 있습니다.')
    content=await file.read(MAX_UPLOAD+1)
    if len(content)>MAX_UPLOAD:raise HTTPException(413,'파일은 12MB 이하만 허용합니다.')
    if not content:raise HTTPException(422,'빈 파일입니다.')
    if suffix=='.pdf' and not content.startswith(b'%PDF-'):raise HTTPException(422,'PDF 파일 형식이 올바르지 않습니다.')
    if suffix in ('.png',) and not content.startswith(b'\x89PNG\r\n\x1a\n'):raise HTTPException(422,'PNG 파일 형식이 올바르지 않습니다.')
    if suffix in ('.jpg','.jpeg') and not content.startswith(b'\xff\xd8'):raise HTTPException(422,'JPG 파일 형식이 올바르지 않습니다.')
    if suffix=='.xlsx' and not content.startswith(b'PK\x03\x04'):raise HTTPException(422,'XLSX 파일 형식이 올바르지 않습니다.')
    stored=secrets.token_hex(18)+suffix
    (UPLOAD_DIR/stored).write_bytes(content)
    with db(write=True) as c:
        cur=c.execute('''INSERT INTO project_files(project_id,original_name,storage_name,mime,size_bytes,sha256,uploaded_by,file_kind)
                         VALUES(?,?,?,?,?,?,?,?)''',
                      (pid,filename[:240],stored,types[suffix],len(content),hashlib.sha256(content).hexdigest(),u['id'],file_kind))
        audit(c,u['id'],'file.upload',cur.lastrowid,{'project_id':pid,'size':len(content)})
    return {'id':cur.lastrowid,'name':filename}


@app.get('/api/project-files/{fid}')
def get_file(fid:int,u=Depends(current_user)):
    with db() as c:
        f=one(c,'SELECT * FROM project_files WHERE id=?',(fid,))
        project_access(c,u,f['project_id'])
        if u['role']=='PROJECT' and not c.execute(
            'SELECT 1 FROM irim_import_batches WHERE file_id=? AND project_id=?',
            (fid,f['project_id'])).fetchone():
            raise HTTPException(403,'iRIMS 원본 이외의 과제 증빙은 다운로드할 수 없습니다.')
    fp=UPLOAD_DIR/f['storage_name']
    if not fp.exists():raise HTTPException(404,'파일을 찾을 수 없습니다.')
    return FileResponse(fp,media_type='application/octet-stream',filename=f['original_name'],
                        headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


def source_access(c,u,source_id,write=False):
    source=one(c,'SELECT * FROM sources WHERE id=?',(source_id,))
    if u['role']=='PROJECT':
        if not source['project_id']:
            raise HTTPException(403,'기관계정/BK는 인건비 담당자만 관리할 수 있습니다.')
        project_access(c,u,source['project_id'])
    elif write and u['role'] not in ('ADMIN','APPROVER'):
        raise HTTPException(403,'인건비 배분 편집은 담당자만 가능합니다.')
    return source


# A source iRIMS export may contain 15+ columns, but the user only needs five.
# Keep the original XLSX as immutable evidence; import only these five values.
# payment_status remains an INTERNAL, DERIVED column for legacy DB compatibility.
# It is NOT confirmation of an actual bank transfer or a required export field.
IRIM_REQUIRED_COLUMNS = (
    '참여년월', '인건비지급금액', '인건비예정금액', '참여제외여부', '환수대상여부',
)
IRIM_COLUMNS = IRIM_REQUIRED_COLUMNS


def irim_yes(value):
    return str(value or '').strip().upper() in ('Y','YES','TRUE','1','예','네','대상','해당')


def irim_no(value):
    return str(value or '').strip().upper() in ('N','NO','FALSE','0','아니오','아니요','비대상','미해당')


def irim_int(value, rownum, title):
    """Keep Excel blank distinct from zero; never round fractions of a won."""
    if value is None or (isinstance(value,str) and not value.strip()):
        return None
    if isinstance(value,bool):
        raise HTTPException(422,f'{rownum}행 {title}: 정수 금액이어야 합니다.')
    if isinstance(value,str):
        numeric=value.strip().replace(',','')
        if not re.fullmatch(r'\d+',numeric):
            raise HTTPException(422,f'{rownum}행 {title}: 정수 금액이어야 합니다.')
        value=int(numeric)
    if isinstance(value,(int,float)) and float(value).is_integer() and 0 <= value <= 10**11:
        return int(value)
    raise HTTPException(422,f'{rownum}행 {title}: 0 이상의 원 단위 정수만 허용합니다.')


def irim_text(value, rownum, title):
    if value is None:return None
    value=str(value).strip()
    if len(value)>250:
        raise HTTPException(422,f'{rownum}행 {title}: 너무 긴 문자열입니다.')
    return value or None


def parse_irim_export(content:bytes):
    if not content.startswith(b'PK\x03\x04') or len(content)>MAX_UPLOAD:
        raise HTTPException(422,'iRIMS에서 다운로드한 XLSX 파일만 업로드할 수 있습니다.')
    try:
        wb=load_workbook(io.BytesIO(content),read_only=True,data_only=True,keep_links=False)
        if len(wb.sheetnames)!=1:
            raise HTTPException(422,'iRIMS 월별 참여내역 단일 시트 파일만 허용합니다.')
        sheet=wb.active
        # Actual iRIMS XLSX declares dimension A1:A1 even when A:O and 26 rows
        # exist. Reset the untrustworthy dimension before iterating the sheet.
        if hasattr(sheet,'reset_dimensions'):
            sheet.reset_dimensions()
        head=next(sheet.iter_rows(max_row=1,values_only=True),None)
        if head is None:raise HTTPException(422,'첫 번째 행에서 항목명을 찾지 못했습니다.')
        headers=[str(v).strip() if v is not None else '' for v in head]
        missing=[k for k in IRIM_REQUIRED_COLUMNS if headers.count(k)!=1]
        if missing:
            raise HTTPException(422,'iRIMS 필수 열이 없거나 중복되었습니다: '+', '.join(missing))
        # Other columns may be duplicated or absent. Only the five requested
        # headers must be present and unique, regardless of their positions.
        index={name:headers.index(name) for name in IRIM_REQUIRED_COLUMNS}
        parsed=[];seen=set();warnings=[]
        for rownum, values in enumerate(sheet.iter_rows(min_row=2,values_only=True),2):
            if rownum>502:raise HTTPException(422,'월별 데이터는 최대 500행까지 업로드할 수 있습니다.')
            if not any(v is not None for v in values):continue
            get=lambda name: values[index[name]] if name in index and index[name]<len(values) else None
            month_value=get('참여년월')
            if month_value is None and any(str(v or '').strip().replace(' ','') in ('합계','총계') for v in values[:2]):
                continue
            if isinstance(month_value,(datetime,date)):
                month_value=month_value.strftime('%Y-%m')
            if not isinstance(month_value,str):
                raise HTTPException(422,f'{rownum}행: 참여년월은 YYYY-MM 형식이어야 합니다.')
            try:month=month_checked(month_value.strip(),allow_historical=True)
            except HTTPException:raise HTTPException(422,f'{rownum}행: 참여년월이 잘못되었습니다.')
            if month in seen:raise HTTPException(422,f'{rownum}행: 참여년월 {month} 중복입니다.')
            seen.add(month)
            paid=irim_int(get('인건비지급금액'),rownum,'인건비지급금액')
            scheduled=irim_int(get('인건비예정금액'),rownum,'인건비예정금액')
            excluded=irim_text(get('참여제외여부'),rownum,'참여제외여부')
            refund=irim_text(get('환수대상여부'),rownum,'환수대상여부')
            # Only a positive recorded paid amount triggers paid-history protection.
            # This status is derived, never read from an unrequested Excel column.
            item={'month':month,'paid_krw':paid,'scheduled_krw':scheduled,
                  'excluded':excluded,'refund_target':refund,
                  'payment_status':'지급' if (paid or 0)>0 else '신청',
                  'source_row':rownum}
            if scheduled==0:
                item['zero_application']=True
            if irim_yes(excluded):
                warnings.append(f'{month}: 참여제외여부가 대상입니다. 참여·계획금액을 검토하세요. 금액은 자동 삭제하지 않습니다.')
            elif excluded is not None and not irim_no(excluded):
                warnings.append(f'{month}: 참여제외여부 값 {excluded!r}을(를) 확인하세요.')
            if irim_yes(refund):
                warnings.append(f'{month}: 환수대상여부가 대상입니다. 실제 환수액은 별도 확인이 필요합니다.')
            elif refund is not None and not irim_no(refund):
                warnings.append(f'{month}: 환수대상여부 값 {refund!r}을(를) 확인하세요.')
            parsed.append(item)
        if not parsed:raise HTTPException(422,'참여 월별 내역을 찾지 못했습니다.')
        return sorted(parsed,key=lambda r:r['month']),warnings
    except HTTPException:raise
    except Exception:
        raise HTTPException(422,'iRIMS 엑셀을 읽을 수 없습니다. 월별참여내역목록 XLSX인지 확인해 주세요.')
    finally:
        if 'wb' in locals():wb.close()


def irim_subject(c,u,pid,rid):
    """Project clerks may upload only for explicitly selected iRIMS recipients.

    The selection grants project-scoped iRIMS visibility, not general payroll
    or other projects' financial data.
    """
    one(c,'SELECT id FROM projects WHERE id=?',(pid,))
    project_access(c,u,pid)
    one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
    if u['role']=='PROJECT':
        selected=c.execute('SELECT 1 FROM project_irim_recipients WHERE project_id=? AND researcher_id=?',(pid,rid)).fetchone()
        if not selected:
            raise HTTPException(409,'먼저 이 과제의 인건비 대상자로 선택하고 저장해 주세요.')


def irim_current_batch(c,pid,rid):
    return c.execute('SELECT * FROM irim_import_batches WHERE project_id=? AND researcher_id=? ORDER BY id DESC LIMIT 1',(pid,rid)).fetchone()


def irim_latest_row(c,pid,rid,month):
    return c.execute('SELECT * FROM irim_current_monthly WHERE project_id=? AND researcher_id=? AND month=?',(pid,rid,month)).fetchone()


def irim_compare(c,u,pid,rid,parsed,warnings):
    prev=irim_current_batch(c,pid,rid)
    olds={}
    if prev:
        olds={r['month']:dict(r) for r in c.execute('SELECT * FROM irim_monthly_rows WHERE batch_id=?',(prev['id'],))}
    source=one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))
    output=[];critical=[]
    for item in parsed:
        m=item['month'];old=olds.get(m)
        after=(item['paid_krw'],item['scheduled_krw'],item['excluded'],item['refund_target'])
        before=(old['paid_krw'],old['scheduled_krw'],old['excluded'],old['refund_target']) if old else None
        if not old:flag='NEW'
        elif after!=before:flag='CHANGED'
        else:flag='SAME'
        if old and (old['paid_krw'] or 0)>0 and old['paid_krw']!=item['paid_krw']:
            critical.append(f'{m}: 기존 지급기록 금액이 달라졌습니다.')
        if m>=START_MONTH:
            v=best_version(c,m)
            v_id=v['id'] if v else -1
            plan=c.execute('SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',(v_id,rid,source['id'])).fetchone()
            plan_val=plan['amount_krw'] if plan else None
        else:plan_val=None
        item_out={**item,'previous_status':old['payment_status'] if old else None,
             'previous_paid_krw':old['paid_krw'] if old else None,
             'previous_scheduled_krw':old['scheduled_krw'] if old else None,
             'change_type':flag,'program_plan_krw':plan_val,
             'plan_difference_krw':plan_val-item['scheduled_krw'] if plan_val is not None and item['scheduled_krw'] is not None else None,
             'locked_paid':(item['paid_krw'] or 0)>0}
        output.append(item_out)
    removed=sorted(set(olds)-{i['month'] for i in parsed})
    if removed:
        critical.append('이전 업로드에 있던 월이 신규 엑셀에서 누락되었습니다: '+', '.join(removed[:12]))
    if critical:
        warnings.extend(critical)
    return {'rows':output,'warnings':warnings,'critical_warnings':critical,
      'previous_batch_id':prev['id'] if prev else None,'removed_months':removed,
      'counts':{'rows':len(output),'paid':sum((x['paid_krw'] or 0)>0 for x in output),
                'requested':sum((x['paid_krw'] or 0)==0 and x['scheduled_krw'] is not None for x in output),
                'different_from_program':sum(x['plan_difference_krw'] not in (None,0) for x in output),
                'changed_from_previous':sum(x['change_type']!='SAME' for x in output)}}


async def irim_read_file(file):
    if not (file.filename or '').lower().endswith('.xlsx'):
        raise HTTPException(422,'iRIMS XLSX 원본을 선택하세요.')
    content=await file.read(MAX_UPLOAD+1)
    if len(content)>MAX_UPLOAD:raise HTTPException(413,'파일은 12MB 이하여야 합니다.')
    return content


@app.get('/api/projects/{pid}/participants')
def irim_participants(pid:int,u=Depends(current_user)):
    # Only researcher IDs and names are exposed; never salary, refunds, or plans.
    with db() as c:
        project_access(c,u,pid)
        return ordered_people(c,rows(c,'SELECT id,name FROM researchers WHERE deleted_at IS NULL ORDER BY name'))



@app.get('/api/projects/{pid}/irim-workspace')
def project_irim_workspace(pid:int,u=Depends(current_user)):
    # Current original iRIMS records scoped to the delegated project.
    allowed(u,'ADMIN','PROJECT')
    with db() as c:
        project_access(c,u,pid)
        p=one(c,'SELECT id,name,sponsor,start_date,end_date,status,deleted_at FROM projects WHERE id=?',(pid,))
        if p['deleted_at']:raise HTTPException(404,'삭제된 과제입니다.')
        enrolled={row['researcher_id'] for row in c.execute(
            'SELECT researcher_id FROM project_irim_recipients WHERE project_id=?',(pid,))}
        batches=rows(c,'''SELECT b.researcher_id,b.file_id,b.month_from,b.month_to,b.imported_at,b.row_count,
            r.name FROM irim_import_batches b JOIN researchers r ON r.id=b.researcher_id
            WHERE b.project_id=? AND b.id=(SELECT MAX(x.id) FROM irim_import_batches x
            WHERE x.project_id=b.project_id AND x.researcher_id=b.researcher_id)''',(pid,))
        last={x['researcher_id']:x for x in batches}
        details=rows(c,'''SELECT i.researcher_id,r.name,i.month,i.paid_krw,i.scheduled_krw,
            i.excluded,i.refund_target,i.file_id,i.imported_at
            FROM irim_current_monthly i JOIN researchers r ON r.id=i.researcher_id
            WHERE i.project_id=? AND i.month>=? AND i.month<=?
            ORDER BY i.researcher_id,i.month''',
            (pid,p['start_date'][:7],p['end_date'][:7]))
        by_person={}
        for row in details:by_person.setdefault(row['researcher_id'],[]).append(row)
        ids=set(enrolled)|set(last)
        people=[]
        for person in ordered_people(c,rows(c,'SELECT id,name FROM researchers WHERE deleted_at IS NULL ORDER BY id')):
            rid=person['id']
            if rid not in ids:continue
            months=by_person.get(rid,[])
            paid=[x['paid_krw'] for x in months if x['paid_krw'] is not None]
            scheduled=[x['scheduled_krw'] for x in months if x['scheduled_krw'] is not None]
            people.append({'researcher_id':rid,'name':person['name'],
               'selected':rid in enrolled,'months':months,
               'paid_total_krw':sum(paid) if paid else None,
               'scheduled_total_krw':sum(scheduled) if scheduled else None,
               'latest':last.get(rid)})
        p_paid=[x['paid_krw'] for x in details if x['paid_krw'] is not None]
        p_scheduled=[x['scheduled_krw'] for x in details if x['scheduled_krw'] is not None]
        editable=u['role']=='APPROVER' or (u['role']=='PROJECT' and bool(u.get('project_admin')))
        candidates=ordered_people(c,rows(c,'SELECT id,name FROM researchers WHERE deleted_at IS NULL ORDER BY id')) if editable else []
        return {'project':dict(p),'can_manage':editable,'people':people,'candidates':candidates,
            'selected_ids':sorted(enrolled),'paid_total_krw':sum(p_paid) if p_paid else None,
            'scheduled_total_krw':sum(p_scheduled) if p_scheduled else None,
            'month_count':len(details)}


@app.post('/api/projects/{pid}/irim-recipients')
def save_project_irim_recipients(pid:int,p:dict,u=Depends(current_user)):
    # Roster selection cannot mutate any wage or pay plan.
    if not (u['role']=='APPROVER' or (u['role']=='PROJECT' and u.get('project_admin'))):
        raise HTTPException(403,'과제 담당자 또는 교수님만 iRIMS 대상자를 선택할 수 있습니다.')
    ids=p.get('researcher_ids')
    if not isinstance(ids,list) or len(ids)>2000 or any(type(x) is not int or x<1 for x in ids) or len(set(ids))!=len(ids):
        raise HTTPException(422,'연구원 ID를 중복 없이 목록으로 선택해 주세요.')
    with db(write=True) as c:
        project_access(c,u,pid)
        target=one(c,'SELECT id,deleted_at FROM projects WHERE id=?',(pid,))
        if target['deleted_at']:raise HTTPException(409,'삭제된 과제의 대상자는 변경할 수 없습니다.')
        if ids:
            found={x['id'] for x in c.execute('SELECT id FROM researchers WHERE deleted_at IS NULL AND id IN ('+','.join('?'*len(ids))+')',ids)}
            if found!=set(ids):raise HTTPException(422,'등록되지 않았거나 삭제된 연구원이 포함되어 있습니다.')
        previous={x['researcher_id'] for x in c.execute('SELECT researcher_id FROM project_irim_recipients WHERE project_id=?',(pid,))}
        for rid in previous-set(ids):c.execute('DELETE FROM project_irim_recipients WHERE project_id=? AND researcher_id=?',(pid,rid))
        for rid in set(ids)-previous:c.execute('INSERT INTO project_irim_recipients(project_id,researcher_id,selected_by) VALUES(?,?,?)',(pid,rid,u['id']))
        if previous!=set(ids):audit(c,u['id'],'irim.recipients',pid,{'added':sorted(set(ids)-previous),'removed':sorted(previous-set(ids))})
    return {'ok':True,'count':len(ids)}


@app.post('/api/projects/{pid}/irim-preview')
async def irim_preview(pid:int,file:UploadFile=File(...),researcher_id:int=Form(...),u=Depends(current_user)):
    allowed(u,'PROJECT')
    content=await irim_read_file(file)
    parsed,warnings=parse_irim_export(content)
    with db() as c:
        irim_subject(c,u,pid,researcher_id)
        comparison=irim_compare(c,u,pid,researcher_id,parsed,warnings)
        same_in_other=c.execute('SELECT 1 FROM irim_import_batches WHERE file_sha256=? AND (project_id<>? OR researcher_id<>?) LIMIT 1',
           (hashlib.sha256(content).hexdigest(),pid,researcher_id)).fetchone()
        if same_in_other:
            msg='동일한 XLSX 파일이 다른 과제·연구원에 이미 등록되어 있습니다. 원본에 대상자 식별정보가 없으므로 선택한 과제·연구원을 다시 확인하세요.'
            comparison['warnings'].append(msg)
            comparison['critical_warnings'].append(msg)
    token=secrets.token_urlsafe(32)
    digest=hashlib.sha256(content).hexdigest()
    expires=(datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat(timespec='seconds')
    with db(write=True) as c:
        irim_subject(c,u,pid,researcher_id)
        prev=irim_current_batch(c,pid,researcher_id)
        c.execute('INSERT INTO irim_preview_tokens(token_hash,user_id,project_id,researcher_id,file_sha256,prior_batch_id,expires_at) VALUES(?,?,?,?,?,?,?)',
           (hashlib.sha256(token.encode()).hexdigest(),u['id'],pid,researcher_id,digest,prev['id'] if prev else 0,expires))
    comparison.update({'project_id':pid,'researcher_id':researcher_id,
        'sha256':digest,'preview_token':token,
        'note':'미리보기 토큰은 20분간 유효합니다. iRIMS 원본 반영은 인건비 계획·별도 지급확인 원장을 자동 수정하지 않습니다.'})
    if u['role']=='PROJECT':
        # Only validate the uploaded file; never return another person's prior
        # monthly pay, original iRIMS record or internal payroll allocation.
        return {'project_id':pid,'researcher_id':researcher_id,'preview_token':token,
                'sha256':digest,'counts':{'rows':len(parsed)},
                'rows':[{'month':line['month'],'paid_krw':line['paid_krw'],
                    'scheduled_krw':line['scheduled_krw'],'excluded':line['excluded'],
                    'refund_target':line['refund_target']} for line in parsed],
                'warnings':warnings[:20],
                'month_from':parsed[0]['month'],'month_to':parsed[-1]['month'],
                'requires_acknowledgement':bool(comparison['critical_warnings']),
                'note':'업로드 예정인 XLSX의 월별 금액만 보여줍니다. 다른 연구원이나 내부 급여 편성액은 제공하지 않습니다.'}
    return comparison


@app.post('/api/projects/{pid}/irim-import')
async def irim_import(pid:int,file:UploadFile=File(...),researcher_id:int=Form(...),
            confirmed:str=Form('false'),acknowledge_paid_changes:str=Form('false'),
            memo:str=Form(''),preview_token:str=Form(''),u=Depends(current_user)):
    allowed(u,'PROJECT')
    if confirmed.lower()!='true':
        raise HTTPException(422,'미리보기 확인 후 반영을 명시적으로 승인해 주세요.')
    content=await irim_read_file(file)
    parsed,warnings=parse_irim_export(content)
    digest=hashlib.sha256(content).hexdigest()
    name=Path(file.filename or 'irim.xlsx').name[:240]
    if len(memo)>600:raise HTTPException(422,'메모는 600자 이하여야 합니다.')
    with db(write=True) as c:
        irim_subject(c,u,pid,researcher_id)
        token_hash=hashlib.sha256(preview_token.encode()).hexdigest()
        preview=c.execute('SELECT * FROM irim_preview_tokens WHERE token_hash=?',(token_hash,)).fetchone()
        if not preview or preview['user_id']!=u['id'] or preview['project_id']!=pid or preview['researcher_id']!=researcher_id or preview['file_sha256']!=digest or preview['expires_at']<now():
            raise HTTPException(409,'미리보기 이후 파일·대상·사용자가 달라졌거나 유효기간이 지났습니다. 다시 미리보기를 실행하세요.')
        previous=irim_current_batch(c,pid,researcher_id)
        if preview['prior_batch_id']!=(previous['id'] if previous else 0):
            raise HTTPException(409,'다른 담당자가 iRIMS 자료를 새로 등록했습니다. 최신 기록으로 다시 미리보기를 실행하세요.')
        duplicate=c.execute('SELECT id,project_id,researcher_id FROM irim_import_batches WHERE file_sha256=?',(digest,)).fetchone()
        if duplicate:
            if duplicate['project_id']==pid and duplicate['researcher_id']==researcher_id:
                c.execute('DELETE FROM irim_preview_tokens WHERE token_hash=?',(token_hash,))
                return {'batch_id':duplicate['id'],'already_imported':True,'count':len(parsed)}
            if acknowledge_paid_changes.lower()!='true':
                raise HTTPException(409,'동일 원본이 다른 과제·연구원에도 연결되어 있습니다. 자료 소유자를 확인하고 주의사항에 동의해 주세요.')
        comparison=irim_compare(c,u,pid,researcher_id,parsed,warnings)
        if comparison['critical_warnings'] and acknowledge_paid_changes.lower()!='true':
            raise HTTPException(409,'지급액 변경 또는 기존 월 누락이 확인되었습니다. 미리보기를 확인하고 주의사항 동의를 선택해 주세요.')
        stored=secrets.token_hex(20)+'.xlsx'
        storage=UPLOAD_DIR/stored
        storage.write_bytes(content)
        try:
            fileid=c.execute("INSERT INTO project_files(project_id,original_name,storage_name,mime,size_bytes,sha256,uploaded_by,file_kind) VALUES(?,?,?,?,?,?,?,?)",(pid,name,stored,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',len(content),digest,u['id'],'REGISTRATION')).lastrowid
            batchid=c.execute("INSERT INTO irim_import_batches(project_id,researcher_id,file_id,file_sha256,month_from,month_to,row_count,imported_by,memo) VALUES(?,?,?,?,?,?,?,?,?)",(pid,researcher_id,fileid,digest,parsed[0]['month'],parsed[-1]['month'],len(parsed),u['id'],memo.strip())).lastrowid
            fields=['month','payment_status','income_type','participation_rate','paid_krw','scheduled_krw',
              'retirement_scheduled_krw','retirement_paid_krw','retirement_status','excluded','refund_target',
              'payroll_item','retirement_item','legal_contribution_item','source_row']
            sql='INSERT INTO irim_monthly_rows(batch_id,'+','.join(fields)+') VALUES('+','.join('?' for _ in range(len(fields)+1))+')'
            c.executemany(sql,[(batchid,)+tuple(line.get(f) for f in fields) for line in parsed])
            c.execute('DELETE FROM irim_preview_tokens WHERE token_hash=?',(token_hash,))
            audit(c,u['id'],'irim.import',batchid,{'project_id':pid,'researcher_id':researcher_id,'months':len(parsed),'checksum':digest,'warning_count':len(comparison['warnings'])})
        except Exception:
            storage.unlink(missing_ok=True)
            raise
    return {'batch_id':batchid,'file_id':fileid,'count':len(parsed),'already_imported':False,
       'warnings':comparison['warnings'] if u['role']!='PROJECT' else [],
       'note':'iRIMS 원본만 업데이트했습니다. 인건비 계획·기존 지급확인·환수 기록은 변경되지 않았습니다.'}


@app.get('/api/projects/{pid}/irim-ledger')
def irim_ledger(pid:int,researcher_id:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        irim_subject(c,u,pid,researcher_id)
        batch=irim_current_batch(c,pid,researcher_id)
        if not batch:return {'batch':None,'rows':[],'history':[]}
        data=rows(c,'SELECT * FROM irim_current_monthly WHERE project_id=? AND researcher_id=? ORDER BY month',(pid,researcher_id))
        review=irim_compare(c,u,pid,researcher_id,data,[])
        history=rows(c,'SELECT id,file_id,month_from,month_to,row_count,imported_at,memo FROM irim_import_batches WHERE project_id=? AND researcher_id=? ORDER BY id DESC',(pid,researcher_id))
        return {'batch':dict(batch),'rows':review['rows'],'history':history,'counts':review['counts']}


@app.get('/api/projects/{pid}/irim-summary')
def irim_project_summary(pid:int,year:int=2026,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    if year<2000 or year>2100:raise HTTPException(422,'조회 연도는 2000~2100년 사이여야 합니다.')
    with db() as c:
        project_access(c,u,pid)
        source=one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))
        irim=rows(c,"""SELECT month,COUNT(*) researcher_count,
             SUM(CASE WHEN paid_krw>0 THEN 1 ELSE 0 END) paid_count,
             SUM(CASE WHEN COALESCE(paid_krw,0)=0 AND scheduled_krw IS NOT NULL THEN 1 ELSE 0 END) application_count,
             SUM(paid_krw) paid_total_krw,SUM(scheduled_krw) scheduled_total_krw,
             SUM(CASE WHEN UPPER(TRIM(refund_target)) IN ('Y','YES','TRUE','1','예','네','대상','해당') THEN 1 ELSE 0 END) refund_flags,
             SUM(CASE WHEN UPPER(TRIM(excluded)) IN ('Y','YES','TRUE','1','예','네','대상','해당') THEN 1 ELSE 0 END) excluded_flags
             FROM irim_current_monthly WHERE project_id=? AND substr(month,1,4)=? GROUP BY month""",
             (pid,str(year)))
        totals={x['month']:x for x in irim}
        out=[]
        for m in [f'{year:04d}-{i:02d}' for i in range(1,13)]:
            r=totals.get(m)
            active={row['researcher_id'] for row in c.execute('SELECT DISTINCT researcher_id FROM assignments WHERE project_id=? AND start_month<=? AND end_month>=?',(pid,m,m))}
            uploaded={row['researcher_id'] for row in c.execute('SELECT researcher_id FROM irim_current_monthly WHERE project_id=? AND month=?',(pid,m))}
            missing_count=len(active-uploaded)
            v=best_version(c,m) if m>=START_MONTH else None
            plan=c.execute('SELECT SUM(amount_krw) total,COUNT(*) ct FROM plans WHERE version_id=? AND source_id=?',
                           (v['id'] if v else -1,source['id'])).fetchone()
            planned=plan['total'] if plan['ct'] else None
            scheduled=r['scheduled_total_krw'] if r else None
            out.append({'month':m,'researcher_count':r['researcher_count'] if r else 0,
                'assigned_researcher_count':len(active),'missing_export_count':missing_count,
                'paid_count':r['paid_count'] if r else 0,'application_count':r['application_count'] if r else 0,
                'irim_paid_total_krw':r['paid_total_krw'] if r else None,
                'irim_scheduled_total_krw':scheduled,
                'program_plan_total_krw':planned,
                'difference_krw':planned-scheduled if planned is not None and scheduled is not None else None,
                'refund_flags':r['refund_flags'] if r else 0,
                'excluded_flags':r['excluded_flags'] if r else 0})
        return {'year':year,'project_id':pid,'months':out,
                'note':'연구원별 최신 iRIMS 업로드에서 합산합니다. 업로드하지 않은 연구원이 있다면 과제 전체 확정 금액이 아닙니다.'}


@app.get('/api/registration-template/{pid}')
def registration_template(pid:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        project_access(c,u,pid)
        one(c,'SELECT id FROM projects WHERE id=?',(pid,))
    w=Workbook()
    s=w.active;s.title='행정등록현황'
    s.append(['연구원ID','월','금액(원)'])
    s.append([None,'2026-09',None])
    s['A1'].font=s['B1'].font=s['C1'].font=Font(bold=True,color='FFFFFF')
    for cell in s[1]:cell.fill=PatternFill('solid',fgColor='234B75')
    s.column_dimensions['A'].width=18;s.column_dimensions['B'].width=20;s.column_dimensions['C'].width=24
    out=io.BytesIO();w.save(out);out.seek(0)
    return StreamingResponse(out,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
           headers={'Content-Disposition':"attachment; filename=registration_template.xlsx"})


def parse_registration_xlsx(content,c,pid):
    try:
        wb=load_workbook(io.BytesIO(content),read_only=True,data_only=True)
        sheet=wb.active
        header=[str(v or '').strip() for v in next(sheet.iter_rows(max_row=1,values_only=True))]
        required=['연구원ID','월','금액(원)']
        if not all(h in header for h in required):
            raise HTTPException(422,'등록현황 양식 첫 행에는 연구원ID, 월, 금액(원)이 필요합니다.')
        cols=[header.index(h) for h in required]
        parsed=[];seen=set()
        for row_num,values in enumerate(sheet.iter_rows(min_row=2,values_only=True),start=2):
            if row_num>1002:raise HTTPException(422,'한 번에 1,000행까지만 가져올 수 있습니다.')
            if not any(v is not None for v in values):continue
            try:
                rid=values[cols[0]]
                if not isinstance(rid,int) or isinstance(rid,bool):raise ValueError()
                m=values[cols[1]]
                if isinstance(m,datetime):m=m.strftime('%Y-%m')
                m=month_checked(m)
                amt=money(values[cols[2]])
            except (IndexError,ValueError,TypeError):
                raise HTTPException(422,f'{row_num}행: 연구원ID·월·금액을 확인하세요.')
            one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
            if (rid,m) in seen:raise HTTPException(422,f'{row_num}행: 연구원과 월이 중복되었습니다.')
            seen.add((rid,m))
            parsed.append({'researcher_id':rid,'month':m,'amount_krw':amt})
        if not parsed:raise HTTPException(422,'가져올 데이터가 없습니다.')
        return parsed
    except HTTPException:raise
    except Exception:
        raise HTTPException(422,'엑셀을 읽을 수 없습니다. 제공된 XLSX 양식을 사용해 주세요.')


@app.get('/api/projects/{pid}/monthly')
def project_monthly(pid:int,month:str,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    m=month_checked(month)
    with db() as c:
        project_access(c,u,pid)
        source=one(c,'SELECT * FROM sources WHERE project_id=?',(pid,))
        version=best_version(c,m)
        vid=version['id'] if version else -1
        # Project staff see only their assigned project plan lines; no whole-lab salary data.
        ids=set()
        for sql,params in [
          ('SELECT researcher_id FROM assignments WHERE project_id=? AND start_month<=? AND end_month>=?', (pid,m,m)),
          ('SELECT researcher_id FROM registrations WHERE source_id=? AND month=?',(source['id'],m)),
          ('SELECT researcher_id FROM irim_current_monthly WHERE project_id=? AND month=?',(pid,m)),
          ('SELECT researcher_id FROM plans WHERE source_id=? AND version_id=?',(source['id'],vid)),
          ('SELECT researcher_id FROM payment_confirmations WHERE source_id=? AND month=?',(source['id'],m))]:
            ids.update(x['researcher_id'] for x in rows(c,sql,params))
        result=[]
        for rid in sorted(ids):
            person=one(c,'SELECT id,name FROM researchers WHERE id=?',(rid,))
            plan=c.execute('SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',(vid,rid,source['id'])).fetchone()
            reg=c.execute('SELECT amount_krw FROM registrations WHERE month=? AND researcher_id=? AND source_id=?',(m,rid,source['id'])).fetchone()
            paid=c.execute('SELECT COALESCE(SUM(amount_krw),0) total,COUNT(*) cnt FROM payment_confirmations WHERE month=? AND researcher_id=? AND source_id=?',(m,rid,source['id'])).fetchone()
            irim=irim_latest_row(c,pid,rid,m)
            result.append({'researcher_id':rid,'name':person['name'],
                'approved_plan_krw':plan['amount_krw'] if plan else None,
                'registered_krw':irim['scheduled_krw'] if irim else (reg['amount_krw'] if reg else None),
                'registered_origin':'iRIMS' if irim else ('수동 양식' if reg else None),
                'confirmed_paid_krw':paid['total'] if paid['cnt'] else None,
                'irim_paid_krw':irim['paid_krw'] if irim else None,
                'irim_status':irim['payment_status'] if irim else None,
                'irim_excluded':irim['excluded'] if irim else None,
                'irim_refund_target':irim['refund_target'] if irim else None,
                'difference_from_irim_krw':(plan['amount_krw']-irim['scheduled_krw']) if plan and irim and irim['scheduled_krw'] is not None else None})
        return {'month':m,'source_id':source['id'],'project_id':pid,'rows':result}


@app.post('/api/projects/{pid}/registration-preview')
async def registration_preview(pid:int,file:UploadFile=File(...),u=Depends(current_user)):
    with db() as c:
        writable_project(c,u,pid)
        s=one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))
        content=await file.read(MAX_UPLOAD+1)
        if len(content)>MAX_UPLOAD:raise HTTPException(413,'파일 크기 제한을 초과했습니다.')
        parsed=parse_registration_xlsx(content,c,pid)
        for item in parsed:
            old=c.execute('SELECT amount_krw FROM registrations WHERE source_id=? AND researcher_id=? AND month=?',
                          (s['id'],item['researcher_id'],item['month'])).fetchone()
            item['current_krw']=old['amount_krw'] if old else None
            item['changed']=old is None or old['amount_krw']!=item['amount_krw']
        return {'rows':parsed,'count':len(parsed),'warning':'미리보기입니다. 확정 업로드 시 행정 등록금액만 갱신됩니다. 실제 지급을 의미하지 않습니다.'}


@app.post('/api/projects/{pid}/registration-import')
async def registration_import(pid:int,file:UploadFile=File(...),u=Depends(current_user)):
    with db() as c:
        writable_project(c,u,pid)
        one(c,'SELECT id FROM projects WHERE id=?',(pid,))
    content=await file.read(MAX_UPLOAD+1)
    if len(content)>MAX_UPLOAD:raise HTTPException(413,'파일 크기 제한을 초과했습니다.')
    if not (file.filename or '').lower().endswith('.xlsx') or not content.startswith(b'PK\x03\x04'):
        raise HTTPException(422,'XLSX 형식만 가능합니다.')
    with db(write=True) as c:
        s=one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))
        parsed=parse_registration_xlsx(content,c,pid)
        # Input Excel is kept as evidence alongside every registration update.
        stored=secrets.token_hex(18)+'.xlsx'
        (UPLOAD_DIR/stored).write_bytes(content)
        cur=c.execute('''INSERT INTO project_files(project_id,original_name,storage_name,mime,size_bytes,sha256,uploaded_by,file_kind)
                         VALUES(?,?,?,?,?,?,?,?)''',(pid,Path(file.filename or 'registration.xlsx').name[:240],stored,
                          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',len(content),hashlib.sha256(content).hexdigest(),u['id'],'REGISTRATION'))
        fid=cur.lastrowid
        for line in parsed:
            old=c.execute('SELECT amount_krw FROM registrations WHERE month=? AND researcher_id=? AND source_id=?',
                          (line['month'],line['researcher_id'],s['id'])).fetchone()
            c.execute('''INSERT INTO registration_events(month,researcher_id,source_id,old_amount_krw,new_amount_krw,evidence_file_id,actor_id)
                        VALUES(?,?,?,?,?,?,?)''',(line['month'],line['researcher_id'],s['id'],old['amount_krw'] if old else None,
                            line['amount_krw'],fid,u['id']))
            c.execute('''INSERT INTO registrations(month,researcher_id,source_id,amount_krw,updated_by,evidence_file_id)
                         VALUES(?,?,?,?,?,?) ON CONFLICT(month,researcher_id,source_id) DO UPDATE SET
                         amount_krw=excluded.amount_krw,updated_by=excluded.updated_by,
                         evidence_file_id=excluded.evidence_file_id,updated_at=CURRENT_TIMESTAMP''',
                      (line['month'],line['researcher_id'],s['id'],line['amount_krw'],u['id'],fid))
        audit(c,u['id'],'registration.import',pid,{'rows':len(parsed),'file_id':fid})
    return {'count':len(parsed),'file_id':fid,'note':'행정 등록금액 업데이트 완료. 지급 확인은 별개입니다.'}


@app.post('/api/payments/confirm')
def confirm_payment(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','PROJECT')
    month=operational_month(p.get('month'))
    source_id=int(p.get('source_id'))
    rid=int(p.get('researcher_id'))
    amount=money(p.get('amount_krw'))
    fid=int(p.get('evidence_file_id')) if p.get('evidence_file_id') else None
    note=required_text(p.get('note'),400,'확인 사유')
    if fid is None:raise HTTPException(422,'지급 확인에는 근거자료 첨부가 필요합니다.')
    with db(write=True) as c:
        source=source_access(c,u,source_id,write=False)
        if source['project_id'] is None and u['role'] not in ('ADMIN','APPROVER'):raise HTTPException(403,'접근할 수 없습니다.')
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        f=one(c,'SELECT * FROM project_files WHERE id=?',(fid,))
        if f['project_id']!=source['project_id'] or f['file_kind']!='PAYMENT_PROOF':
            raise HTTPException(422,'지급 확인에는 동일 과제에 등록한 지급 증빙 자료가 필요합니다. 등록현황 엑셀은 사용할 수 없습니다.')
        try:
            cur=c.execute('''INSERT INTO payment_confirmations(month,researcher_id,source_id,amount_krw,evidence_file_id,note,confirmed_by)
                             VALUES(?,?,?,?,?,?,?)''',(month,rid,source_id,amount,fid,note,u['id']))
        except sqlite3.IntegrityError:
            raise HTTPException(409,'이 지급 증빙은 동일 연구원·월·재원에 이미 등록되어 있습니다.')
        audit(c,u['id'],'payment.confirm',cur.lastrowid,{'month':month,'source_id':source_id,'amount':amount})
    return {'id':cur.lastrowid,'notice':'행정 증빙에 따른 수동 지급 확인이며 은행 입금 대조가 아닙니다.'}


def graduation_month_of(r):
    # SQLite rows and dictionaries are both used in this service.
    g=r['graduation_month'] if 'graduation_month' in r.keys() else None
    legacy=r['expected_graduation'] if 'expected_graduation' in r.keys() else None
    return g or (legacy[:7] if legacy else None)


def graduation_hold(r,month,c=None):
    if c is not None:
        r,_=period_profile(c,r,month)
        if r is None:return False
    grad=graduation_month_of(r)
    return bool(grad and month in (previous_month(grad),grad))


def researcher_is_active(r,month,c=None):
    supported=False
    if c is not None:
        r,stage=period_profile(c,r,month)
        if r is None or (stage and stage['stage']=='ADMISSION_PENDING'):return False
        if stage and stage['stage']=='INTERN':
            setting=base_setting_at(c,r['id'],month,'INTERN')
            if setting and setting['kind']=='EXCLUDE':return False
            if not setting and month>=INTERN_END_MONTH:return False
            supported=bool(setting)
    grad=graduation_month_of(r)
    return (not r['archived'] and not (r['deleted_at'] if 'deleted_at' in r.keys() else None) and (supported or r['payroll_start']<=month)
            and (not r['payroll_end'] or r['payroll_end']>=month)
            and (not grad or month<=grad))


def after_graduation(c,r,month):
    # Manual graduation is a display flag, not a retroactive change of academic dates.
    if r['archived'] or r['deleted_at'] or month<max(OPERATIONS_START_MONTH,r['payroll_start']):
        return False
    grad=graduation_month_of(r) or (r['payroll_end'] if r['manual_graduated'] else None)
    return bool(grad and month>grad and not researcher_is_active(r,month,c))


def can_allocate(c,r,month):
    return researcher_is_active(r,month,c) or after_graduation(c,r,month)


def graduate_salary(c,r,month,vid):
    # A payment alone never creates a salary entitlement. No automatic salary after graduation.
    if not vid or vid<0:return None
    rid=r['id']
    adds=rows(c,"""SELECT id,amount_krw,category,reason,graduation_exception FROM adjustments
                    WHERE version_id=? AND researcher_id=?""",(vid,rid))
    if not adds and not c.execute('SELECT 1 FROM plans WHERE version_id=? AND researcher_id=?',(vid,rid)).fetchone():
        return None
    for x in adds:
        if x['graduation_exception']:x['category']='GRADUATION_EXCEPTION'
    total=sum(x['amount_krw'] for x in adds)
    tr=effective_track(c,rid,month)
    result=dict(researcher_id=rid,name=r['name'],department=r['department'],track=tr,original_track=tr,
        base_krw=0,base_label=None,nominal_base_krw=0,rate_policy_id=None,is_intern=False,lead_count=0,
        participant_count=0,lead_bonus_krw=0,participant_bonus_krw=0,graduation_month=graduation_month_of(r),
        graduation_zero_window=True,post_graduation=True,academic_stage='GRADUATED',adjustments=adds,
        adjustment_krw=total,salary_krw=total,assignments=[])
    if any(not x['graduation_exception'] for x in adds):
        result['error']='졸업 후 일반 조정 내역을 확인하고 졸업 예외로 다시 등록하세요.'
    return result


def salary_detail(c,r,month,version_id=None):
    """Recalculate a *draft* using current authorized tracks and assignment dates."""
    if month < OPERATIONS_START_MONTH:
        return None  # 2026 closes through the separately entered final balance.
    period_r,stage=period_profile(c,r,month)
    if period_r is None or not researcher_is_active(r,month,c):
        return graduate_salary(c,r,month,version_id) if after_graduation(c,r,month) else None
    is_intern=bool(stage and stage['stage']=='INTERN')
    tr='INTERN' if is_intern else effective_track(c,r['id'],month)
    if stage and stage['stage']=='DOCTOR':
        tr='DOCTOR'  # doctoral period is the same researcher, not a new identity
    elif stage and stage['stage']=='MASTER' and tr=='DOCTOR':
        tr='MASTER'  # an enrolled master's student cannot receive a doctorate base
    if not tr: return {'researcher_id':r['id'],'name':r['name'],'error':'적용할 학위 트랙이 없습니다.'}
    setting=base_setting_at(c,r['id'],month,'INTERN' if is_intern else 'DOCTOR' if tr=='DOCTOR' else 'MASTER')
    base,rate_policy_id=(intern_rate_at(c,month) if is_intern
                         else base_rate_at(c,r['department'],NRF_TRACK if setting and setting['kind']=='NRF' else tr,month))
    if setting and setting['amount_krw'] is not None:base=setting['amount_krw']
    if setting and setting['kind']=='TALENT':tr='TALENT'  # paid before admission, but not an intern
    if base is None:
        return {'researcher_id':r['id'],'name':r['name'],
                'error':f'{month}에 적용할 기본급 체계가 없습니다. 기본급 적용기간을 확인하세요.'}
    a=rows(c,'''SELECT a.role,p.id project_id,p.name project_name,p.kind project_kind FROM assignments a
               JOIN projects p ON p.id=a.project_id WHERE p.deleted_at IS NULL AND a.researcher_id=? AND a.start_month<=? AND a.end_month>=?
               AND substr(p.start_date,1,7)<=? AND substr(p.end_date,1,7)>=?''',
           (r['id'],month,month,month,month))
    if stage and stage['stage'] in ('MASTER','DOCTOR'):
        for assignment in a:
            if assignment['role']=='INTERN':
                assignment['assigned_role']='INTERN'
                assignment['role']='PARTICIPANT'
    # NATIONAL project work never pays a role incentive. COMPANY and OTHER
    # project work use the same LEAD/PARTICIPANT rates. These role bonuses
    # are independent of the funding allocations for each project.
    incentive_kinds = ('COMPANY', 'OTHER')
    lead=sum(1 for x in a if x['role']=='LEAD' and x['project_kind'] in incentive_kinds)
    participant=sum(1 for x in a if x['role']=='PARTICIPANT' and x['project_kind'] in incentive_kinds)
    adds=rows(c,'''SELECT id,amount_krw,category,reason,graduation_exception FROM adjustments
                  WHERE version_id=? AND researcher_id=?''',(version_id or -1,r['id']))
    for add in adds:
        if add['graduation_exception']:
            add['category']='GRADUATION_EXCEPTION'
    hold=graduation_hold(r,month,c)
    invalid=([*adds] if is_intern else [x for x in adds if x['category']!='GRADUATION_EXCEPTION'] if hold else [])
    adjust_total=0 if is_intern else sum(x['amount_krw'] for x in adds)
    # In the graduation month and its preceding month, ordinary base salary and
    # ALL role incentives are zero, even if an assignment remains on record.
    # Only a documented administrator-recorded exceptional adjustment may pay.
    paid_base=0 if hold else base
    lead_bonus=0 if hold or is_intern else lead*ROLE_RATES['LEAD']
    participant_bonus=0 if hold or is_intern else participant*ROLE_RATES['PARTICIPANT']
    total=paid_base+lead_bonus+participant_bonus+adjust_total
    result={'researcher_id':r['id'],'name':r['name'],'department':r['department'],'track':tr,
            'original_track':raw_track(c,r['id'],month),'base_krw':paid_base,
            'base_label':BASE_SETTINGS[setting['kind']][0] if setting else None,
            'nominal_base_krw':base,'rate_policy_id':rate_policy_id,'is_intern':is_intern,'lead_count':lead,
            'participant_count':participant,'lead_bonus_krw':lead_bonus,
            'participant_bonus_krw':participant_bonus,
            'graduation_month':graduation_month_of(period_r),'graduation_zero_window':hold,
            'academic_stage':stage['stage'] if stage else r['degree'],
            'adjustments':adds,'adjustment_krw':adjust_total,'salary_krw':total,'assignments':a}
    if invalid:
        result['error']=('인턴 기간에는 별도 인센티브·조정을 적용할 수 없습니다.' if is_intern else
                         '졸업 전 2개월에는 졸업 예외 지급만 허용됩니다. 기존 일반 조정 내역을 정리해 주세요.')
    return result


def approval_open(c,month):
    return c.execute("SELECT * FROM month_versions WHERE month=? AND status IN ('DRAFT','SUBMITTED') ORDER BY revision DESC LIMIT 1",(month,)).fetchone()


def best_version(c,month):
    return c.execute('''SELECT * FROM month_versions WHERE month=? AND status IN ('DRAFT','SUBMITTED','APPROVED','SUPERSEDED')
            ORDER BY CASE status WHEN 'DRAFT' THEN 4 WHEN 'SUBMITTED' THEN 3 WHEN 'APPROVED' THEN 2 ELSE 1 END DESC,revision DESC LIMIT 1''',(month,)).fetchone()


def draft_version(c,month,uid):
    existing=approval_open(c,month)
    if existing:
        if existing['status']!='DRAFT':raise HTTPException(409,'기존 대기 기록이 있습니다. 데이터 이전 후 새로 실행해 주세요.')
        return dict(existing)
    latest=c.execute('SELECT * FROM month_versions WHERE month=? ORDER BY revision DESC LIMIT 1',(month,)).fetchone()
    rev=(latest['revision']+1) if latest else 1
    source=c.execute('''SELECT * FROM month_versions WHERE month=? AND status IN ('APPROVED','REJECTED','SUPERSEDED')
                ORDER BY revision DESC LIMIT 1''',(month,)).fetchone()
    cur=c.execute('INSERT INTO month_versions(month,revision,status,based_on_id,created_by) VALUES(?,?,?,?,?)',
                  (month,rev,'DRAFT',source['id'] if source else None,uid))
    vid=cur.lastrowid
    if source:
        c.execute('''INSERT INTO plans(version_id,researcher_id,source_id,amount_krw)
             SELECT ?,researcher_id,source_id,amount_krw FROM plans WHERE version_id=?''',(vid,source['id']))
        c.execute('''INSERT INTO adjustments(version_id,researcher_id,amount_krw,category,reason,created_by,graduation_exception)
             SELECT ?,researcher_id,amount_krw,category,reason,?,graduation_exception FROM adjustments WHERE version_id=?''',(vid,uid,source['id']))
    return dict(one(c,'SELECT * FROM month_versions WHERE id=?',(vid,)))


def combined_view(c,month,version):
    # Include archived researchers in finalized snapshots; archival is not record deletion.
    rs=rows(c,'SELECT * FROM researchers ORDER BY id')
    vid=version['id'] if version else -1
    plan_rows=rows(c,'''SELECT pl.researcher_id,pl.source_id,pl.amount_krw,s.kind,s.name source_name
                           FROM plans pl JOIN sources s ON s.id=pl.source_id WHERE pl.version_id=?''',(vid,))
    reg_rows=rows(c,'SELECT * FROM registrations WHERE month=?',(month,))
    irim_rows=rows(c,'''SELECT i.*,s.id source_id FROM irim_current_monthly i
          JOIN sources s ON s.project_id=i.project_id WHERE i.month=?''',(month,))
    paid_rows=rows(c,'SELECT researcher_id,source_id,SUM(amount_krw) amount_krw FROM payment_confirmations WHERE month=? GROUP BY researcher_id,source_id',(month,))
    reg_map={(x['researcher_id'],x['source_id']):x['amount_krw'] for x in reg_rows}
    irim_map={(x['researcher_id'],x['source_id']):x for x in irim_rows}
    paid_map={(x['researcher_id'],x['source_id']):x['amount_krw'] for x in paid_rows}
    if version and version['status']!='DRAFT' and version['salary_snapshot']:
        salary_map={x['researcher_id']:x for x in json.loads(version['salary_snapshot'])}
    else:
        salary_map={r['id']:d for r in rs if (d:=salary_detail(c,r,month,vid)) is not None}
    result=[]
    for r in rs:
        if r['id'] not in salary_map and not researcher_is_active(r,month,c):
            continue
        s=salary_map.get(r['id'])
        if s is None:s={'researcher_id':r['id'],'name':r['name'],'error':'이전 확정 기록에 연구원이 없습니다.'}
        snapshot_dept=s.get('department')
        # Update the visible current identity without rewriting the signed salary snapshot.
        s={**s,'name':r['name'],'department':r['department']}
        matched=[x for x in plan_rows if x['researcher_id']==r['id']]
        total=sum(x['amount_krw'] for x in matched)
        national=sum(x['amount_krw'] for x in matched if x['kind']=='NATIONAL')
        threshold=NATIONAL_LIMIT.get(s.get('track'),0)
        cells=[]
        all_keys=set((x['source_id'] for x in matched))
        all_keys.update(x['source_id'] for x in reg_rows if x['researcher_id']==r['id'])
        all_keys.update(x['source_id'] for x in irim_rows if x['researcher_id']==r['id'])
        all_keys.update(x['source_id'] for x in paid_rows if x['researcher_id']==r['id'])
        for sid in sorted(all_keys):
            source=next((x for x in matched if x['source_id']==sid),None)
            irim=irim_map.get((r['id'],sid))
            cells.append({'source_id':sid,
                          'planned_krw':source['amount_krw'] if source else None,
                          'registered_krw':irim['scheduled_krw'] if irim else reg_map.get((r['id'],sid)),
                          'registered_origin':'iRIMS' if irim else ('수동 양식' if (r['id'],sid) in reg_map else None),
                          'confirmed_paid_krw':paid_map.get((r['id'],sid)),
                          'irim_paid_krw':irim['paid_krw'] if irim else None,
                          'irim_excluded':irim['excluded'] if irim else None,
                          'irim_refund_target':irim['refund_target'] if irim else None,
                          'kind':source['kind'] if source else None})
        finalized_needs_recheck=bool(version and version['status'] in ('APPROVED','SUBMITTED','SUPERSEDED')
                                    and (s.get('graduation_month')!=graduation_month_of(r) or
                                         (snapshot_dept is not None and snapshot_dept!=r['department'])))
        result.append({**s,'graduation_month_current':graduation_month_of(r),
                       'is_graduated_now':researcher_is_graduated(r),
                       'finalized_needs_recheck':finalized_needs_recheck,
                       'plan_total_krw':total,'has_plan':bool(matched),
                       'difference_krw':total-s.get('salary_krw',0) if 'salary_krw' in s else None,
                       'national_krw':national,'national_limit_krw':threshold,
                       'national_percent':round(national*100/threshold,2) if threshold else None,
                       'plan_cells':cells})
    return result


def completed_refund_totals(c, start, end, source_id=None):
    query='''SELECT researcher_id,month,SUM(amount_krw) amount FROM payroll_refund_entries
        WHERE status='COMPLETED' AND month BETWEEN ? AND ?'''
    params=[start,end]
    if source_id is not None:
        query+=' AND source_id=?'
        params.append(source_id)
    return {(r['researcher_id'],r['month']):r['amount'] for r in
            rows(c,query+' GROUP BY researcher_id,month',params)}


def monthly_payroll_report(c,month,version):
    people=combined_view(c,month,version)
    refunds=completed_refund_totals(c,month,month)
    missing={rid for rid,_ in refunds}-{r['researcher_id'] for r in people}
    if missing:
        slots=','.join('?' for _ in missing)
        for r in rows(c,f'SELECT * FROM researchers WHERE id IN ({slots}) ORDER BY id',tuple(sorted(missing))):
            people.append({'researcher_id':r['id'],'name':r['name'],'department':r['department'],
                'graduation_month_current':graduation_month_of(r),'is_graduated_now':researcher_is_graduated(r),
                'plan_total_krw':0,'plan_cells':[],'has_plan':False,'refund_only':True})
    for person in people:
        refund=refunds.get((person['researcher_id'],month),0)
        net=person['plan_total_krw']-refund
        salary=person.get('salary_krw')
        person.update(has_payroll_activity=bool(person.get('salary_krw') or person['plan_total_krw'] or refund),
                      refund_completed_krw=refund,net_plan_total_krw=net,
                      net_difference_krw=net-salary if salary is not None else None)
    return ordered_people(c,people)


@app.get('/api/payroll/{month}')
def get_payroll(month:str,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    m=month_checked(month)
    with db() as c:
        v=best_version(c,m)
        candidates=[dict(researcher_id=r['id'],name=r['name'],graduation_month=graduation_month_of(r),
                         track=effective_track(c,r['id'],m)) for r in ordered_people(c,rows(c,'SELECT * FROM researchers ORDER BY name'))
                    if after_graduation(c,r,m)]
        return {'month':m,'version':dict(v) if v else None,'graduate_candidates':candidates,
                'current_month':korea_current_month(),
                'people':monthly_payroll_report(c,m,v),
                'history':rows(c,'SELECT id,revision,status,created_at,submitted_at,reviewed_at FROM month_versions WHERE month=? ORDER BY revision DESC',(m,))}


@app.post('/api/payroll/{month}/plans')
def set_plan(month:str,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    month=operational_month(month)
    rid=int(p.get('researcher_id'))
    sid=int(p.get('source_id'))
    amount=p.get('amount_krw')
    if amount is not None: money(amount)
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if not can_allocate(c,r,month):raise HTTPException(422,'해당 월 급여 대상 연구원이 아닙니다.')
        source=one(c,'''SELECT s.id,s.project_id,pr.start_date,pr.end_date FROM sources s LEFT JOIN projects pr ON pr.id=s.project_id
                 WHERE s.id=? AND (s.project_id IS NULL OR pr.deleted_at IS NULL)''',(sid,))
        if source['project_id'] and not source['start_date']:
            raise HTTPException(422,'과제 수행기간을 먼저 등록해 주세요.')
        if source['project_id'] and amount and not (source['start_date'][:7]<=month<=(source['end_date'] or '')[:7]):
            raise HTTPException(422,'과제 수행기간 밖입니다. 지급월을 확인하세요.')
        v=draft_version(c,month,u['id'])
        expected=p.get('expected_edit_revision')
        if not isinstance(expected,int) or expected!=v['edit_revision']:
            raise HTTPException(409,'다른 사용자가 이 월의 인건비를 수정했습니다. 화면을 새로고침한 뒤 다시 입력하세요.')
        previously_paid=c.execute('''SELECT COALESCE(SUM(amount_krw),0) total FROM payment_confirmations
                     WHERE month=? AND researcher_id=? AND source_id=?''',(month,rid,sid)).fetchone()['total']
        current_plan=c.execute('SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',(v['id'],rid,sid)).fetchone()
        irim_paid=c.execute('''SELECT i.paid_krw,i.scheduled_krw FROM irim_monthly_rows i
              JOIN irim_import_batches b ON b.id=i.batch_id
              JOIN sources src ON src.project_id=b.project_id
              WHERE src.id=? AND b.researcher_id=? AND i.month=? AND (i.paid_krw>0 OR i.payment_status='지급')
              ORDER BY b.id DESC LIMIT 1''',(sid,rid,month)).fetchone()
        protected=previously_paid>0 or irim_paid is not None
        if protected:
            if current_plan is None:
                official=irim_paid['scheduled_krw'] if irim_paid and irim_paid['scheduled_krw'] is not None else (irim_paid['paid_krw'] if irim_paid else previously_paid)
                if amount != official:
                    raise HTTPException(409,'iRIMS 지급기록 또는 지급 확인 자료가 있는 월은 해당 기록과 같은 금액으로만 최초 편성할 수 있습니다.')
            elif amount != current_plan['amount_krw']:
                raise HTTPException(409,'iRIMS 지급기록 또는 지급 확인 자료가 있는 월의 편성금액은 보존됩니다.')
        if amount is None:
            c.execute('DELETE FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',(v['id'],rid,sid))
        else:
            c.execute('''INSERT INTO plans(version_id,researcher_id,source_id,amount_krw) VALUES(?,?,?,?)
                  ON CONFLICT(version_id,researcher_id,source_id) DO UPDATE SET amount_krw=excluded.amount_krw''',
                  (v['id'],rid,sid,amount))
        c.execute('UPDATE month_versions SET edit_revision=edit_revision+1 WHERE id=?',(v['id'],))
        audit(c,u['id'],'plan.set',v['id'],{'month':month,'researcher_id':rid,'source_id':sid,'before_krw':current_plan['amount_krw'] if current_plan else None,'amount_krw':amount})
    return {'version_id':v['id'],'revision':v['revision'],'saved':True}


@app.post('/api/payroll/{month}/adjustments')
def add_adjustment(month:str,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    month=operational_month(month)
    rid=int(p.get('researcher_id'))
    amt=money(p.get('amount_krw'),allow_negative=True)
    kind=enum(p.get('category','BONUS'),('BONUS','ASSISTANT','OTHER','GRADUATION_EXCEPTION'),'조정 사유 유형')
    reason=required_text(p.get('reason'),500,'조정 사유')
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        if not can_allocate(c,r,month):raise HTTPException(422,'해당 월 급여 대상 연구원이 아닙니다.')
        _,academic_stage=period_profile(c,r,month)
        if academic_stage and academic_stage['stage']=='INTERN':
            raise HTTPException(422,'입학 전 기간에는 과제·특별 인센티브를 추가할 수 없습니다. 금액은 연구원의 기본급 설정에서 바꿔 주세요.')
        if graduation_hold(r,month,c) or after_graduation(c,r,month):
            if kind!='GRADUATION_EXCEPTION' or amt<=0:
                raise HTTPException(422,'졸업 직전월부터는 사유와 양수의 예외 결정액을 입력하세요.')
        elif kind=='GRADUATION_EXCEPTION':
            raise HTTPException(422,'졸업 예외 결정액은 졸업 직전월부터 등록할 수 있습니다.')
        v=draft_version(c,month,u['id'])
        if p.get('expected_edit_revision')!=v['edit_revision']:
            raise HTTPException(409,'다른 사용자가 이 월을 수정했습니다. 새로고침해 주세요.')
        # Preserve the legacy category CHECK without rebuilding historical tables;
        # store the explicit graduation-exception marker in a dedicated column.
        stored_kind='OTHER' if kind=='GRADUATION_EXCEPTION' else kind
        is_graduation_exception=1 if kind=='GRADUATION_EXCEPTION' else 0
        cur=c.execute('''INSERT INTO adjustments(version_id,researcher_id,amount_krw,category,reason,created_by,graduation_exception)
                         VALUES(?,?,?,?,?,?,?)''',
                      (v['id'],rid,amt,stored_kind,reason,u['id'],is_graduation_exception))
        projected=salary_detail(c,r,month,v['id'])
        if projected and projected.get('salary_krw',0)<0:
            raise HTTPException(422,'별도 조정 후 결정인건비가 음수가 될 수 없습니다.')
        c.execute('UPDATE month_versions SET edit_revision=edit_revision+1 WHERE id=?',(v['id'],))
        audit(c,u['id'],'salary.adjustment',cur.lastrowid,{'month':month,'researcher_id':rid,'amount':amt,'reason':reason})
    return {'id':cur.lastrowid,'version_id':v['id']}


@app.delete('/api/adjustments/{aid}')
def del_adjustment(aid:int,u=Depends(current_user)):
    allowed(u,'ADMIN')
    with db(write=True) as c:
        a=one(c,'SELECT * FROM adjustments WHERE id=?',(aid,))
        v=one(c,'SELECT status FROM month_versions WHERE id=?',(a['version_id'],))
        if v['status']!='DRAFT':raise HTTPException(409,'제출한 인건비는 수정할 수 없습니다.')
        c.execute('DELETE FROM adjustments WHERE id=?',(aid,))
        c.execute('UPDATE month_versions SET edit_revision=edit_revision+1 WHERE id=?',(a['version_id'],))
        audit(c,u['id'],'adjustment.remove',aid)
    return {'ok':True}


@app.post('/api/payroll/{month}/close')
def close_month(month:str,p:dict,u=Depends(current_user)):
    """Optional administrator snapshot, not a professor-approval workflow."""
    allowed(u,'ADMIN')
    month=operational_month(month)
    reason=str(p.get('variance_reason','')).strip()
    if len(reason)>1000:raise HTTPException(422,'사유는 1000자 이하입니다.')
    with db(write=True) as c:
        v=approval_open(c,month)
        if not v or v['status']!='DRAFT':raise HTTPException(409,'저장할 작성 중 버전이 없습니다.')
        if p.get('expected_edit_revision') != v['edit_revision']:
            raise HTTPException(409,'저장 전에 다른 수정이 발생했습니다. 다시 확인하세요.')
        data=combined_view(c,month,v)
        errors=[]; warnings=[]
        if not data:errors.append('활성 연구원이 없습니다.')
        for r in data:
            if r.get('error'):errors.append(f"{r['name']}: {r['error']}");continue
            if not r['has_plan'] and not (r.get('graduation_zero_window') and r['salary_krw']==0):errors.append(f"{r['name']}: 계획금액이 미입력 상태입니다. 0원도 명시적으로 입력하세요.")
            if r['national_krw']>r['national_limit_krw']:
                errors.append(f"{r['name']}: 국가과제 참여율 {r['national_percent']}%로 100%를 초과했습니다.")
            if r['difference_krw']!=0 and not (r.get('graduation_zero_window') and r['salary_krw']==0):
                warnings.append(f"{r['name']}: 결정인건비와 계획금액의 차이 {r['difference_krw']:,}원")
        if warnings and not reason: errors.append('금액 차이가 있다면 사유를 입력해야 합니다.')
        projects=rows(c,"SELECT id,name FROM projects WHERE deleted_at IS NULL AND requires_assignment=1 AND status='ACTIVE' AND substr(start_date,1,7)<=? AND substr(end_date,1,7)>=?",(month,month))
        for project in projects:
            leads=c.execute("""SELECT COUNT(*) n FROM assignments WHERE project_id=? AND role='LEAD'
                     AND start_month<=? AND end_month>=?""",(project['id'],month,month)).fetchone()['n']
            if leads!=1:errors.append(f"{project['name']}: 해당 월에 실무책임자 1명이 필요합니다 (현재 {leads}명).")
        if errors:raise HTTPException(422,{'errors':errors,'warnings':warnings})
        salary_only=[{k:v for k,v in r.items() if k not in ('plan_total_krw','has_plan','difference_krw','national_krw',
                     'national_limit_krw','national_percent','plan_cells')} for r in data]
        snapshot=json.dumps(salary_only,ensure_ascii=False,sort_keys=True)
        plans=rows(c,'SELECT researcher_id,source_id,amount_krw FROM plans WHERE version_id=? ORDER BY researcher_id,source_id',(v['id'],))
        digest=hashlib.sha256((snapshot+json.dumps(plans,sort_keys=True)).encode()).hexdigest()
        c.execute("UPDATE month_versions SET status='SUPERSEDED' WHERE month=? AND status='APPROVED'",(month,))
        c.execute("""UPDATE month_versions SET status='APPROVED',submitted_by=?,submitted_at=?,salary_snapshot=?,
                     snapshot_hash=?,variance_reason=?,note='담당자 기준본 저장 (교수 승인 없음)' WHERE id=?""",
                  (u['id'],now(),snapshot,digest,reason,v['id']))
        audit(c,u['id'],'month.snapshot',v['id'],{'month':month,'warnings':warnings,'hash':digest})
    return {'version_id':v['id'],'status':'CLOSED','warnings':warnings}


@app.post('/api/payroll/{month}/submit')
def deprecated_submit(month:str,p:dict,u=Depends(current_user)):
    raise HTTPException(410,'교수님 승인 요청은 제거되었습니다. /close로 담당자 기준본을 저장하세요.')


@app.post('/api/payroll/versions/{vid}/decision')
def disabled_month_decision(vid:int,p:dict,u=Depends(current_user)):
    raise HTTPException(410,'교수님의 인건비 승인 기능은 제거되었습니다.')

def payroll_person_visible(person, current_month, hide_expired=False, hide_manual_graduated=False):
    """Hide only graduates without salary, allocation or completed refunds in the report period."""
    if person.get('has_payroll_activity') or person.get('refund_completed_krw'):
        return True
    grad=person.get('graduation_month_current') or person.get('graduation_month')
    if hide_expired and grad and grad<current_month:
        return False
    if hide_manual_graduated and person.get('is_graduated_now'):
        return False
    return True


@app.get('/api/payroll/{month}/export')
def export_month(month:str,hide_expired:bool=False,hide_manual_graduated:bool=False,u=Depends(current_user)):

    allowed(u,'ADMIN','APPROVER')
    m=month_checked(month)
    with db() as c:
        v=best_version(c,m)
        people=monthly_payroll_report(c,m,v)
        sources=rows(c,'SELECT * FROM sources ORDER BY kind,name')
    current=korea_current_month()
    people=[r for r in people if r['refund_completed_krw'] or
            payroll_person_visible(r,current,hide_expired,hide_manual_graduated)]
    wb=Workbook();ws=wb.active;ws.title=f'{m} 인건비'
    status=v['status'] if v else 'PREVIEW'
    ws.append([f'{m} 연구실 인건비 (버전: {status})'])
    header=['연구원','소속','트랙','기본급(원)','책임수당(원)','참여수당(원)','기타조정(원)','결정인건비(원)']+[s['name'] for s in sources]+['배분합계(원)','환수 완료(원)','순 지급합계(원)','차액(원)','국가과제 참여율(%)']
    ws.append(header)
    for r in people:
        cellmap={cell['source_id']:cell['planned_krw'] for cell in r['plan_cells']}
        ws.append([r['name'],r.get('department'),r.get('track'),r.get('base_krw'),r.get('lead_bonus_krw'),
          r.get('participant_bonus_krw'),r.get('adjustment_krw'),r.get('salary_krw')]+[cellmap.get(s['id']) for s in sources]+[
           r['plan_total_krw'],r['refund_completed_krw'],r['net_plan_total_krw'],
           r['net_difference_krw'],r.get('national_percent')])
    for cell in ws[2]:
        cell.font=Font(bold=True,color='FFFFFF')
        cell.fill=PatternFill('solid',fgColor='24486B')
        cell.alignment=Alignment(wrap_text=True)
    ws.row_dimensions[2].height=36
    ws.column_dimensions['A'].width=21
    for col in range(2,len(header)+1):
        from openpyxl.utils import get_column_letter
        ws.column_dimensions[get_column_letter(col)].width=20
    ws.freeze_panes='D3'
    out=io.BytesIO();wb.save(out);out.seek(0)
    return StreamingResponse(out,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
              headers={'Content-Disposition':f'attachment; filename="payroll_{m}.xlsx"','Cache-Control':'no-store'})

@app.get('/api/change-requests')
def list_requests(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        base='''SELECT cr.*,p.name project_name,r.name researcher_name,
          (SELECT COUNT(*) FROM request_comments rc WHERE rc.request_id=cr.id) comment_count
          FROM change_requests cr JOIN projects p ON p.id=cr.project_id
          JOIN researchers r ON r.id=cr.researcher_id'''
        return rows(c,base+' ORDER BY cr.id DESC')


@app.get('/api/change-requests/{cid}')
def request_detail(cid:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        obj=one(c,'SELECT * FROM change_requests WHERE id=?',(cid,))
        project_access(c,u,obj['project_id'])
        obj['comments']=rows(c,'''SELECT rc.*,u.display_name author FROM request_comments rc
                                JOIN users u ON u.id=rc.author_id WHERE rc.request_id=? ORDER BY rc.id''',(cid,))
        return obj


@app.get('/api/refunds')
def list_refunds(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        return rows(c,'''SELECT rc.*,r.name researcher_name,s.name source_name FROM refund_cases rc
                JOIN researchers r ON r.id=rc.researcher_id
                LEFT JOIN sources s ON s.id=rc.source_id ORDER BY rc.id DESC''')


@app.get('/api/change-logs')
def list_change_logs(limit:int=100,only_pending:bool=False,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    limit=max(1,min(limit,250))
    with db() as c:
        entries=rows(c,'''SELECT a.id,a.operation,a.target,a.detail_json,a.created_at,
                    u.display_name actor_name,
                    v.status review_status,v.reviewer_id,v.feedback,v.reviewed_at
                    FROM change_log_reviews v JOIN audit_log a ON a.id=v.audit_id
                    LEFT JOIN users u ON u.id=a.actor_id
                    WHERE (?=0 OR v.status='PENDING')
                    ORDER BY a.id DESC LIMIT ?''',(int(only_pending),limit))
        ids=[r['id'] for r in entries]
        if ids:
            marks=','.join('?' for _ in ids)
            comments=rows(c,f'''SELECT n.audit_id,n.body,n.created_at,u.display_name author
                  FROM change_log_comments n JOIN users u ON u.id=n.author_id
                  WHERE n.audit_id IN ({marks}) ORDER BY n.id''',tuple(ids))
            for event in entries:
                event['comments']=[x for x in comments if x['audit_id']==event['id']]
        for event in entries:
            try: event['details']=json.loads(event.pop('detail_json') or '{}')
            except (TypeError,ValueError):event['details']={}
            event.setdefault('comments',[])
        return entries


@app.post('/api/change-logs/{log_id}/review')
def review_change_log(log_id:int,p:dict,u=Depends(current_user)):
    if u['role']!='APPROVER':
        raise HTTPException(403,'변경 내역 승인·반려는 교수님만 가능합니다.')
    decision=enum(p.get('decision'),('ACCEPTED','REVISE'),'검토 결과')
    feedback=str(p.get('feedback') or '').strip()
    if decision=='REVISE':feedback=required_text(feedback,2000,'반려 및 수정 의견')
    elif len(feedback)>2000:raise HTTPException(422,'의견은 2000자 이내로 입력해 주세요.')
    with db(write=True) as c:
        item=one(c,'SELECT status FROM change_log_reviews WHERE audit_id=?',(log_id,))
        if item['status']!='PENDING':
            raise HTTPException(409,'이미 검토되었거나 교수님 본인이 처리한 변경 내역입니다.')
        c.execute('UPDATE change_log_reviews SET status=?,reviewer_id=?,feedback=?,reviewed_at=? WHERE audit_id=?',
                  (decision,u['id'],feedback,now(),log_id))
        if feedback:
            c.execute('INSERT INTO change_log_comments(audit_id,author_id,body) VALUES(?,?,?)',
                      (log_id,u['id'],feedback))
        # Review is post-change feedback, not a rollback/approval precondition.
    return {'ok':True,'status':decision,'applied_data_unchanged':True}


@app.post('/api/change-logs/{log_id}/comments')
def comment_change_log(log_id:int,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    msg=required_text(p.get('body'),2000,'의견')
    with db(write=True) as c:
        one(c,'SELECT audit_id FROM change_log_reviews WHERE audit_id=?',(log_id,))
        c.execute('INSERT INTO change_log_comments(audit_id,author_id,body) VALUES(?,?,?)',
                  (log_id,u['id'],msg))
    return {'ok':True}

@app.get('/api/manager-reports')
def list_manager_reports(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        data=rows(c,'''SELECT r.*,u.display_name author,p.name project_name,rs.name researcher_name
            FROM manager_reports r JOIN users u ON u.id=r.created_by
            LEFT JOIN projects p ON p.id=r.project_id
            LEFT JOIN researchers rs ON rs.id=r.researcher_id
            ORDER BY r.id DESC''')
        for item in data:
            item['comments']=rows(c,'''SELECT mc.body,mc.created_at,u.display_name author
                FROM manager_report_comments mc JOIN users u ON u.id=mc.author_id
                WHERE mc.report_id=? ORDER BY mc.id''',(item['id'],))
        return data


@app.post('/api/manager-reports')
def send_manager_report(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    title=required_text(p.get('title'),200,'보고 제목')
    body=required_text(p.get('body'),3000,'보고 내용')
    month=month_checked(p['month']) if p.get('month') else None
    proj=p.get('project_id');rid=p.get('researcher_id')
    with db(write=True) as c:
        if proj:one(c,'SELECT id FROM projects WHERE id=?',(int(proj),))
        if rid:one(c,'SELECT id FROM researchers WHERE id=?',(int(rid),))
        report_id=c.execute('''INSERT INTO manager_reports(title,body,project_id,researcher_id,month,created_by)
             VALUES(?,?,?,?,?,?)''',(title,body,int(proj) if proj else None,
                     int(rid) if rid else None,month,u['id'])).lastrowid
        audit(c,u['id'],'manager.report.create',report_id,{'month':month,'project_id':proj})
    return {'id':report_id,'status':'NEW'}


@app.post('/api/manager-reports/{report_id}/comment')
def comment_manager_report(report_id:int,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    text=required_text(p.get('body'),2000,'댓글')
    with db(write=True) as c:
        one(c,'SELECT id FROM manager_reports WHERE id=?',(report_id,))
        rowid=c.execute('INSERT INTO manager_report_comments(report_id,author_id,body) VALUES(?,?,?)',
                        (report_id,u['id'],text)).lastrowid
        audit(c,u['id'],'manager.report.comment',report_id,{'comment_id':rowid})
    return {'id':rowid}


@app.patch('/api/manager-reports/{report_id}')
def review_manager_report(report_id:int,u=Depends(current_user)):
    allowed(u,'APPROVER')
    with db(write=True) as c:
        one(c,'SELECT id FROM manager_reports WHERE id=?',(report_id,))
        c.execute("UPDATE manager_reports SET status='REVIEWED',reviewed_at=? WHERE id=?",(now(),report_id))
        audit(c,u['id'],'manager.report.read',report_id)
    return {'ok':True,'status':'REVIEWED'}


@app.get('/api/professor/overview')
def professor_overview(month:str,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    m=month_checked(month)
    with db() as c:
        v=best_version(c,m)
        people=combined_view(c,m,v)
        project_rows=rows(c,"SELECT id,name,kind,status,start_date,end_date FROM projects WHERE deleted_at IS NULL ORDER BY name")
        directives=rows(c,"SELECT status,COUNT(*) n FROM professor_instructions GROUP BY status")
        return {'month':m,'version_status':v['status'] if v else None,
                'researcher_count':len(people),
                'salary_total_krw':sum(r.get('salary_krw') or 0 for r in people),
                'planned_total_krw':sum(r.get('plan_total_krw') or 0 for r in people),
                'mismatch_count':sum(1 for r in people if r.get('has_plan') and r.get('difference_krw')!=0),
                'national_cap_exceeded':sum(1 for r in people if (r.get('national_percent') or 0)>100),
                'project_count':len(project_rows), 'projects':project_rows,
                'instructions':{x['status']:x['n'] for x in directives}}


@app.get('/api/professor/instructions')
def list_instructions(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        data=rows(c,"""SELECT d.*,u.display_name professor_name,p.name project_name,r.name researcher_name
            FROM professor_instructions d JOIN users u ON u.id=d.created_by
            LEFT JOIN projects p ON p.id=d.project_id
            LEFT JOIN researchers r ON r.id=d.researcher_id ORDER BY d.id DESC""")
        for d in data:
            d['comments']=rows(c,"""SELECT c.id,c.body,c.created_at,u.display_name author
                    FROM instruction_comments c JOIN users u ON u.id=c.author_id
                    WHERE c.instruction_id=? ORDER BY c.id""",(d['id'],))
        return data


@app.post('/api/professor/instructions')
def create_instruction(p:dict,u=Depends(current_user)):
    allowed(u,'APPROVER')
    body=required_text(p.get('body'),2000,'수정 지시')
    month=month_checked(p['month']) if p.get('month') else None
    project_id=int(p['project_id']) if p.get('project_id') else None
    researcher_id=int(p['researcher_id']) if p.get('researcher_id') else None
    with db(write=True) as c:
        if project_id:one(c,'SELECT id FROM projects WHERE id=?',(project_id,))
        if researcher_id:one(c,'SELECT id FROM researchers WHERE id=?',(researcher_id,))
        cur=c.execute("""INSERT INTO professor_instructions(project_id,researcher_id,month,body,created_by)
                         VALUES(?,?,?,?,?)""",(project_id,researcher_id,month,body,u['id']))
        audit(c,u['id'],'professor.instruction.create',cur.lastrowid,
              {'month':month,'project_id':project_id,'researcher_id':researcher_id})
        return {'id':cur.lastrowid,'status':'OPEN'}


@app.post('/api/professor/instructions/{iid}/comment')
def instruction_comment(iid:int,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    body=required_text(p.get('body'),2000,'답변')
    with db(write=True) as c:
        one(c,'SELECT id FROM professor_instructions WHERE id=?',(iid,))
        cur=c.execute('INSERT INTO instruction_comments(instruction_id,author_id,body) VALUES(?,?,?)',
                      (iid,u['id'],body))
        audit(c,u['id'],'professor.instruction.comment',iid,{'comment_id':cur.lastrowid})
        return {'id':cur.lastrowid}


@app.patch('/api/professor/instructions/{iid}')
def instruction_progress(iid:int,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    new=enum(p.get('status'),('OPEN','IN_PROGRESS','DONE'),'처리 상태')
    with db(write=True) as c:
        prev=one(c,'SELECT status FROM professor_instructions WHERE id=?',(iid,))
        if prev['status']!=new:
            c.execute('UPDATE professor_instructions SET status=?,updated_at=? WHERE id=?',(new,now(),iid))
            audit(c,u['id'],'professor.instruction.status',iid,{'old':prev['status'],'new':new})
        return {'id':iid,'status':new}


@app.get('/api/alerts')
def alerts(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    today=datetime.now(KOREA_TZ).date()
    out=[]
    with db() as c:
        for r in rows(c,'''SELECT id,name,graduation_month,expected_graduation FROM researchers
                        WHERE archived=0 AND deleted_at IS NULL AND manual_graduated=0
                        AND (graduation_month IS NOT NULL OR expected_graduation IS NOT NULL)'''):
            grad=graduation_month_of(r)
            hold_start=date.fromisoformat(previous_month(grad)+'-01')
            if 0 <= (hold_start-today).days <= 65:
                out.append({'kind':'GRADUATION','text':f"{r['name']}: 졸업 {grad}, 직전월부터 결정인건비 0원 적용 예정"})
        for p in rows(c,"SELECT name,end_date FROM projects WHERE deleted_at IS NULL AND status='ACTIVE'"):
            dt=date.fromisoformat(p['end_date'])
            if 0 <= (dt-today).days <= 60:
                out.append({'kind':'PROJECT_END','text':f"{p['name']}: 과제 종료일 {dt.isoformat()} 확인 필요"})
    return out


# Every policy is a full six-cell wage grid for a contiguous range of calendar months.
# The initial 2026-09 policy is seeded from the former fixed constants. A subsequent
# policy is effective only from its future approved start month, never retrospectively.
def previous_month(month:str)->str:
    y,m=map(int,month.split('-'))
    return f'{y-1:04d}-12' if m==1 else f'{y:04d}-{m-1:02d}'


def next_month(month:str)->str:
    y,m=map(int,month.split('-'))
    return f'{y+1:04d}-01' if m==12 else f'{y:04d}-{m+1:02d}'


def earliest_new_rate_month()->str:
    # Korean payroll policy: policies approved this month may first start next month.
    return next_month(korea_current_month())


def active_salary_policy(c,month:str):
    return c.execute("""SELECT * FROM salary_policies WHERE status='APPROVED' AND start_month<=?
                        AND (end_month IS NULL OR end_month>=?)
                        ORDER BY start_month DESC LIMIT 1""",(month,month)).fetchone()


def policy_grid(c,policy_id:int)->dict:
    rates={dept:{} for dept in DEPTS}
    for r in c.execute('SELECT department,track,base_krw FROM salary_policy_rates WHERE policy_id=?',(policy_id,)):
        rates[r['department']][r['track']]=r['base_krw']
    for r in c.execute('SELECT department,base_krw FROM salary_policy_nrf_rates WHERE policy_id=?',(policy_id,)):
        rates[r['department']][NRF_TRACK]=r['base_krw']
    return rates


def intern_rate_at(c,month:str):
    policy=active_salary_policy(c,month)
    if not policy:return None,None
    found=c.execute('SELECT base_krw FROM salary_policy_intern_rates WHERE policy_id=?',
                    (policy['id'],)).fetchone()
    return (found['base_krw'],policy['id']) if found else (None,policy['id'])


def base_rate_at(c,dept:str,track:str,month:str):
    policy=active_salary_policy(c,month)
    if not policy:return None,None
    return policy_grid(c,policy['id'])[dept].get(track),policy['id']


def rate_grid_input(data:dict):
    if not isinstance(data,dict) or set(data)!=set(DEPTS):
        raise HTTPException(422,'두 소속 학과의 기본급을 모두 입력해야 합니다.')
    out={}
    for dept in DEPTS:
        levels=data[dept]
        if not isinstance(levels,dict) or set(levels)!=set(RATE_TRACKS):
            raise HTTPException(422,f'{dept}: 석사·박사연계 석사·박사·박사(연구장려금) 기본급을 모두 입력하세요.')
        out[dept]={}
        for track in RATE_TRACKS:
            amount=money(levels[track])
            if amount<=0: raise HTTPException(422,'기본급은 0원보다 커야 합니다.')
            out[dept][track]=amount
    return out


def latest_approved_policy(c):
    return c.execute("SELECT * FROM salary_policies WHERE status='APPROVED' ORDER BY start_month DESC,id DESC LIMIT 1").fetchone()


def validate_future_policy(c,effective_from,effective_to):
    floor=earliest_new_rate_month()
    if effective_from<floor:
        raise HTTPException(409,f'소급 기본급 변경은 금지됩니다. 새 기본급은 {floor} 이후부터 적용할 수 있습니다.')
    if effective_to is not None and effective_to<effective_from:
        raise HTTPException(422,'기본급 종료월은 시작월보다 이전일 수 없습니다.')
    previous=latest_approved_policy(c)
    if previous:
        if effective_from<=previous['start_month']:
            raise HTTPException(409,'이미 적용 중인 기본급 체계의 시작월 이전으로 새 규칙을 삽입할 수 없습니다.')
        if previous['end_month'] is not None and effective_from!=next_month(previous['end_month']):
            raise HTTPException(409,f'기본급 적용기간은 연속되어야 합니다. 다음 시작월은 {next_month(previous["end_month"])}입니다.')
    # A finite new rule also terminates the previous open-ended rule. Any future
    # approved/submitted month on or after the cutover might lose its old rate.
    blocked=c.execute("""SELECT month FROM month_versions WHERE status IN ('SUBMITTED','APPROVED')
                         AND month>=? ORDER BY month LIMIT 1""",
                      (effective_from,)).fetchone()
    if blocked:
        raise HTTPException(409,f'{blocked["month"]}에 이미 기준본으로 보관된 인건비가 있어 새 기본급 체계를 적용할 수 없습니다. 시작월을 조정하세요.')
    return previous


@app.get('/api/rate-policies')
def list_rate_policies(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        out=rows(c,'SELECT * FROM salary_policies ORDER BY start_month ASC,id ASC')
        for r in out:
            r['base_krw']=policy_grid(c,r['id'])
            ir=c.execute('SELECT base_krw FROM salary_policy_intern_rates WHERE policy_id=?',(r['id'],)).fetchone()
            r['intern_krw']=ir['base_krw'] if ir else INTERN_DEFAULT_KRW
    return out


@app.post('/api/rate-policies')
def apply_rate_policy(payload:dict,u=Depends(current_user)):
    if u['role']!='APPROVER':
        raise HTTPException(403,'기본급 체계는 교수님만 변경할 수 있습니다.')
    start=month_checked(payload.get('start_month'))
    end=month_checked(payload['end_month']) if payload.get('end_month') else None
    reason=required_text(payload.get('reason'),500,'변경 사유')
    grid=rate_grid_input(payload.get('base_krw'))
    intern=money(payload.get('intern_krw',INTERN_DEFAULT_KRW))
    if intern<=0:raise HTTPException(422,'인턴 기본급은 0원보다 커야 합니다.')
    with db(write=True) as c:
        prev=validate_future_policy(c,start,end)
        if prev and policy_grid(c,prev['id'])==grid and intern_rate_at(c,prev['start_month'])[0]==intern:
            raise HTTPException(409,'직전 기본급 체계와 동일합니다.')
        cur=c.execute("""INSERT INTO salary_policies(start_month,end_month,status,reason,created_by)
                         VALUES(?,?,'PENDING',?,?)""",(start,end,reason,u['id']))
        pid=cur.lastrowid
        for dept,levels in grid.items():
            for tr,amount in levels.items():
                if tr==NRF_TRACK:
                    c.execute('INSERT INTO salary_policy_nrf_rates(policy_id,department,base_krw) VALUES(?,?,?)',(pid,dept,amount))
                    continue
                c.execute('INSERT INTO salary_policy_rates(policy_id,department,track,base_krw) VALUES(?,?,?,?)',
                          (pid,dept,tr,amount))
        c.execute('INSERT INTO salary_policy_intern_rates(policy_id,base_krw) VALUES(?,?)',(pid,intern))
        if prev:
            cutoff=previous_month(start)
            if prev['end_month'] is None or prev['end_month']>cutoff:
                c.execute('UPDATE salary_policies SET end_month=? WHERE id=?',(cutoff,prev['id']))
        c.execute("UPDATE salary_policies SET status='APPROVED' WHERE id=?",(pid,))
        audit(c,u['id'],'rate_policy.applied',pid,{'from':start,'to':end,'rates':grid,'intern_krw':intern,'reason':reason})
    return {'id':pid,'status':'APPLIED','start_month':start,'end_month':end}


@app.post('/api/rate-policies/{pid}/decision')
def disabled_policy_decision(pid:int,payload:dict,u=Depends(current_user)):
    raise HTTPException(410,'기본급 변경은 교수님만 직접 적용합니다. 별도의 승인 대기 절차는 없습니다.')

@app.get('/api/rates')
def rates(month:str|None=None,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    m=month_checked(month) if month else max(START_MONTH,korea_current_month())
    with db() as c:
        policy=active_salary_policy(c,m)
        grid=policy_grid(c,policy['id']) if policy else {dept:{track:None for track in RATE_TRACKS} for dept in DEPTS}
        intern=intern_rate_at(c,m)[0]
    return {'start_operational_month':OPERATIONS_START_MONTH,'month':m,
            'effective_rate_reference':policy['start_month'] if policy else None,
            'rate_policy_id':policy['id'] if policy else None,
            'rate_end_month':policy['end_month'] if policy else None,
            'base_krw':grid,'intern_krw':intern,'role_krw':ROLE_RATES,'national_cap_krw':NATIONAL_LIMIT,
            'assumptions':['기본급 변경은 교수님이 등록한 시작월부터만 적용되며 이전 월은 소급 변경하지 않음',
            '입학 전 2개월 월 50만원 지원은 2027년 2월까지만 적용하고 2027년 3월부터 삭제',
            '박사연계 포기 소급 계산에는 각 과거 월에 실제 적용되던 기본급을 사용',
            '자문수당은 운영규칙 확정 전이므로 자동 계산에서 제외',
            'BK 장학금은 국가과제 참여율에서 제외하고 인건비 총 배분합계에는 포함',
            '과제 참여 시작/종료월은 월 단위로 전체 인센티브 지급 (일할 계산 미적용)',
            '실제 입금내역 자동 대조는 포함하지 않음']}



# v0.2.2: Annual salary view and per-project periodized allocation editing.
def annual_year(value:int):
    if not 2026<=value<=2100:
        raise HTTPException(422,'조회 연도는 2026~2100년이어야 합니다.')
    return value


def salary_parts(d,total):
    '''Itemize one month's decided salary: base, per-project role bonus, adjustments.
    Any remainder (e.g. imported legacy totals) is shown as one "기타" line so parts always sum to total.'''
    if total is None:return []
    d=d or {}
    parts=[]
    if d.get('base_krw'):parts.append({'label':'기본급'+(f" ({d['base_label']})" if d.get('base_label') else ''),
                                       'amount_krw':d['base_krw']})
    labels={'LEAD':'실무책임','PARTICIPANT':'실무참여'}
    for a in d.get('assignments') or []:
        role=a.get('role')
        if a.get('project_kind') in ('COMPANY','OTHER') and role in labels and d.get(f"{'lead' if role=='LEAD' else 'participant'}_bonus_krw"):
            parts.append({'label':f"{labels[role]} · {a.get('project_name','과제')}",'amount_krw':ROLE_RATES[role]})
    for x in d.get('adjustments') or []:
        if x.get('amount_krw'):parts.append({'label':f"조정 · {x.get('reason') or x.get('category')}",'amount_krw':x['amount_krw']})
    rest=total-sum(x['amount_krw'] for x in parts)
    if rest:parts.append({'label':'기타 (세부 자료 없음)','amount_krw':rest})
    return parts


def annual_salary_rows(c,year):
    # Only count the current version of each month, never superseded plans.
    versions={m:best_version(c,m) for m in (f'{year:04d}-{mo:02d}' for mo in range(1,13)) if m>=OPERATIONS_START_MONTH}
    funded=set()
    allocations={}
    for month,version in versions.items():
        if not version: continue
        for item in rows(c,'''SELECT pl.researcher_id,pl.source_id,s.kind,s.name,pl.amount_krw
                FROM plans pl JOIN sources s ON s.id=pl.source_id
                WHERE pl.version_id=? AND pl.amount_krw<>0 ORDER BY s.kind,s.id''',(version['id'],)):
            rid=item.pop('researcher_id')
            funded.add(rid)
            allocations.setdefault((rid,month),[]).append(item)
    persons=ordered_people(c,rows(c,'SELECT * FROM researchers ORDER BY id'))
    report=[]
    for r in persons:
        cells=[]
        for mo in range(1,13):
            m=f'{year:04d}-{mo:02d}'
            if m<OPERATIONS_START_MONTH:
                old=c.execute('SELECT amount_krw FROM historical_salary_imports WHERE researcher_id=? AND month=?',(r['id'],m)).fetchone()
                cells.append({'month':m,'amount_krw':old['amount_krw'] if old else None,'source':'IMPORTED' if old else 'UNAVAILABLE',
                              'parts':salary_parts(None,old['amount_krw'] if old else None)})
                continue
            v=versions[m]
            snap=None
            if v and v['status']!='DRAFT' and v['salary_snapshot']:
                try: snap=next((x for x in json.loads(v['salary_snapshot']) if x.get('researcher_id')==r['id']),None)
                except (TypeError,ValueError): pass
            if snap:
                cells.append({'month':m,'amount_krw':snap.get('salary_krw'),'source':'SNAPSHOT','parts':salary_parts(snap,snap.get('salary_krw'))})
            else:
                # Archival or soft deletion does not erase historical eligibility.
                old_r={**r,'archived':0,'deleted_at':None}
                try: d=salary_detail(c,old_r,m,v['id'] if v else None)
                except HTTPException as e:
                    d={'error':str(e.detail)}
                if d and d.get('error'):
                    cells.append({'month':m,'amount_krw':None,'source':'ERROR','error':d['error']})
                else:
                    cells.append({'month':m,'amount_krw':d['salary_krw'] if d else None,'source':'CALCULATED' if d else 'OUTSIDE',
                                  'parts':salary_parts(d,d['salary_krw'] if d else None)})
        for cell in cells:
            cell['allocations']=allocations.get((r['id'],cell['month']),[])
        # A cell with the numeric value 0 is a genuine monthly salary record;
        # it must never be mistaken for the absence of a record (None / "—").
        # A graduated researcher is omitted only when all 12 months are blank.
        # Keep calculation errors visible too, so data problems are not hidden.
        has_numeric_salary=any(isinstance(x['amount_krw'],(int,float))
                               and not isinstance(x['amount_krw'],bool) for x in cells)
        has_error=any(x['source']=='ERROR' for x in cells)
        grad=graduation_month_of(r)
        # Use the selected REPORT YEAR, not today's date. A February 2027
        # graduate must be absent from the fully blank 2028 report even when
        # someone browses 2028 from a computer still in calendar year 2026.
        graduated_by_report_year=bool(r.get('manual_graduated') or (grad and grad<=f'{year:04d}-12'))
        has_activity=r['id'] in funded or any(x['amount_krw'] for x in cells)
        if graduated_by_report_year and not (has_numeric_salary or has_error or has_activity):
            continue
        report.append({'researcher_id':r['id'],'name':r['name'],'degree':r['degree'],
            'has_numeric_salary':has_numeric_salary,'has_payroll_activity':has_activity,
            'graduation_month':graduation_month_of(r),'is_graduated_now':researcher_is_graduated(r),
            'archived':bool(r['archived']),
            'months':cells,'total_krw':sum(x['amount_krw'] for x in cells if x['amount_krw'] is not None)})
    sums=[sum(values) if (values:=[r['months'][i]['amount_krw'] for r in report if r['months'][i]['amount_krw'] is not None]) else None for i in range(12)]
    return {'year':year,'people':report,'monthly_totals_krw':sums,'grand_total_krw':sum(x or 0 for x in sums),
        'note':'기준월 이전 자료는 가져오기 완료분만 표시됩니다. 미등록/급여 대상 아님은 0원이 아닌 공란입니다.'}


@app.get('/api/annual-salary')
def annual_salary_api(year:int=2026,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    with db() as c:
        data=annual_salary_rows(c,year)
        data['current_month']=korea_current_month()
        return data


@app.post('/api/annual-salary/import-legacy')
async def import_legacy_salaries(file:UploadFile=File(...),u=Depends(current_user)):
    # Opt-in archive import: never replaces confirmed salary or payment evidence.
    allowed(u,'ADMIN')
    if not (file.filename or '').lower().endswith('.xlsx'):
        raise HTTPException(422,'결정인건비 계산기 XLSX 파일을 선택하세요.')
    data=await file.read(MAX_UPLOAD+1)
    if len(data)>MAX_UPLOAD:raise HTTPException(413,'파일 크기가 너무 큽니다.')
    try:
        wb=load_workbook(io.BytesIO(data),read_only=True,data_only=True)
        ws=next((ws for ws in wb.worksheets if '결정인건비_계산기' in ws.title),None)
        if not ws:raise ValueError('결정인건비_계산기 시트를 찾지 못했습니다.')
        months=[]
        for col in range(8,16):
            v=ws.cell(2,col).value
            if isinstance(v,(datetime,date)):
                month=v.strftime('%Y-%m')
            else:
                month=str(v)[:7]
            if month!=f'2026-{col-7:02d}':raise ValueError('2026년 1~8월의 열 순서가 다릅니다.')
            months.append(month)
        if ws.max_row>10000: raise ValueError('인원 행이 비정상적으로 많습니다.')
        # The workbook repeats the *same researcher names* in subsequent role/bonus
        # subtables. Only the FIRST salary table between row 2 and its 월합계 may be
        # imported. Reading the entire worksheet would overwrite salary with scores.
        salary_end=None
        for rownum in range(3,min(ws.max_row+1,300)):
            label=ws.cell(rownum,2).value
            if isinstance(label,str) and label.strip().replace(' ','') in ('월합계','총합계','합계'):
                salary_end=rownum
                break
        if salary_end is None:raise ValueError('기본 인건비 표의 월합계 행을 찾을 수 없습니다.')
        parsed=[]
        for rownum in range(3,salary_end):
            name=ws.cell(rownum,2).value
            if not name or not isinstance(name,str):continue
            vals=[]
            for col in range(8,16):
                v=ws.cell(rownum,col).value
                if v in (None,''):vals.append(None)
                elif isinstance(v,(float,int)) and not isinstance(v,bool) and v>=0 and round(v*10000)==v*10000:
                    vals.append(round(v*10000))
                else:raise ValueError(f'{rownum}행 {col}열의 결정인건비가 올바른 수치가 아닙니다: {v!r}')
            parsed.append((name.strip(),vals))
    except ValueError as e:
        raise HTTPException(422,f'기존 파일 파싱 오류: {e}')
    except HTTPException: raise
    except Exception:
        raise HTTPException(422,'기존 계산기 엑셀을 읽을 수 없습니다.')
    finally:
        if 'wb' in locals():wb.close()
    imported=0; unmatched=[]; collision=[]
    with db(write=True) as c:
        existing=rows(c,'SELECT id,name FROM researchers')
        for name,vals in parsed:
            matches=[r for r in existing if r['name']==name]
            if not matches:
                unmatched.append(name)
                continue
            if len(matches)>1:
                collision.append(name)
                continue
            for m,v in zip(months,vals):
                if v is None:continue
                c.execute('''INSERT INTO historical_salary_imports(researcher_id,month,amount_krw,origin,imported_by)
                    VALUES(?,?,?,?,?) ON CONFLICT(researcher_id,month) DO UPDATE
                    SET amount_krw=excluded.amount_krw,origin=excluded.origin,imported_by=excluded.imported_by,
                    imported_at=CURRENT_TIMESTAMP''',(matches[0]['id'],m,v,file.filename or 'historic.xlsx',u['id']))
                imported+=1
    return {'imported_cells':imported,'unmatched_researchers':unmatched,'duplicate_name_researchers':collision,
            'note':'2026년 1~8월 연간표만 갱신합니다. 프로그램의 실제 지급·결정인건비·승인 자료는 변경하지 않습니다.'}



# 2026-only transition: Jan-Aug salary & payments are locked legacy records.
# Do NOT invent per-month 2026 Jan-Aug entries or re-import old plan amounts.
def opening_settlement_2026(c, researcher_id):
    entry=c.execute('''SELECT shortfall_krw,note,edited_by,updated_at FROM opening_settlements_2026
        WHERE researcher_id=?''',(researcher_id,)).fetchone()
    return dict(entry) if entry else None


@app.post('/api/allocations/opening-2026')
def save_opening_settlement_2026(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    raise HTTPException(410,'2026년 1~8월 기록은 보존합니다. 2027년 인건비 설정 화면에서 2026년 최종 누적 차액을 입력하세요.')
    rid=p.get('researcher_id')
    if isinstance(rid,bool) or not isinstance(rid,int) or rid<1:
        raise HTTPException(422,'연구원을 선택해 주세요.')
    amount=money(p.get('shortfall_krw'),allow_negative=True)
    note=p.get('note','')
    if not isinstance(note,str) or len(note)>500:
        raise HTTPException(422,'메모는 500자 이하로 입력해 주세요.')
    with db(write=True) as c:
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        c.execute('''INSERT INTO opening_settlements_2026(researcher_id,shortfall_krw,note,edited_by,updated_at)
          VALUES(?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(researcher_id) DO UPDATE SET
          shortfall_krw=excluded.shortfall_krw,note=excluded.note,edited_by=excluded.edited_by,
          updated_at=CURRENT_TIMESTAMP''',(rid,amount,note.strip(),u['id']))
        # Store only aggregate carryforward; never generate synthetic monthly pay.
        audit(c,u['id'],'opening.2026',rid,{'shortfall_krw':amount,'note':note.strip()})
    return {'ok':True,'researcher_id':rid,'shortfall_krw':amount}


def allocation_active_source_ids(c, rid, year, source_ids, monthly):
    start=f'{year:04d}-01';end=f'{year:04d}-12'
    used={int(sid) for record in monthly for sid,val in record['plans'].items() if val>0}
    used.update(x['source_id'] for x in rows(c,'''SELECT DISTINCT source_id FROM payment_confirmations
                WHERE researcher_id=? AND month BETWEEN ? AND ? AND amount_krw>0''',(rid,start,end)))
    used.update(x['source_id'] for x in rows(c,'''SELECT DISTINCT source_id FROM registrations
                WHERE researcher_id=? AND month BETWEEN ? AND ? AND amount_krw>0''',(rid,start,end)))
    used.update(x['source_id'] for x in rows(c,'''SELECT DISTINCT s.id source_id
                FROM irim_current_monthly i JOIN sources s ON s.project_id=i.project_id
                WHERE i.researcher_id=? AND i.month BETWEEN ? AND ?
                  AND (i.paid_krw>0 OR i.scheduled_krw>0)''',(rid,start,end)))
    return [sid for sid in source_ids if sid in used]

@app.get('/api/allocations/annual')
def annual_allocations(year:int=2027,researcher_id:int=0,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    with db() as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(researcher_id,))
        sources=rows(c,'''SELECT s.*,p.start_date,p.end_date,p.sponsor,p.status
            FROM sources s LEFT JOIN projects p ON p.id=s.project_id
            WHERE p.deleted_at IS NULL OR s.project_id IS NULL ORDER BY CASE s.kind
            WHEN 'NATIONAL' THEN 0 WHEN 'COMPANY' THEN 1 WHEN 'OTHER' THEN 2
            WHEN 'INSTITUTION' THEN 3 ELSE 4 END,s.name''')
        annual=annual_salary_rows(c,year)
        salary=next((x['months'] for x in annual['people'] if x['researcher_id']==researcher_id),
                    [{'month':f'{year:04d}-{i:02d}','amount_krw':None,'source':'OUTSIDE'} for i in range(1,13)])
        monthly=[]
        source_map={s['id']:s for s in sources}
        opening=opening_settlement_2026(c,researcher_id) if year==2026 else None
        carry=one(c,'SELECT shortfall_krw,note,updated_at FROM carryforward_2026_final WHERE researcher_id=?',
                  (researcher_id,)) if year==2027 and c.execute('SELECT 1 FROM carryforward_2026_final WHERE researcher_id=?',(researcher_id,)).fetchone() else None
        # Jan-Aug 2026 is summarized only by the single audited opening balance.
        running=opening['shortfall_krw'] if opening else (carry['shortfall_krw'] if carry else (None if year in (2026,2027) else 0))
        total_salary=0;total_plan=0
        first_applicable_month=9 if year==2026 else 1
        refunds=completed_refund_totals(c,f'{year:04d}-01',f'{year:04d}-12')
        for i in range(1,13):
            m=f'{year:04d}-{i:02d}'
            v=best_version(c,m) if m>=START_MONTH else None
            plan=rows(c,'SELECT source_id,amount_krw FROM plans WHERE researcher_id=? AND version_id=?',(researcher_id,v['id'] if v else -1))
            gross_sums=sum(x['amount_krw'] for x in plan)
            returned=refunds.get((researcher_id,m),0)
            sums=gross_sums-returned
            national=sum(x['amount_krw'] for x in plan if source_map.get(x['source_id'],{}).get('kind')=='NATIONAL')
            original=salary[i-1]['amount_krw']
            paid={x['source_id'] for x in rows(c,'SELECT source_id FROM payment_confirmations WHERE researcher_id=? AND month=?',(researcher_id,m))}
            paid.update(x['source_id'] for x in rows(c,'''SELECT s.id source_id FROM irim_current_monthly i JOIN sources s ON s.project_id=i.project_id
                WHERE i.researcher_id=? AND i.month=? AND i.paid_krw>0''',(researcher_id,m)))
            # Old 2026 Jan-Aug figures are historical evidence, NOT current-year
            # funding plans. Including them again would double-count the opening balance.
            applicable=i>=first_applicable_month
            if applicable:
                total_salary+=original or 0
                total_plan+=sums
                if running is not None:
                    running+=sums-(original or 0)
            monthly.append({'month':m,'salary_krw':original,'plan_total_krw':sums,'gross_plan_total_krw':gross_sums,'refund_completed_krw':returned,
                'difference_krw':sums-original if original is not None and applicable else None,
                'shortfall_krw':sums-(original or 0) if applicable else None,
                'running_shortfall_krw':running if applicable else None,
                'is_legacy_period':not applicable,
                'national_krw':national,'national_limit_krw':NATIONAL_LIMIT.get(effective_track(c,researcher_id,m),0) if m>=START_MONTH else None,
                'revision':v['edit_revision'] if v and v['status']=='DRAFT' else 0,
                'version_status':v['status'] if v else None,
                'plans':{str(x['source_id']):x['amount_krw'] for x in plan},
                'paid_source_ids':sorted(paid)})
        included_ids=allocation_active_source_ids(c,researcher_id,year,[s['id'] for s in sources],monthly)
        effective_shortfall=total_plan-total_salary+(opening['shortfall_krw'] if opening else (carry['shortfall_krw'] if carry else 0))
        summary={'legacy_shortfall_krw':opening['shortfall_krw'] if opening else None,
          'legacy_note':opening['note'] if opening else '',
          'opening_recorded':opening is not None if year==2026 else False,
          'target_from_program_krw':total_salary,
          'plan_from_program_krw':total_plan,
          'remaining_shortfall_krw':effective_shortfall if (year not in (2026,2027) or opening or carry) else None,
          'carryforward_2026_krw':carry['shortfall_krw'] if carry else None,
          'carryforward_2026_note':carry['note'] if carry else '',
          'carryforward_2026_recorded':bool(carry),
          'balance_from_month':first_applicable_month,
          'sign_convention':'양수=초과·음수=부족 (2026년은 실제 지급 차액, 2027년 이후는 지급 편성 기준)',
          'is_2026_transition':year==2026}
        return {'year':year,'researcher_id':researcher_id,'researcher_name':r['name'],
           'sources':sources,'display_sources':[s for s in sources if s['id'] in included_ids],
           'months':monthly,'summary':summary}


@app.post('/api/allocations/range')
def save_allocation_range(p:dict,u=Depends(current_user)):
    # Atomic month-range writes for one funding source.
    allowed(u,'ADMIN')
    year=annual_year(p.get('year')) if isinstance(p.get('year'),int) else annual_year(0)
    rid=int(p.get('researcher_id') or 0)
    sid=int(p.get('source_id') or 0)
    a=p.get('start_month');z=p.get('end_month')
    if not isinstance(a,int) or not isinstance(z,int) or not (1<=a<=z<=12):
        raise HTTPException(422,'1~12월 범위의 시작월·종료월을 선택해 주세요.')
    if p.get('amount_krw') is not None:money(p['amount_krw'])
    amount=p.get('amount_krw')
    expected=p.get('expected_revisions')
    if not isinstance(expected,dict):raise HTTPException(422,'수정 충돌 검사를 위해 월별 버전 정보가 필요합니다.')
    months=[f'{year:04d}-{mo:02d}' for mo in range(a,z+1)]
    for m in months:operational_month(m)
    with db(write=True) as c:
        r=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        src=one(c,'''SELECT s.*,p.deleted_at,p.start_date,p.end_date FROM sources s
                       LEFT JOIN projects p ON p.id=s.project_id WHERE s.id=?''',(sid,))
        if src['deleted_at']:
            raise HTTPException(409,'삭제된 과제의 지급계획은 수정할 수 없습니다.')
        # Validate all months BEFORE making any changes. The surrounding transaction is atomic.
        before_amounts={}
        for m in months:
            if not can_allocate(c,r,m):raise HTTPException(422,f'{m}: 급여 관리 대상 기간이 아닙니다.')
            if src['project_id'] and not (src['start_date'][:7]<=m<=src['end_date'][:7]):
                raise HTTPException(422,f'{m}: 과제 수행기간 밖입니다. 과제기간을 먼저 확인하세요.')
            v=best_version(c,m)
            rev=v['edit_revision'] if v and v['status']=='DRAFT' else 0
            if expected.get(m) != rev:
                raise HTTPException(409,f'{m}: 다른 사용자가 수정했습니다. 새로고침 후 다시 시도하세요.')
            prev=c.execute('SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',
                           (v['id'] if v else -1,rid,sid)).fetchone()
            before_amounts[m]=prev['amount_krw'] if prev else None
            checked=c.execute('SELECT COALESCE(SUM(amount_krw),0) FROM payment_confirmations WHERE month=? AND researcher_id=? AND source_id=?',(m,rid,sid)).fetchone()[0]
            irim=c.execute('''SELECT i.paid_krw,i.scheduled_krw FROM irim_current_monthly i JOIN sources s ON s.project_id=i.project_id
                      WHERE s.id=? AND i.researcher_id=? AND i.month=? AND i.paid_krw>0''',(sid,rid,m)).fetchone()
            if checked or irim:
                if prev and (amount is None or amount != prev['amount_krw']):
                    raise HTTPException(409,f'{m}: 지급 확인 기록이 있는 월의 편성금액은 보존됩니다.')
                if not prev:
                    official=irim['scheduled_krw'] if irim and irim['scheduled_krw'] is not None else (irim['paid_krw'] if irim else checked)
                    if amount!=official:raise HTTPException(409,f'{m}: 지급 확인액과 다른 최초 편성은 불가합니다.')
            # Compute projected cumulative national funds across every national project.
            if src['kind']=='NATIONAL' and amount is not None:
                already=c.execute('''SELECT COALESCE(SUM(pl.amount_krw),0) FROM plans pl
                         JOIN sources s ON s.id=pl.source_id WHERE pl.version_id=? AND pl.researcher_id=?
                         AND s.kind='NATIONAL' AND pl.source_id<>?''',(v['id'] if v else -1,rid,sid)).fetchone()[0]
                cap=NATIONAL_LIMIT.get(effective_track(c,rid,m),0)
                if cap and already+amount>cap:
                    raise HTTPException(422,f'{m}: 국가과제 참여율 100% 초과 ({already+amount:,}원 / 기준 {cap:,}원).')
        for m in months:
            v=draft_version(c,m,u['id'])
            if amount is None:
                c.execute('DELETE FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',(v['id'],rid,sid))
            else:
                c.execute('''INSERT INTO plans(version_id,researcher_id,source_id,amount_krw)
                    VALUES(?,?,?,?) ON CONFLICT(version_id,researcher_id,source_id)
                    DO UPDATE SET amount_krw=excluded.amount_krw''',(v['id'],rid,sid,amount))
            c.execute('UPDATE month_versions SET edit_revision=edit_revision+1 WHERE id=?',(v['id'],))
        audit(c,u['id'],'allocation.range',f'{rid}/{sid}',{'months':months,'researcher_id':rid,'source_id':sid,'amount_krw':amount,'before_amounts':before_amounts})
    return {'ok':True,'months':months,'amount_krw':amount}


def project_allocation_report(c, pid: int, year: int):
    """One project's working plans plus latest iRIMS records, with separate totals.

    None means no source data; 0 means an explicitly recorded zero.  Months
    outside the project life span are not reported as plans or payments.
    """
    project=one(c,'SELECT * FROM projects WHERE id=?',(pid,))
    if project['deleted_at']:
        raise HTTPException(404,'삭제된 과제입니다.')
    source=one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))
    periods=[f'{year:04d}-{i:02d}' for i in range(1,13)]
    start,end=(project[key][:7] if project[key] else None for key in ('start_date','end_date'))
    rid_rows={}
    for person in rows(c,'SELECT id,name FROM researchers ORDER BY id'):
        rid_rows[person['id']]={'researcher_id':person['id'],'name':person['name'],
          'months':[{'month':m,'program_plan_krw':None,'irim_scheduled_krw':None,
                     'irim_paid_krw':None} for m in periods]}
    for idx,month in enumerate(periods):
        if not (start and end and start<=month<=end):continue
        version=best_version(c,month) if month>=START_MONTH else None
        if version:
            plans=rows(c,'SELECT researcher_id,amount_krw FROM plans WHERE version_id=? AND source_id=?',
                         (version['id'],source['id']))
            for r in plans:
                if r['researcher_id'] in rid_rows:
                    rid_rows[r['researcher_id']]['months'][idx]['program_plan_krw']=r['amount_krw']
    export_rows=rows(c,"""SELECT researcher_id,month,scheduled_krw,paid_krw
        FROM irim_current_monthly WHERE project_id=? AND substr(month,1,4)=?
        AND month BETWEEN ? AND ? ORDER BY researcher_id,month""",(pid,str(year),start,end))
    for r in export_rows:
        person=rid_rows.get(r['researcher_id'])
        if person:
            cell=person['months'][int(r['month'][5:7])-1]
            cell['irim_scheduled_krw']=r['scheduled_krw']
            cell['irim_paid_krw']=r['paid_krw']
    for (rid,month),amount in completed_refund_totals(c,periods[0],periods[-1],source['id']).items():
        rid_rows[rid]['months'][int(month[5:7])-1]['refund_completed_krw']=amount
    keys=('program_plan_krw','irim_scheduled_krw','irim_paid_krw')
    for person in rid_rows.values():
        for month_record in person['months']:
            amount=month_record['program_plan_krw']
            returned=month_record.get('refund_completed_krw',0)
            month_record['refund_completed_krw']=returned
            month_record['net_program_plan_krw']=(amount or 0)-returned if amount is not None or returned else None
    def agg(vals):
        present=[v for v in vals if v is not None]
        return sum(present) if present else None
    def compare(rows_for_one):
        comparable=[m for m in rows_for_one if m['comparison_status'] in ('MATCH','DIFFERENT')]
        return {
            # Sum only months with BOTH amounts. Never treat missing as 0.
            'difference_krw':agg([m['comparison_difference_krw'] for m in comparable]),
            'compared_months':len(comparable),
            'matched_months':sum(m['comparison_status']=='MATCH' for m in comparable),
            'mismatched_months':sum(m['comparison_status']=='DIFFERENT' for m in comparable),
            'incomplete_months':sum(m['comparison_status'] in ('PROGRAM_MISSING','IRIM_MISSING') for m in rows_for_one),
        }
    persons=[]
    for person in rid_rows.values():
        if not any(any(row[k] is not None for k in keys) for row in person['months']):continue
        for row in person['months']:
            program,scheduled=row['program_plan_krw'],row['irim_scheduled_krw']
            if program is not None and scheduled is not None:
                row['comparison_difference_krw']=scheduled-program
                row['comparison_status']='MATCH' if scheduled==program else 'DIFFERENT'
            elif program is not None:
                row['comparison_difference_krw']=None
                row['comparison_status']='IRIM_MISSING'
            elif scheduled is not None:
                row['comparison_difference_krw']=None
                row['comparison_status']='PROGRAM_MISSING'
            else:
                row['comparison_difference_krw']=None
                row['comparison_status']='NO_DATA'
        person['totals']={k:agg([m[k] for m in person['months']]) for k in keys}
        person['totals']['refund_completed_krw']=sum(m['refund_completed_krw'] for m in person['months'])
        person['totals']['net_program_plan_krw']=agg([m['net_program_plan_krw'] for m in person['months']])
        person['comparison']=compare(person['months'])
        persons.append(person)
    totals={k:agg([p['totals'][k] for p in persons]) for k in keys}
    totals['refund_completed_krw']=sum(p['totals']['refund_completed_krw'] for p in persons)
    totals['net_program_plan_krw']=agg([p['totals']['net_program_plan_krw'] for p in persons])
    all_comparisons=[m for p in persons for m in p['months']]
    comparison=compare(all_comparisons)
    monthly=[]
    for idx,month in enumerate(periods):
        detail=[p['months'][idx] for p in persons]
        monthly.append({'month':month, **{k:agg([p['months'][idx][k] for p in persons]) for k in keys},
            'comparison':compare(detail),
            'refund_completed_krw':sum(p['months'][idx].get('refund_completed_krw',0) for p in persons),
            'net_program_plan_krw':agg([p['months'][idx].get('net_program_plan_krw') for p in persons])})
    return {'project':dict(project),'year':year,'people':ordered_people(c,persons),'totals':totals,'monthly':monthly,
        'comparison':comparison,'source_id':source['id'],'note':
        '프로그램 지급편성액과 iRIMS 지급예정액·지급기록은 서로 다른 자료입니다. '
        'iRIMS 지급기록은 은행 입금 증빙이 아닙니다. 미등록 월은 공란으로 표시합니다. '
        '비교 차액은 iRIMS 지급예정액에서 프로그램 지급편성액을 뺀 금액이며, 둘 다 등록된 월만 합산합니다.'}


@app.get('/api/projects/{pid}/allocation-summary')
def project_allocation_summary(pid:int,year:int=2027,u=Depends(current_user)):
    # Project clerks see their scoped iRIMS workbook ONLY, never internal plans.
    allowed(u,'ADMIN')
    year=annual_year(year)
    with db() as c:
        project_access(c,u,pid)
        return project_allocation_report(c,pid,year)


@app.get('/api/exports/allocations/project/{pid}/{year}')
def export_project_allocation(pid:int,year:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    with db() as c:
        proj=one(c,'SELECT * FROM projects WHERE id=?',(pid,))
        project_access(c,u,pid)
        source=one(c,'SELECT * FROM sources WHERE project_id=?',(pid,))
        people=ordered_people(c,rows(c,'SELECT * FROM researchers ORDER BY name'))
        # Plans are internal working documents; no draft plan visibility for project staff.
        months=[f'{year:04d}-{i:02d}' for i in range(1,13)]
        records={}
        for i,m in enumerate(months):
            v=best_version(c,m) if m>=START_MONTH else None
            # No professor approval gate exists. Authorized project staff may receive the
            # working allocation ONLY for the one project they are assigned to.
            # Export never contains other projects or researcher-wide salary amounts.
            if v:
                for x in rows(c,'SELECT researcher_id,amount_krw FROM plans WHERE version_id=? AND source_id=?',(v['id'],source['id'])):
                    records.setdefault(x['researcher_id'],[None]*12)[i]=x['amount_krw']
    w=Workbook();ws=w.active;ws.title='연구원별 월별 지급계획'
    ws.append([f'{proj["name"]} / {year}년 지급 편성현황'])
    ws.append([f'수행기관: {proj["sponsor"]} | 구분: {proj["kind"]} | 출력 기준: 프로그램 지급계획 (실제 입금 증빙 아님)'])
    ws.append(['연구원']+[f'{i}월' for i in range(1,13)]+['연간합계(원)'])
    by_id={r['id']:r['name'] for r in people}
    positions={rid:i for i,rid in enumerate(by_id)}
    for rid in sorted(records,key=lambda k:positions.get(k,len(positions))):
        rowno=ws.max_row+1
        vals=records[rid]
        ws.append([by_id.get(rid,f'ID {rid}')]+vals+[f'=SUM(B{rowno}:M{rowno})'])
    footer=ws.max_row+1
    ws.cell(footer,1,'월별 합계')
    for i in range(2,15):
        letter=__import__('openpyxl').utils.get_column_letter(i)
        ws.cell(footer,i,f'=SUM({letter}4:{letter}{footer-1})')
    ws.freeze_panes='B4';ws.column_dimensions['A'].width=21
    for col in range(2,15):ws.column_dimensions[__import__('openpyxl').utils.get_column_letter(col)].width=18
    for r in list(ws[3])+list(ws[footer]):
        r.fill=PatternFill('solid',fgColor='23455A');r.font=Font(bold=True,color='FFFFFF')
    for row in ws.iter_rows(min_row=4,max_row=footer,max_col=14):
        for cell in row[1:]:cell.number_format='#,##0;[Red](#,##0);-'
    ranges=w.create_sheet('동일금액 편성기간')
    ranges.append(['연구원','시작월','종료월','월 편성액(원)','개월 수','편성합계(원)'])
    for rid,values in records.items():
        i=0
        while i<12:
            if values[i] is None:i+=1;continue
            j=i
            while j+1<12 and values[j+1]==values[i]:j+=1
            no=ranges.max_row+1
            ranges.append([by_id.get(rid,f'ID {rid}'),months[i],months[j],values[i],j-i+1,f'=D{no}*E{no}'])
            i=j+1
    ranges.freeze_panes='B2'
    for col,width in [('A',23),('B',17),('C',17),('D',21),('E',14),('F',23)]:ranges.column_dimensions[col].width=width
    for cell in ranges[1]:cell.fill=PatternFill('solid',fgColor='23455A');cell.font=Font(color='FFFFFF',bold=True)
    with db() as c:
        report=project_allocation_report(c,pid,year)
    refund_sheet=w.create_sheet('환수 완료 반영')
    refund_sheet.append(['연구원','월','기존 프로그램 편성액(원)','실제 환수 완료액(원)','환수 반영 순편성액(원)'])
    for person in report['people']:
        for month in person['months']:
            if month['program_plan_krw'] is not None or month.get('refund_completed_krw'):
                refund_sheet.append([person['name'],month['month'],month['program_plan_krw'],
                    month['refund_completed_krw'],month['net_program_plan_krw']])
    refund_sheet.append(['전체 합계','',report['totals']['program_plan_krw'],
        report['totals']['refund_completed_krw'],report['totals']['net_program_plan_krw']])
    refund_sheet.freeze_panes='C2';refund_sheet.auto_filter.ref=f'A1:E{max(1,refund_sheet.max_row)}'
    for col,width in [('A',23),('B',17),('C',29),('D',27),('E',29)]:
        refund_sheet.column_dimensions[col].width=width
    for header in refund_sheet[1]:
        header.fill=PatternFill('solid',fgColor='23455A')
        header.font=Font(bold=True,color='FFFFFF')
    for line in refund_sheet.iter_rows(min_row=2,min_col=3):
        for cell in line:cell.number_format='#,##0;[Red](#,##0);0'
    out=io.BytesIO();w.save(out);out.seek(0)
    return StreamingResponse(out,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
               headers={'Content-Disposition':f'attachment; filename="project_{pid}_allocations_{year}.xlsx"','Cache-Control':'no-store'})


@app.get('/api/exports/allocations/researcher/{rid}/{year}')
def export_researcher_allocations(rid:int,year:int,u=Depends(current_user)):
    '''Every funded project/source for ONE researcher in the selected calendar year.
    Do not expose researcher-wide records to a project-scoped user.
    '''
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    with db() as c:
        person=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
        sources=rows(c,'''SELECT s.id,s.name,s.kind,s.project_id,COALESCE(p.sponsor,'') sponsor
            FROM sources s LEFT JOIN projects p ON p.id=s.project_id
            ORDER BY CASE s.kind WHEN 'NATIONAL' THEN 0 WHEN 'COMPANY' THEN 1 WHEN 'OTHER' THEN 2
            WHEN 'INSTITUTION' THEN 3 ELSE 4 END,s.name,s.id''')
        values={s['id']:[None]*12 for s in sources}
        for i in range(12):
            m=f'{year:04d}-{i+1:02d}'
            v=best_version(c,m) if m>=START_MONTH else None
            if not v:continue
            for x in rows(c,'SELECT source_id,amount_krw FROM plans WHERE researcher_id=? AND version_id=?',(rid,v['id'])):
                if x['source_id'] in values:values[x['source_id']][i]=x['amount_krw']
        # Only sources with a POSITIVE amount are included. 0 and missing aren't "paid by".
        used=[s for s in sources if any((v or 0)>0 for v in values[s['id']])]
        annual=annual_salary_rows(c,year)
        salary=next((p['months'] for p in annual['people'] if p['researcher_id']==rid),
                    [{'month':f'{year:04d}-{i:02d}','amount_krw':None,'source':'OUTSIDE'} for i in range(1,13)])
    book=Workbook();sheet=book.active;sheet.title='재원별 월별 지급계획'
    sheet.append([f'{year}년 {person["name"]} 연구원 · 전체 과제 및 재원 지급 편성'])
    sheet.append(['프로그램 편성 계획이며 실제 계좌 입금 내역을 의미하지 않습니다. 금액 단위: 원'])
    sheet.append(['구분','과제 / 재원','수행기관']+[f'{i}월' for i in range(1,13)]+['연간합계'])
    from openpyxl.utils import get_column_letter
    for s in used:
        rowno=sheet.max_row+1
        sheet.append([KIND_LABELS.get(s['kind'],s['kind']),
            s['name'],s['sponsor']]+values[s['id']]+[f'=SUM(D{rowno}:O{rowno})'])
    footer=sheet.max_row+1
    sheet.cell(footer,2,'월별 합계')
    for col in range(4,17):
        letter=get_column_letter(col)
        sheet.cell(footer,col,f'=SUM({letter}4:{letter}{footer-1})' if used else '=0')
    target_row=footer+1
    sheet.cell(target_row,2,'결정인건비')
    for idx,cell in enumerate(salary):
        if cell['amount_krw'] is not None:sheet.cell(target_row,idx+4,cell['amount_krw'])
    sheet.cell(target_row,16,f'=SUM(D{target_row}:O{target_row})')
    sheet.freeze_panes='D4';sheet.auto_filter.ref=f'A3:P{max(3,footer-1)}'
    for letter,width in [('A',18),('B',36),('C',22)]:sheet.column_dimensions[letter].width=width
    for col in range(4,17):sheet.column_dimensions[get_column_letter(col)].width=16
    for line in (3,footer,target_row):
        for cell in sheet[line]:
            cell.fill=PatternFill('solid',fgColor=('24465B' if line!=target_row else 'E7EFF4'))
            cell.font=Font(bold=True,color=('FFFFFF' if line!=target_row else '24465B'))
            cell.alignment=Alignment(vertical='center',wrap_text=True)
    for row in sheet.iter_rows(min_row=4,max_row=target_row,min_col=4,max_col=16):
        for cell in row:cell.number_format='#,##0;[Red](#,##0);-'
    ranges=book.create_sheet('동일금액 지급기간')
    ranges.append(['구분','과제 / 재원','시작월','종료월','월 편성금액 (원)','개월 수','기간 합계 (원)'])
    for s in used:
        vals=values[s['id']]
        i=0
        while i<12:
            if vals[i] is None or vals[i]<=0:i+=1;continue
            j=i
            while j+1<12 and vals[j+1]==vals[i]:j+=1
            rn=ranges.max_row+1
            ranges.append([s['kind'],s['name'],f'{year}-{i+1:02d}',f'{year}-{j+1:02d}',vals[i],j-i+1,f'=E{rn}*F{rn}'])
            i=j+1
    for col,width in [('A',21),('B',36),('C',17),('D',17),('E',23),('F',16),('G',23)]:ranges.column_dimensions[col].width=width
    ranges.freeze_panes='C2'
    for cell in ranges[1]:cell.fill=PatternFill('solid',fgColor='24465B');cell.font=Font(bold=True,color='FFFFFF')
    for row in ranges.iter_rows(min_row=2,min_col=5,max_col=7):
        for cell in (row[0],row[2]):cell.number_format='#,##0;[Red](#,##0);-'
    if year==2026:
        with db() as c:
            opening=opening_settlement_2026(c,rid)
        check=book.create_sheet('2026 이월정산')
        check.append(['2026년 1~8월 누적 차액 및 9~12월 편성 현황'])
        check.append(['기준','금액(원)'])
        check.append(['2026년 1~8월 실제 지급액 - 결정인건비',opening['shortfall_krw'] if opening else None])
        check.append(['2026년 9~12월 결정인건비',f"=SUM('재원별 월별 지급계획'!L{target_row}:O{target_row})"])
        check.append(['2026년 9~12월 지급 편성액',f"=SUM('재원별 월별 지급계획'!L{footer}:O{footer})"])
        check.append(['연말 잔여 초과(+) / 부족(-)', '=B3+B5-B4' if opening else None])
        check.append(['주의','이월 차액 미입력' if not opening else '원래 결정인건비와 실제 지급액을 정산한 누적 차액'])
        check.append(['부호 규칙','양수는 초과 수령 또는 편성, 음수는 미수령 또는 편성 부족'])
        check.append(['내역','2026년 1~8월은 이미 지급이 끝난 기간으로 월별 가상 금액을 만들지 않습니다.'])
        for col,width in [('A',50),('B',85)]:check.column_dimensions[col].width=width
        for cell in check[2]:cell.fill=PatternFill('solid',fgColor='24465B');cell.font=Font(bold=True,color='FFFFFF')
        for row in check.iter_rows(min_row=3,max_row=6,min_col=2,max_col=2):row[0].number_format='#,##0;-#,##0;0'
        for address in ('B3','B6'):
            check.conditional_formatting.add(address,CellIsRule(operator='greaterThan',formula=['0'],font=Font(color='B4374A',bold=True)))
            check.conditional_formatting.add(address,CellIsRule(operator='lessThan',formula=['0'],font=Font(color='167C55',bold=True)))
        check.freeze_panes='B3'
    if year==2027:
        with db() as c:
            carry_row=c.execute('SELECT shortfall_krw,note FROM carryforward_2026_final WHERE researcher_id=?',(rid,)).fetchone()
        carry_sheet=book.create_sheet('2026 누적차액 이월')
        carry_sheet.append(['2026년 최종 누적 부족·초과액 → 2027년 이월'])
        carry_sheet.append(['항목','금액 (원)'])
        carry_sheet.append(['2026년 최종 누적 차액',carry_row['shortfall_krw'] if carry_row else None])
        carry_sheet.append(['2027년 결정인건비 합계',f"='재원별 월별 지급계획'!P{target_row}"])
        carry_sheet.append(['2027년 지급 편성합계',f"='재원별 월별 지급계획'!P{footer}"])
        carry_sheet.append(['2027년 잔여 초과(+)·부족(-)', '=B3+B5-B4' if carry_row else None])
        carry_sheet.append(['입력 근거',carry_row['note'] if carry_row else '2026년 누적 차액 미입력'])
        carry_sheet.append(['주의','기존 2026년 1~8월 금액을 그대로 이월하지 마세요. 1~12월 최종 정산액만 등록합니다.'])
        carry_sheet.column_dimensions['A'].width=45
        carry_sheet.column_dimensions['B'].width=83
        for cell in carry_sheet[2]:
            cell.fill=PatternFill('solid',fgColor='24465B');cell.font=Font(bold=True,color='FFFFFF')
        for rownum in (3,4,5,6):carry_sheet.cell(rownum,2).number_format='#,##0;-#,##0;0'
        for address in ('B3','B6'):
            carry_sheet.conditional_formatting.add(address,CellIsRule(operator='greaterThan',formula=['0'],font=Font(color='B4374A',bold=True)))
            carry_sheet.conditional_formatting.add(address,CellIsRule(operator='lessThan',formula=['0'],font=Font(color='167C55',bold=True)))
        carry_sheet.freeze_panes='B3'
    out=io.BytesIO();book.save(out);out.seek(0)
    return StreamingResponse(out,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':f'attachment; filename="researcher_{rid}_allocations_{year}.xlsx"',
                 'Cache-Control':'no-store'})


@app.get('/api/exports/allocations/all/{year}')
def export_all_allocations(year:int,u=Depends(current_user)):
    '''Every researcher's per-source monthly allocation in one sheet, grouped by researcher.'''
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    from openpyxl.utils import get_column_letter
    with db() as c:
        sources={s['id']:s for s in rows(c,'''SELECT s.id,s.name,s.kind,COALESCE(p.sponsor,'') sponsor
            FROM sources s LEFT JOIN projects p ON p.id=s.project_id''')}
        order={'NATIONAL':0,'COMPANY':1,'OTHER':2,'INSTITUTION':3,'BK':4,'STIPEND':5}
        values={}  # (rid,sid) -> 12 monthly amounts
        for i in range(12):
            m=f'{year:04d}-{i+1:02d}'
            v=best_version(c,m) if m>=START_MONTH else None
            if not v:continue
            for x in rows(c,'SELECT researcher_id,source_id,amount_krw FROM plans WHERE version_id=?',(v['id'],)):
                values.setdefault((x['researcher_id'],x['source_id']),[None]*12)[i]=x['amount_krw']
        people=ordered_people(c,rows(c,'SELECT id,name FROM researchers WHERE deleted_at IS NULL ORDER BY name'))
    book=Workbook();sheet=book.active;sheet.title=f'{year} 전체 지급편성'
    sheet.append([f'{year}년 연구실 전체 연구원 · 과제/재원별 지급 편성 (기본급 제외)'])
    sheet.append(['프로그램 편성 계획이며 실제 계좌 입금 내역을 의미하지 않습니다. 금액 단위: 원'])
    sheet.append(['연구원','구분','과제 / 재원','수행기관']+[f'{i}월' for i in range(1,13)]+['연간합계'])
    header=PatternFill('solid',fgColor='24465B')
    for cell in sheet[3]:cell.fill=header;cell.font=Font(bold=True,color='FFFFFF')
    for person in people:
        # Only sources with a positive amount; a person whose whole year is 0/unset is left out.
        used=sorted((sid for (rid,sid),vals in values.items() if rid==person['id'] and any((v or 0)>0 for v in vals)),
                    key=lambda sid:(order.get(sources[sid]['kind'],9),sources[sid]['name']))
        if not used:continue
        if sheet.max_row>3:sheet.append([])  # one blank row between researchers
        for sid in used:
            s=sources[sid]
            sheet.append([person['name'],KIND_LABELS.get(s['kind'],s['kind']),s['name'],s['sponsor']]+values[(person['id'],sid)])
            rn=sheet.max_row
            sheet.cell(rn,17,f'=SUM(E{rn}:P{rn})')
            for cell in sheet[rn][4:17]:cell.number_format='#,##0;[Red]-#,##0;-'
    sheet.freeze_panes='E4'
    for letter,width in [('A',14),('B',16),('C',34),('D',20)]:sheet.column_dimensions[letter].width=width
    for col in range(5,18):sheet.column_dimensions[get_column_letter(col)].width=13
    out=io.BytesIO();book.save(out);out.seek(0)
    return StreamingResponse(out,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':f'attachment; filename="all_allocations_{year}.xlsx"','Cache-Control':'no-store'})


@app.get('/api/exports/annual-salary/{year}')
def export_annual_salary(year:int,hide_expired:bool=False,hide_manual_graduated:bool=False,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        data=annual_salary_rows(c,annual_year(year))
    current=korea_current_month()
    data['people']=[r for r in data['people'] if payroll_person_visible(r,current,hide_expired,hide_manual_graduated)]
    w=Workbook();ws=w.active;ws.title=f'{year}년 결정인건비'
    ws.append([f'{year}년 결정인건비 (단위: 만원)'])
    ws.append(['연구원']+[f'{year}.{i:02d}' for i in range(1,13)]+['총합'])
    for person in data['people']:
        rowno=ws.max_row+1
        # Individual archived salaries stay visible and blank remains distinguishable from zero.
        ws.append([person['name']]+[None if c['amount_krw'] is None else c['amount_krw']/10000 for c in person['months']]+[f'=SUM(B{rowno}:M{rowno})'])
    footer=ws.max_row+1
    ws.cell(footer,1,'월합계')
    from openpyxl.utils import get_column_letter
    for col in range(2,15):
        letter=get_column_letter(col)
        ws.cell(footer,col,f'=SUM({letter}3:{letter}{footer-1})' if footer>3 else 0)
    ws.column_dimensions['A'].width=22
    for col in range(2,15):ws.column_dimensions[get_column_letter(col)].width=14
    ws.freeze_panes='B3'
    for rownum in (2,footer):
        for cell in ws[rownum]:cell.fill=PatternFill('solid',fgColor='24485D');cell.font=Font(color='FFFFFF',bold=True)
    for row in ws.iter_rows(min_row=3,max_row=footer,max_col=14):
        for cell in row[1:]:cell.number_format='#,##0.##;[Red](#,##0.##);0'  # Zero must display as 0, not as an empty/dash cell
    result=io.BytesIO();w.save(result);result.seek(0)
    return StreamingResponse(result,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
          headers={'Content-Disposition':f'attachment; filename="annual_salary_{year}.xlsx"','Cache-Control':'no-store'})


# --- v0.3.1 primary requests and private, per-user notices ------------------
@app.get('/api/payroll-review-requests')
def payroll_review_requests(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        return rows(c,'''SELECT q.*,u.display_name author_name,
               rev.display_name reviewer_name,r.name researcher_name,p.name project_name
          FROM payroll_change_proposals q JOIN users u ON u.id=q.created_by
          LEFT JOIN users rev ON rev.id=q.reviewer_id
          LEFT JOIN researchers r ON r.id=q.researcher_id
          LEFT JOIN projects p ON p.id=q.project_id
          ORDER BY CASE WHEN q.status='PENDING' THEN 0 ELSE 1 END,q.id DESC''')

@app.get('/api/payroll-audit')
def payroll_audit(limit:int=120,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    limit=max(1,min(limit,300))
    # Historical reference only; no professor approval controls on these entries.
    include=('plan.','allocation.','salary.','adjustment.','refund.','repayment.','semester.',
             'payment.','registration.','irim.','track.','rate_policy.','opening.','month.snapshot',
             'project.','assignment.','researcher.','request.','review.')
    out=[]
    with db() as c:
        data=rows(c,'''SELECT a.id,a.operation,a.target,a.detail_json,a.created_at,u.display_name author
                FROM audit_log a LEFT JOIN users u ON u.id=a.actor_id
                ORDER BY a.id DESC LIMIT 1500''')
        for d in data:
            if not d['operation'].startswith(include):continue
            try:d['details']=json.loads(d.pop('detail_json') or '{}')
            except (TypeError,ValueError):d['details']={}
            d['description']=readable_log(c,d)
            out.append(d)
            if len(out)>=limit:break
    return out

@app.post('/api/allocations/carryforward-2026')
def save_carryforward_2026(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    rid=p.get('researcher_id')
    if isinstance(rid,bool) or not isinstance(rid,int) or rid<1:
        raise HTTPException(422,'연구원을 선택해 주세요.')
    amount=money(p.get('shortfall_krw'),allow_negative=True)
    note=str(p.get('note') or '').strip()
    if len(note)>500:raise HTTPException(422,'메모는 500자 이하입니다.')
    with db(write=True) as c:
        one(c,'SELECT id FROM researchers WHERE id=?',(rid,))
        c.execute('''INSERT INTO carryforward_2026_final(researcher_id,shortfall_krw,note,entered_by)
            VALUES(?,?,?,?) ON CONFLICT(researcher_id) DO UPDATE SET
            shortfall_krw=excluded.shortfall_krw,note=excluded.note,
            entered_by=excluded.entered_by,updated_at=CURRENT_TIMESTAMP''',(rid,amount,note,u['id']))
        audit(c,u['id'],'opening.2026.final',rid,{'shortfall_krw':amount})
    return {'researcher_id':rid,'shortfall_krw':amount,'ok':True}


# ---------------------------------------------------------------------------
# v0.3.22 — annual all-person pay / planned matrix, semester batch allocation
# and explicit three-step repayment tracking. Storage is append-only for events.
# ---------------------------------------------------------------------------

def active_semester_range(label: str) -> tuple[str,str]:
    if not isinstance(label,str) or not re.fullmatch(r'20\d\d-[12]',label):
        raise HTTPException(422,'학기는 YYYY-1 또는 YYYY-2 형식이어야 합니다.')
    year,term=map(int,label.split('-'))
    if year<2027:
        raise HTTPException(422,'2027년 1학기부터 학기 일괄 편성을 사용할 수 있습니다.')
    return ((f'{year}-03',f'{year}-08') if term==1 else (f'{year}-09',f'{year+1}-02'))


def iter_months(first,last):
    t=first
    while t<=last:
        yield t
        t=next_month(t)


SEMESTER_RATES = {
    'BK_MASTER':1000000, 'BK_DOCTOR':1600000, 'BK_COMPLETED':1300000,
    'INSTITUTION_MASTER':440000, 'INSTITUTION_DOCTOR':600000
}

def semester_rates(c):
    saved=get_setting(c,'semester_rates')
    return {**SEMESTER_RATES,**(json.loads(saved) if saved else {})}


@app.post('/api/semester-allocations/rates')
def save_semester_rates(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    rates=p.get('rates')
    if not isinstance(rates,dict) or rates.keys()!=SEMESTER_RATES.keys():
        raise HTTPException(422,'다섯 가지 월 기준액을 확인하세요.')
    for amount in rates.values():
        if money(amount)==0:raise HTTPException(422,'기준액은 1원 이상이어야 합니다.')
    with db(write=True) as c:
        previous=semester_rates(c)
        if p.get('previous')!=previous:
            raise HTTPException(409,'기준액이 변경되었습니다. 화면을 다시 열어 주세요.')
        if previous!=rates:
            set_setting(c,'semester_rates',json.dumps(rates))
            audit(c,u['id'],'semester.rates','semester_rates',{'before':previous,'after':rates})
    return {'rates':rates}


def semester_entries(c,payload):
    items=payload.get('entries')
    if not isinstance(items,list) or not items or len(items)>400:
        raise HTTPException(422,'학기별 편성 대상 연구원과 금액을 1명 이상 지정해 주세요.')
    checked=[];keys=set()
    for item in items:
        if not isinstance(item,dict):raise HTTPException(422,'편성 항목이 올바르지 않습니다.')
        rid=item.get('researcher_id')
        if type(rid) is not int or rid<=0:raise HTTPException(422,'연구원 ID를 확인해 주세요.')
        kind=enum(item.get('kind'),('BK','INSTITUTION'),'재원 종류')
        amount=money(item.get('amount_krw'))
        preset=item.get('preset')
        if preset is not None:
            if not isinstance(preset,str) or preset not in SEMESTER_RATES or not preset.startswith(kind+'_'):
                raise HTTPException(422,'선택한 지급 기준을 확인하세요.')
            if semester_rates(c)[preset]!=amount:
                raise HTTPException(409,'월 기준액이 바뀌었습니다. 다시 조회하고 검증하세요.')
        if (rid,kind) in keys:raise HTTPException(422,'같은 연구원·재원은 학기당 한 번만 입력하세요.')
        keys.add((rid,kind))
        person=one(c,'SELECT id,name FROM researchers WHERE id=? AND deleted_at IS NULL',(rid,))
        source=one(c,'SELECT id,name FROM sources WHERE kind=? AND project_id IS NULL',(kind,))
        checked.append({'researcher_id':rid,'name':person['name'],'kind':kind,'source_id':source['id'],
                        'source_name':source['name'],'amount_krw':amount,'preset':preset})
    return checked


def semester_validate(c,label,items):
    first,last=active_semester_range(label)
    months=list(iter_months(first,last))
    revisions={};conflicts=[];overwrites=[]
    for m in months:
        v=best_version(c,m)
        revisions[m]=v['edit_revision'] if v and v['status']=='DRAFT' else 0
        for item in items:
            rid,sid=item['researcher_id'],item['source_id']
            person=one(c,'SELECT * FROM researchers WHERE id=?',(rid,))
            if not can_allocate(c,person,m):
                conflicts.append(f"{item['name']} · {m}: 인건비 대상 기간이 아닙니다.")
                continue
            v_status=v['status'] if v else None
            # Published versions are immutable. A new draft may be created only
            # through existing explicit version procedures, not via a batch job.
            if v_status not in (None,'DRAFT'):
                conflicts.append(f'{m}: 확정·보관된 월은 학기 일괄 편성으로 변경할 수 없습니다.')
            old=c.execute('SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',
                          (v['id'] if v else -1,rid,sid)).fetchone()
            if old and old['amount_krw']!=item['amount_krw']:
                overwrites.append(f"{item['name']} · {m} · {item['source_name']}: {old['amount_krw']:,}원 → {item['amount_krw']:,}원")
            paid=c.execute('''SELECT COALESCE(SUM(amount_krw),0) FROM payment_confirmations
                            WHERE month=? AND researcher_id=? AND source_id=?''',(m,rid,sid)).fetchone()[0]
            if paid:
                old=c.execute('SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',
                              (v['id'] if v else -1,rid,sid)).fetchone()
                if old is None or old['amount_krw']!=item['amount_krw']:
                    conflicts.append(f"{item['name']} · {m}: 지급 확인 기록이 있어 편성을 변경할 수 없습니다.")
    return months,revisions,sorted(set(conflicts)),overwrites


@app.get('/api/semester-allocations/options')
def semester_allocation_options(u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:
        people=ordered_people(c,rows(c,'SELECT id,name FROM researchers WHERE deleted_at IS NULL ORDER BY name'))
        rates=semester_rates(c)
    today=datetime.now(KOREA_TZ).year
    semesters=[{'value':f'{y}-{t}','label':f'{y}년 {t}학기','first':active_semester_range(f'{y}-{t}')[0],
                'last':active_semester_range(f'{y}-{t}')[1]}
               for y in range(2027,max(2031,today+4)) for t in (1,2)]
    return {'semesters':semesters,'people':people,'rates':rates}


@app.post('/api/semester-allocations/preview')
def preview_semester_allocations(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    label=p.get('semester')
    with db() as c:
        items=semester_entries(c,p)
        months,revisions,conflicts,overwrites=semester_validate(c,label,items)
    return {'semester':label,'months':months,'entries':items,'revisions':revisions,
            'conflicts':conflicts,'overwrites':overwrites,'can_apply':not conflicts,
            'notice':'기존 개별 편성은 선택된 연구원·재원·월에 대해서만 변경됩니다. 미선택 인원은 유지됩니다.'}


@app.post('/api/semester-allocations/apply')
def apply_semester_allocations(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    label=p.get('semester')
    expected=p.get('expected_revisions')
    if not isinstance(expected,dict):raise HTTPException(422,'미리보기 후 변경사항을 확인해 주세요.')
    with db(write=True) as c:
        items=semester_entries(c,p)
        months,revisions,conflicts,overwrites=semester_validate(c,label,items)
        if conflicts:raise HTTPException(409,'일괄 편성 불가: '+'; '.join(conflicts[:6]))
        if expected!=revisions:raise HTTPException(409,'미리보기 이후 지급편성이 변경되었습니다. 다시 미리보기를 진행하세요.')
        if overwrites and p.get('confirm_overwrites') is not True:
            raise HTTPException(422,'기존 개별 편성을 덮어쓸 항목이 있습니다. 미리보기 내용을 확인하고 동의해야 합니다.')
        for m in months:
            v=draft_version(c,m,u['id'])
            for item in items:
                c.execute('''INSERT INTO plans(version_id,researcher_id,source_id,amount_krw)
                     VALUES(?,?,?,?) ON CONFLICT(version_id,researcher_id,source_id)
                     DO UPDATE SET amount_krw=excluded.amount_krw''',
                     (v['id'],item['researcher_id'],item['source_id'],item['amount_krw']))
            c.execute('UPDATE month_versions SET edit_revision=edit_revision+1 WHERE id=?',(v['id'],))
        rid=c.execute('''INSERT INTO semester_batch_runs(semester,created_by,entry_count,from_month,to_month,summary_json)
                  VALUES(?,?,?,?,?,?)''',(label,u['id'],len(items),months[0],months[-1],
                    json.dumps(items,ensure_ascii=False))).lastrowid
        audit(c,u['id'],'semester.apply',rid,{'semester':label,'months':months,'entries':items})
    return {'ok':True,'batch_id':rid,'semester':label,'months':months,'changed_cells':len(months)*len(items)}


# Stipend is one more funding source (kind STIPEND) stored in `plans`, so it
# flows into every allocation total, balance and export like BK/기관계정.
def stipend_source(c):
    return one(c,"SELECT id,name FROM sources WHERE kind='STIPEND' AND project_id IS NULL")


def support_month(c,m,v):
    totals={}
    if v:
        for x in rows(c,'''SELECT pl.researcher_id rid,s.kind,sum(pl.amount_krw) amount
          FROM plans pl JOIN sources s ON s.id=pl.source_id
          WHERE pl.version_id=? GROUP BY pl.researcher_id,s.kind''',(v['id'],)):
            totals.setdefault(x['rid'],{})[x['kind']]=x['amount']
    return totals


def support_cell(c,r,m,v,amounts):
    rid=r['id']
    _,period=period_profile(c,r,m)
    stage=period['stage'] if period else effective_track(c,rid,m)
    if stage=='LINKED_MASTER':stage='MASTER'
    active=researcher_is_active(r,m,c)
    target={'MASTER':800000,'DOCTOR':1100000}.get(stage) if active else None
    reason=''
    if not target:reason='학적 확인' if stage=='ADMISSION_PENDING' else '대상 외'
    elif graduation_hold(r,m,c) and not (v and c.execute(
        'SELECT 1 FROM adjustments WHERE version_id=? AND researcher_id=? AND graduation_exception=1 AND amount_krw>0',
        (v['id'],rid)).fetchone()):reason='졸업 보류'
    current=amounts.get('STIPEND',0)
    base=sum(amounts.values())-current
    gap=max(0,target-base) if target and not reason else None
    paid=c.execute("""SELECT 1 FROM payment_confirmations pc JOIN sources s ON s.id=pc.source_id
        WHERE pc.month=? AND pc.researcher_id=? AND s.kind='STIPEND' AND pc.amount_krw>0""",(m,rid)).fetchone()
    return dict(stage={'MASTER':'석사','DOCTOR':'박사','INTERN':'인턴'}.get(stage,'—'),
        institution=amounts.get('INSTITUTION',0),bk=amounts.get('BK',0),base=base,target=target,
        suggested=gap,reason=reason,locked=bool(paid or (v and v['status']=='SUBMITTED')))


@app.get('/api/exports/applications/{year}')
def export_applications(year:int,start:int=1,end:int=12,u=Depends(current_user),end_year:int|None=None):
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    last_year=year if end_year is None else annual_year(end_year)
    if not (1<=start<=12 and 1<=end<=12 and 0<=(last_year-year)*12+end-start<12):raise HTTPException(422,'추출 월 범위를 확인하세요.')
    from openpyxl.utils import get_column_letter
    months=list(iter_months(f'{year}-{start:02d}',f'{last_year}-{end:02d}'))
    period=f'{year}년 {start}~{end}월' if year==last_year else f'{year}년 {start}월 ~ {last_year}년 {end}월'
    suffix=f'{end:02d}' if year==last_year else f'{last_year}_{end:02d}'
    groups={'풀링제':{},'기관계정':{},'스타이펜드':{}}
    with db() as c:
        rank=researcher_order(c)
        for i,mo in enumerate(months):
            v=best_version(c,mo)
            if not v:continue
            for row in rows(c,"""SELECT r.id,r.name,s.kind,p.id pid,p.name project,pl.amount_krw amount
              FROM plans pl JOIN researchers r ON r.id=pl.researcher_id JOIN sources s ON s.id=pl.source_id
              LEFT JOIN projects p ON p.id=s.project_id
              WHERE pl.version_id=? AND r.deleted_at IS NULL AND pl.amount_krw>0 AND
              (s.kind IN ('INSTITUTION','STIPEND') OR
               (s.kind='NATIONAL' AND p.kind='NATIONAL' AND p.pooling=1 AND p.deleted_at IS NULL))""",(v['id'],)):
                title={'NATIONAL':'풀링제','INSTITUTION':'기관계정','STIPEND':'스타이펜드'}[row['kind']]
                key=(row['name'],row['id'],row['project'] or '',row['pid'] or 0)
                groups[title].setdefault(key,[0]*len(months))[i]+=row['amount']
    book=Workbook()
    book.remove(book.active)
    for title,color in zip(groups,['185778','167567','594B92']):
        sheet=book.create_sheet(title)
        sheet.sheet_properties.tabColor=color
        pool=title=='풀링제'
        labels=['연구원']+(['과제명'] if pool else [])
        headers=labels+[f'{int(mo[-2:])}월' if year==last_year else mo for mo in months]+['합계']
        n=len(headers)
        sheet.sheet_view.showGridLines=False
        sheet.merge_cells(start_row=1,start_column=1,end_row=1,end_column=n)
        sheet['A1']=f'{period}   |   {title} 신청 내역    (저장된 지급 편성액 · 원)'
        sheet['A1'].font=Font(size=14,bold=True,color=color)
        sheet.row_dimensions[1].height=34
        sheet.append(headers)
        for cell in sheet[2]:
            cell.fill=PatternFill('solid',fgColor=color)
            cell.font=Font(color='FFFFFF',bold=True)
            cell.alignment=Alignment(horizontal='center')
        sheet.row_dimensions[2].height=24
        totals=[0]*len(months)
        for (name,rid,project,pid),values in sorted(groups[title].items(),key=lambda x:(rank[x[0][1]],x[0][2:])):
            sheet.append([name]+([project] if pool else [])+values+[sum(values)])
            for cell in sheet[sheet.max_row][:len(labels)]:cell.data_type='s'
            totals=[a+b for a,b in zip(totals,values)]
        sheet.append(['전체 합계']+([''] if pool else [])+totals+[sum(totals)])
        for line in sheet.iter_rows(min_row=3):
            for cell in line:
                strong=cell.row==sheet.max_row or cell.column==n
                cell.font=Font(bold=strong,color=color if strong else '20384D')
                cell.fill=PatternFill('solid',fgColor='E2EFF3' if strong else ('F3F7FA' if cell.row%2 else 'FFFFFF'))
                if cell.column>len(labels):cell.number_format='#,##0;[Red]-#,##0;"–"'
                else:cell.alignment=Alignment(wrap_text=True,vertical='center')
        for i in range(1,n+1):
            sheet.column_dimensions[get_column_letter(i)].width=42 if pool and i==2 else 16
        sheet.freeze_panes=get_column_letter(len(labels)+1)+'3'
        sheet.sheet_properties.pageSetUpPr.fitToPage=True
        sheet.page_setup.orientation='landscape'
        sheet.page_setup.fitToWidth=1
        sheet.page_setup.fitToHeight=0
        sheet.print_title_rows='1:2'
    out=io.BytesIO()
    book.save(out)
    out.seek(0)
    return StreamingResponse(out,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':f'attachment; filename="FEM_applications_{year}_{start:02d}-{suffix}.xlsx"','Cache-Control':'no-store'})



def stipend_months(year,semester):
    if semester is None:
        return [f'{year:04d}-{i:02d}' for i in range(1,13)]
    if semester=='2027-0' and year==2027:
        return ['2027-01','2027-02']
    if not isinstance(semester,str) or not semester.startswith(str(year)+'-'):
        raise HTTPException(422,'편성 학기를 확인하세요.')
    return list(iter_months(*active_semester_range(semester)))


@app.get('/api/stipend-allocations')
def stipend_allocations(year:int=2027,u=Depends(current_user),semester:str|None=None):
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    with db() as c:
        sid=stipend_source(c)['id']
        months=stipend_months(year,semester)
        versions={m:best_version(c,m) for m in months}
        revisions={m:(v['edit_revision'] if v and v['status']=='DRAFT' else 0) for m,v in versions.items()}
        amounts={m:support_month(c,m,v) for m,v in versions.items()}
        people=[]
        for r in ordered_people(c,rows(c,'SELECT * FROM researchers WHERE deleted_at IS NULL ORDER BY name')):
            cells=[]
            for m in months:
                values=amounts[m].get(r['id'],{})
                cells.append({'month':m,'amount_krw':values.get('STIPEND'),
                              'editable':m>=OPERATIONS_START_MONTH and researcher_is_active(r,m,c),
                              'manual_only':after_graduation(c,r,m),
                              **support_cell(c,r,m,versions[m],values)})
            if any(x['editable'] or x['institution'] or x['amount_krw'] is not None for x in cells):
                people.append({'id':r['id'],'name':r['name'],'months':cells})
            elif any(x['manual_only'] for x in cells):
                people.append({'id':r['id'],'name':r['name'],'manual_only':True,'months':cells})
    return {'year':year,'months':months,'semester':semester,'source_id':sid,'revisions':revisions,'people':people}


@app.post('/api/stipend-allocations')
def save_stipend_allocations(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN')
    year=annual_year(p.get('year') if type(p.get('year')) is int else 0)
    months=stipend_months(year,p.get('semester'))
    items=p.get('changes');expected=p.get('expected_revisions')
    if not isinstance(items,list) or not items or len(items)>2000:
        raise HTTPException(422,'변경된 스타이펜드 칸이 없습니다.')
    if not isinstance(expected,dict):raise HTTPException(422,'수정 충돌 검사를 위해 월별 버전 정보가 필요합니다.')
    with db(write=True) as c:
        sid=stipend_source(c)['id']
        checked={};before={}
        # Validate every cell before writing anything; the transaction is atomic.
        for item in items:
            if not isinstance(item,dict):raise HTTPException(422,'편성 항목이 올바르지 않습니다.')
            rid=item.get('researcher_id');mo=item.get('month')
            if type(rid) is not int or type(mo) is not int or not 1<=mo<=len(months):
                raise HTTPException(422,'연구원과 편성 기간을 확인해 주세요.')
            amount=None if item.get('amount_krw') is None else money(item['amount_krw'])
            m=operational_month(months[mo-1])
            r=one(c,'SELECT * FROM researchers WHERE id=? AND deleted_at IS NULL',(rid,))
            if amount is not None and not can_allocate(c,r,m):
                raise HTTPException(422,f"{r['name']} · {m}: 인건비 대상 기간이 아닙니다.")
            v=best_version(c,m)
            if expected.get(m)!=(v['edit_revision'] if v and v['status']=='DRAFT' else 0):
                raise HTTPException(409,f'{m}: 다른 화면에서 편성이 바뀌었습니다. 새로고침 후 다시 저장하세요.')
            prev=c.execute('SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',
                           (v['id'] if v else -1,rid,sid)).fetchone()
            prev=prev['amount_krw'] if prev else None
            paid=c.execute('''SELECT COALESCE(SUM(amount_krw),0) FROM payment_confirmations
                            WHERE month=? AND researcher_id=? AND source_id=?''',(m,rid,sid)).fetchone()[0]
            if paid and prev!=amount:
                raise HTTPException(409,f"{r['name']} · {m}: 지급 확인 기록이 있는 월은 변경할 수 없습니다.")
            if p.get('apply_gap'):
                values=support_month(c,m,v).get(rid,{})
                cell=support_cell(c,r,m,v,values)
                if cell['locked'] or cell['suggested'] is None or amount!=cell['suggested']:
                    raise HTTPException(409,'대상 또는 부족액이 변경되었습니다. 다시 조회해 주세요.')
            checked[(rid,m)]=amount;before[f'{rid}/{m}']=prev
        for m in sorted({m for _,m in checked}):
            v=draft_version(c,m,u['id'])
            for (rid,mm),amount in checked.items():
                if mm!=m:continue
                if amount is None:
                    c.execute('DELETE FROM plans WHERE version_id=? AND researcher_id=? AND source_id=?',(v['id'],rid,sid))
                else:
                    c.execute('''INSERT INTO plans(version_id,researcher_id,source_id,amount_krw) VALUES(?,?,?,?)
                        ON CONFLICT(version_id,researcher_id,source_id) DO UPDATE SET amount_krw=excluded.amount_krw''',
                        (v['id'],rid,sid,amount))
            c.execute('UPDATE month_versions SET edit_revision=edit_revision+1 WHERE id=?',(v['id'],))
        audit(c,u['id'],'allocation.stipend',year,{'year':year,'source_id':sid,'before_amounts':before,
              'changes':[{'researcher_id':rid,'month':m,'amount_krw':a} for (rid,m),a in checked.items()]})
    return {'ok':True,'changed_cells':len(checked)}


@app.get('/api/annual-salary/summary')
def annual_salary_all_summary(year:int=2027,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    with db() as c:
        base=annual_salary_rows(c,year)
        refunds=completed_refund_totals(c,f'{year:04d}-01',f'{year:04d}-12')
        missing={rid for rid,_ in refunds}-{r['researcher_id'] for r in base['people']}
        if missing:
            slots=','.join('?' for _ in missing)
            for r in rows(c,f'SELECT * FROM researchers WHERE id IN ({slots}) ORDER BY id',tuple(sorted(missing))):
                base['people'].append({'researcher_id':r['id'],'name':r['name'],
                    'graduation_month':graduation_month_of(r),'is_graduated_now':researcher_is_graduated(r),
                    'months':[{'month':f'{year:04d}-{i:02d}','amount_krw':None} for i in range(1,13)]})
        out=[]
        for r in ordered_people(c,base['people']):
            cells=[]; salary_total=0;plan_total=0; refund_total=0; has_plan=False
            for part in r['months']:
                m=part['month'];v=best_version(c,m)
                plans=rows(c,'SELECT amount_krw FROM plans WHERE version_id=? AND researcher_id=?',
                           (v['id'] if v else -1,r['researcher_id']))
                gross=sum(int(x['amount_krw']) for x in plans) if plans else None
                completed=refunds.get((r['researcher_id'],m),0)
                refund_total+=completed
                amount=(gross or 0)-completed if gross is not None or completed else None
                if part['amount_krw'] is not None:salary_total+=int(part['amount_krw'])
                if amount is not None:plan_total+=amount;has_plan=True
                cells.append({'month':m,'salary_krw':part['amount_krw'],'plan_krw':amount,
                              'gross_plan_krw':gross,'refund_completed_krw':completed})
            out.append({'researcher_id':r['researcher_id'],'name':r['name'],
               'graduation_month':r['graduation_month'],'is_graduated_now':r['is_graduated_now'],
               'has_payroll_activity':bool(r.get('has_payroll_activity') or refund_total),
               'salary_total_krw':salary_total,'plan_total_krw':plan_total if has_plan else None,
               'refund_completed_krw':refund_total,'difference_krw':plan_total-salary_total if has_plan else None,'months':cells})
    return {'year':year,'current_month':korea_current_month(),'people':out}


@app.get('/api/annual-salary/summary/export')
def annual_salary_all_summary_export(year:int=2027,u=Depends(current_user),hide_graduated:bool=False):
    data=annual_salary_all_summary(year,u)
    wb=Workbook();ws=wb.active;ws.title=f'{year} 연간 상세'
    ws.append(['연구원','연간 결정인건비(원)','연간 순 지급편성(원)','연간 환수 완료(원)','차액(순편성-결정)']+
             [f'{i}월 {title}(원)' for i in range(1,13) for title in ('결정','순 편성','환수 완료')])
    for p in data['people']:
        if not payroll_person_visible(p,data['current_month'],hide_graduated,hide_graduated):continue
        ws.append([p['name'],p['salary_total_krw'],p['plan_total_krw'],p['refund_completed_krw'],p['difference_krw']]+
                  [v for m in p['months'] for v in (m['salary_krw'],m['plan_krw'],m['refund_completed_krw'])])
    ws.freeze_panes='B2';ws.column_dimensions['A'].width=24
    for cell in ws[1]:cell.font=Font(color='FFFFFF',bold=True);cell.fill=PatternFill('solid',fgColor='24486B')
    for row in ws.iter_rows(min_row=2,min_col=2):
        for cell in row:cell.number_format='#,##0;[Red](#,##0);-'
    out=io.BytesIO();wb.save(out);out.seek(0)
    return StreamingResponse(out,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={'Content-Disposition':f'attachment; filename="annual_salary_allocation_{year}.xlsx"','Cache-Control':'no-store'})


@app.get('/api/payroll-refunds')
def get_payroll_refunds(year:int=2027,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    year=annual_year(year)
    with db() as c:
        entries=rows(c,'''SELECT e.*,r.name researcher_name FROM payroll_refund_entries e
            JOIN researchers r ON r.id=e.researcher_id
            WHERE e.month BETWEEN ? AND ? AND e.status<>'CANCELLED'
            ORDER BY e.month,e.researcher_id,e.origin,e.id''',(f'{year:04d}-01',f'{year:04d}-12'))
        people=ordered_people(c,rows(c,'''SELECT id,name FROM researchers WHERE deleted_at IS NULL ORDER BY id'''))
        sources=rows(c,'''SELECT s.id,s.name,s.kind,s.project_id,p.sponsor,p.start_date,p.end_date,p.status FROM sources s
            LEFT JOIN projects p ON p.id=s.project_id WHERE p.deleted_at IS NULL
            ORDER BY s.kind,s.name''')
    names={r['id']:r['name'] for r in people}
    for entry in entries:
        names.setdefault(entry['researcher_id'],entry['researcher_name'])
    return {'year':year,'people':people,'sources':sources,'entries':entries,
            'researchers':[{'id':rid,'name':name} for rid,name in names.items()]}


@app.post('/api/payroll-refunds',status_code=201)
def create_payroll_refund(p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    rid=p.get('researcher_id')
    sid=p.get('source_id')
    if any(type(value) is not int or value<=0 for value in (rid,sid)):
        raise HTTPException(422,'연구원과 과제 또는 지급 재원을 선택해 주세요.')
    month=month_checked(p.get('month'),allow_historical=True)
    annual_year(int(month[:4]))
    amount=money(p.get('amount_krw'))
    if not amount:
        raise HTTPException(422,'환수 금액은 0원보다 커야 합니다.')
    note=p.get('note','')
    if not isinstance(note,str) or len(note.strip())>500:
        raise HTTPException(422,'메모는 500자 이하로 입력해 주세요.')
    key=required_text(p.get('request_key'),64,'등록 식별자')
    payload=(rid,sid,month,amount,note.strip())
    with db(write=True) as c:
        previous=c.execute('''SELECT id,researcher_id,source_id,month,amount_krw,note,status
            FROM payroll_refunds WHERE request_key=?''',(key,)).fetchone()
        if previous:
            if tuple(previous)[1:-1]!=payload:
                raise HTTPException(409,'이미 등록한 요청입니다. 화면을 새로고침해 주세요.')
            return {'id':previous['id'],'status':previous['status']}
        person=one(c,'SELECT name FROM researchers WHERE id=? AND deleted_at IS NULL',(rid,))
        source=one(c,'''SELECT s.name FROM sources s LEFT JOIN projects p ON p.id=s.project_id
            WHERE s.id=? AND p.deleted_at IS NULL''',(sid,))
        entry_id=c.execute('''INSERT INTO payroll_refunds
            (researcher_id,source_id,month,amount_krw,note,request_key,created_by)
            VALUES(?,?,?,?,?,?,?)''',(*payload,key,u['id'])).lastrowid
        audit(c,u['id'],'refund.record',entry_id,{'researcher':person['name'],'source':source['name'],
            'month':month,'amount_krw':amount,'status':'IN_PROGRESS','note':note.strip()})
    return {'id':entry_id,'status':'IN_PROGRESS'}


@app.patch('/api/payroll-refunds/{entry_id}/status')
def set_payroll_refund_status(entry_id:int,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    statuses=('IN_PROGRESS','COMPLETED')
    status=enum(p.get('status'),statuses,'환수 상태')
    expected=enum(p.get('expected_status'),statuses,'기존 상태')
    with db(write=True) as c:
        entry=one(c,'''SELECT d.*,r.name researcher,s.name source FROM payroll_refunds d
            JOIN researchers r ON r.id=d.researcher_id JOIN sources s ON s.id=d.source_id
            WHERE d.id=?''',(entry_id,))
        if entry['status']==status:
            return {'id':entry_id,'status':status}
        if entry['status']!=expected:
            raise HTTPException(409,'환수 상태가 변경되었습니다. 화면을 새로고침해 주세요.')
        c.execute('UPDATE payroll_refunds SET status=?,completed_at=? WHERE id=?',
                  (status,now() if status=='COMPLETED' else None,entry_id))
        audit(c,u['id'],'refund.status',entry_id,{'researcher':entry['researcher'],'source':entry['source'],
            'month':entry['month'],'amount_krw':entry['amount_krw'],'status':status})
    return {'id':entry_id,'status':status}


def workflow_details(c,rec):
    result=dict(rec)
    result['items']=rows(c,'SELECT month,amount_krw FROM refund_workflow_items WHERE workflow_id=? ORDER BY month',(rec['id'],))
    result['total_krw']=sum(x['amount_krw'] for x in result['items'])
    result['events']=rows(c,'''SELECT e.event_type,e.detail,e.created_at,u.display_name actor
                            FROM refund_workflow_events e JOIN users u ON u.id=e.actor_id
                            WHERE e.workflow_id=? ORDER BY e.id''',(rec['id'],))
    return result


@app.get('/api/refund-workflows')
def list_refund_workflows(u=Depends(current_user)):
    with db() as c:
        query='''SELECT w.*,p.name project_name,r.name researcher_name
            FROM refund_workflows w JOIN projects p ON p.id=w.project_id
            JOIN researchers r ON r.id=w.researcher_id'''
        params=[]
        return [workflow_details(c,x) for x in rows(c,query+' ORDER BY w.id DESC',tuple(params))]


def readable_log(c,event):
    op=event['operation'];d=event.get('details') or {}
    if op in ('project.roster.import','researcher.internship.import'):
        return d.get('summary','')
    rid=d.get('researcher_id');sid=d.get('source_id')
    if op=='allocation.range' and (rid is None or sid is None):
        try:rid,sid=map(int,event['target'].split('/'))
        except (ValueError,AttributeError):pass
    person=c.execute('SELECT name FROM researchers WHERE id=?',(rid,)).fetchone() if rid else None
    source=c.execute('SELECT name FROM sources WHERE id=?',(sid,)).fetchone() if sid else None
    who=person['name'] if person else '해당 연구원'
    where=source['name'] if source else '선택 재원'
    num=lambda v:'편성 해제' if v is None else f'{int(v):,}원'
    if op=='plan.set':
        old='기존값 미등록' if 'before_krw' not in d else num(d.get('before_krw'))
        return f"{who} · {d.get('month','해당 월')} · {where}: {old} → {num(d.get('amount_krw'))}"
    if op=='allocation.range':
        months=d.get('months') or []
        before=d.get('before_amounts') or {}
        old_values={num(before[m]) for m in months if m in before}
        old=', '.join(sorted(old_values)) if old_values else '기존 금액 확인 불가'
        return f"{who} · {where} · {months[0]+' ~ '+months[-1] if months else '선택기간'}: {old} → 월 {num(d.get('amount_krw'))}"
    if op=='allocation.merge':
        return f"데이터 선택 병합 · {len(d.get('rows',[]))}건 · 백업 {d.get('backup','')}"
    if op=='allocation.stipend':
        parts=[]
        for x in (d.get('changes') or [])[:20]:
            p=c.execute('SELECT name FROM researchers WHERE id=?',(x.get('researcher_id'),)).fetchone()
            old=(d.get('before_amounts') or {}).get(f"{x.get('researcher_id')}/{x.get('month')}")
            parts.append(f"{p['name'] if p else '연구원'} {x.get('month')}: {num(old)} → {num(x.get('amount_krw'))}")
        more=len(d.get('changes') or [])-20
        return '스타이펜드 편성 · '+'; '.join(parts)+(f' 외 {more}건' if more>0 else '')
    if op=='salary.adjustment':return f"{who} · {d.get('month','')} · 별도조정 {num(d.get('amount'))} · {d.get('reason','')}"
    if op=='track.applied' and d.get('retroactive_differences'):
        total=sum(x['difference'] for x in d['retroactive_differences'])
        return f"{who} · {d['month']} · 박사연계 트랙 변경 · 소급 기본급 차액 추산 {num(total)} · {d.get('reason','')}"
    if op=='semester.apply':
        items=d.get('entries') or []
        descr='; '.join(f"{p.get('name','연구원')} · {p.get('source_name',p.get('kind','재원'))} · 월 {num(p.get('amount_krw'))}" for p in items[:12])
        if len(items)>12:descr+=f'; 외 {len(items)-12}건'
        return f"{d.get('semester','')} 학기 · {len(d.get('months') or [])}개월 일괄 편성: {descr}"
    if op.startswith('repayment.'):
        names={'repayment.create':'환수 지시','repayment.applied':'환수 행정 신청완료',
               'repayment.completed':'환수 실제 진행완료','repayment.cancelled':'환수 취소'}
        case=c.execute('''SELECT w.project_id,r.name researcher_name,p.name project_name
                          FROM refund_workflows w JOIN projects p ON p.id=w.project_id
                          JOIN researchers r ON r.id=w.researcher_id WHERE w.id=?''',(event['target'],)).fetchone()
        amount=0;months=[]
        if case:
            lines=rows(c,'SELECT month,amount_krw FROM refund_workflow_items WHERE workflow_id=? ORDER BY month',(event['target'],))
            months=[x['month'] for x in lines];amount=sum(x['amount_krw'] for x in lines)
        return (f"환수 #{event['target']} · {names.get(op,op)} · "
                + (f"{case['researcher_name']} · {case['project_name']} · {', '.join(months)} · 총 {amount:,}원 · " if case else '')
                + str(d.get('note') or d.get('reason') or ''))
    if op in ('refund.record','refund.status'):
        state='완료' if d.get('status')=='COMPLETED' else '진행 중'
        return (f"{d.get('researcher','')} · {d.get('source','')} · {d.get('month','')} · "
                f"{num(d.get('amount_krw'))} · {state}"
                + (f" · {d['note']}" if d.get('note') else ''))
    if op.startswith('refund.'):return f"기존 환수 #{event['target']} · {d.get('action',op)} · {d.get('reason','')}"
    if op.startswith('salary.base_setting'):
        person=c.execute('SELECT name FROM researchers WHERE id=?',(event['target'],)).fetchone()
        start=d.get('from') or d.get('start_month');end=d.get('to') or d.get('end_month')
        return (f"{person['name'] if person else '해당 연구원'} · {BASE_SETTINGS[d['kind']][0]} · {start} ~ {end or '계속'}"
                +(f" · 월 {num(d['amount_krw'])}" if d.get('amount_krw') is not None else '')
                +(' · 삭제' if op.endswith('.delete') else ''))
    if op=='opening.2026.final':return f"{who} · 2026년 최종 이월차액 {num(d.get('shortfall_krw'))} 입력"
    if op=='rate_policy.applied':return f"기본급 체계 #{event['target']} · {str(d)[:220]}"
    return f"{event['operation']} · 대상 #{event['target']} · " + ', '.join(f'{k}: {v}' for k,v in d.items())[:320]

# Irreversible project-linked deletion is never automatic. Use a preflight
# impact token, exact typed confirmation and a locally retained DB/file backup.
def project_cascade_impact(c,pid):
    p=one(c,'SELECT id,name,deleted_at FROM projects WHERE id=?',(pid,))
    sid=one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))['id']
    stats={}
    queries={
      'participants':('SELECT COUNT(*) FROM assignments WHERE project_id=?',(pid,)),
      'irim_imports':('SELECT COUNT(*) FROM irim_import_batches WHERE project_id=?',(pid,)),
      'evidence_files':('SELECT COUNT(*) FROM project_files WHERE project_id=?',(pid,)),
      'plans':('SELECT COUNT(*) FROM plans WHERE source_id=?',(sid,)),
      'payment_confirmations':('SELECT COUNT(*) FROM payment_confirmations WHERE source_id=?',(sid,)),
      'registration_events':('SELECT COUNT(*) FROM registration_events WHERE source_id=?',(sid,)),
      'registrations':('SELECT COUNT(*) FROM registrations WHERE source_id=?',(sid,)),
      'refund_cases':('SELECT COUNT(*) FROM refund_cases WHERE source_id=?',(sid,)),
      'payroll_refunds':('SELECT COUNT(*) FROM payroll_refunds WHERE source_id=?',(sid,)),
      'refund_workflows':('SELECT COUNT(*) FROM refund_workflows WHERE project_id=?',(pid,)),
      'change_requests':('SELECT COUNT(*) FROM change_requests WHERE project_id=?',(pid,)),
      'salary_review_requests':('SELECT COUNT(*) FROM payroll_change_proposals WHERE project_id=?',(pid,)),
      'instructions':('SELECT COUNT(*) FROM professor_instructions WHERE project_id=?',(pid,)),
      'reports':('SELECT COUNT(*) FROM manager_reports WHERE project_id=?',(pid,)),
    }
    for label,(sql,params) in queries.items():stats[label]=c.execute(sql,params).fetchone()[0]
    touched=rows(c,'SELECT DISTINCT version_id FROM plans WHERE source_id=? ORDER BY version_id',(sid,))
    stats['affected_month_versions']=len(touched)
    stats['salary_snapshot_references']=int(_project_snapshot_references(c,pid,sid))
    stats['confirmed_payment_krw']=c.execute('SELECT COALESCE(SUM(amount_krw),0) FROM payment_confirmations WHERE source_id=?',(sid,)).fetchone()[0]
    fingerprint=hashlib.sha256(json.dumps({'pid':pid,'name':p['name'],'stats':stats,
          'files':rows(c,'SELECT id,sha256 FROM project_files WHERE project_id=? ORDER BY id',(pid,)),
          'versions':touched},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return {'project_id':pid,'project_name':p['name'],'affected':stats,'impact_token':fingerprint,
            'requires_phrase':f'{p["name"]} 영구삭제',
            'notice':'프로그램 DB와 첨부자료에서 해당 과제의 연결 기록을 삭제합니다. '
                     '확정 월의 급여 스냅샷도 해당 버전에서 무효화될 수 있으며, 과거 급여보고 재검증이 필요합니다. '
                     '법정·기관 보존 의무를 확인하세요. 자동 생성된 백업은 운영자가 별도로 보호·관리해야 합니다.'}


def project_delete_backup(c,pid):
    import zipfile
    folder=DATA_DIR/'project_delete_backups';folder.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    name=f'before-project-{pid}-delete-{stamp}.zip'
    path=folder/name
    # sqlite backup is a standalone snapshot, not a raw copy of a live WAL DB.
    source=db_connect()
    try:
        if True:
            # Backup to a temporary file to avoid reading the live DB concurrently.
            import tempfile
            with tempfile.TemporaryDirectory(dir=str(folder)) as tempdir:
                saved=Path(tempdir)/'payroll.sqlite3'
                file_db=sqlite3.connect(str(saved))
                try:source.backup(file_db)
                finally:file_db.close()
                files=rows(c,'SELECT storage_name FROM project_files WHERE project_id=?',(pid,))
                with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.write(saved,'payroll.sqlite3')
                    for f in files:
                        src=(UPLOAD_DIR/Path(f['storage_name']).name)
                        if not src.is_file():raise HTTPException(409,'원본 첨부자료 누락으로 백업을 만들 수 없습니다. 삭제를 중단했습니다.')
                        archive.write(src,'attachments/'+src.name)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:source.close()
    return name


@app.get('/api/projects/{pid}/delete-impact')
def get_project_delete_impact(pid:int,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with db() as c:return project_cascade_impact(c,pid)


@app.post('/api/projects/{pid}/delete-linked')
def delete_project_and_linked(pid:int,p:dict,u=Depends(current_user)):
    allowed(u,'ADMIN','APPROVER')
    with WRITE_LOCK:
        with db() as c:
            impact=project_cascade_impact(c,pid)
            if p.get('impact_token')!=impact['impact_token']:
                raise HTTPException(409,'삭제 영향 범위가 변경되었습니다. 다시 확인해 주세요.')
            if p.get('confirm_text')!=impact['requires_phrase'] or p.get('accept_irreversible') is not True:
                raise HTTPException(422,'과제명을 포함한 정확한 영구삭제 문구와 영향 범위 확인이 필요합니다.')
            # The backup is made BEFORE the write transaction starts.
            backup_name=project_delete_backup(c,pid)
            attachments=rows(c,'SELECT storage_name FROM project_files WHERE project_id=?',(pid,))
        with db(write=True) as c:
            new_impact=project_cascade_impact(c,pid)
            if new_impact['impact_token']!=impact['impact_token']:
                raise HTTPException(409,'백업 이후 과제 데이터가 변경되었습니다. 삭제를 중단했습니다.')
            sid=one(c,'SELECT id FROM sources WHERE project_id=?',(pid,))['id']
            # 1. Remove dependent history and children before deleting parents.
            c.execute('''DELETE FROM refund_workflow_events WHERE workflow_id IN
                         (SELECT id FROM refund_workflows WHERE project_id=?)''',(pid,))
            c.execute('''DELETE FROM refund_workflow_items WHERE workflow_id IN
                         (SELECT id FROM refund_workflows WHERE project_id=?)''',(pid,))
            c.execute('DELETE FROM refund_workflows WHERE project_id=?',(pid,))
            c.execute('DELETE FROM request_comments WHERE request_id IN (SELECT id FROM change_requests WHERE project_id=?)',(pid,))
            c.execute('DELETE FROM change_requests WHERE project_id=?',(pid,))
            c.execute('DELETE FROM instruction_comments WHERE instruction_id IN (SELECT id FROM professor_instructions WHERE project_id=?)',(pid,))
            c.execute('DELETE FROM professor_instructions WHERE project_id=?',(pid,))
            c.execute('DELETE FROM manager_report_comments WHERE report_id IN (SELECT id FROM manager_reports WHERE project_id=?)',(pid,))
            c.execute('DELETE FROM manager_reports WHERE project_id=?',(pid,))
            c.execute('''UPDATE payroll_change_proposals SET replaces_id=NULL WHERE replaces_id IN
                   (SELECT id FROM payroll_change_proposals WHERE project_id=?)''',(pid,))
            c.execute('DELETE FROM payroll_change_proposals WHERE project_id=?',(pid,))
            # Detach other proposals from legacy refunds that are also purged.
            c.execute('''UPDATE payroll_change_proposals SET refund_case_id=NULL
                WHERE refund_case_id IN (SELECT id FROM refund_cases WHERE source_id=?)''',(sid,))
            c.execute('DELETE FROM refund_cases WHERE source_id=?',(sid,))
            c.execute('DELETE FROM payroll_refunds WHERE source_id=?',(sid,))
            c.execute('DELETE FROM irim_monthly_rows WHERE batch_id IN (SELECT id FROM irim_import_batches WHERE project_id=?)',(pid,))
            c.execute('DELETE FROM irim_import_batches WHERE project_id=?',(pid,))
            c.execute('DELETE FROM irim_preview_tokens WHERE project_id=?',(pid,))
            c.execute('DELETE FROM registration_events WHERE source_id=? OR evidence_file_id IN (SELECT id FROM project_files WHERE project_id=?)',(sid,pid))
            c.execute('DELETE FROM registrations WHERE source_id=? OR evidence_file_id IN (SELECT id FROM project_files WHERE project_id=?)',(sid,pid))
            c.execute('DELETE FROM payment_confirmations WHERE source_id=? OR evidence_file_id IN (SELECT id FROM project_files WHERE project_id=?)',(sid,pid))
            affected=rows(c,'SELECT DISTINCT v.id,v.status FROM plans pl JOIN month_versions v ON v.id=pl.version_id WHERE pl.source_id=?',(sid,))
            # Approved plans are protected by triggers. Temporarily permit their
            # removal inside one atomic transaction, then restore status.
            for v in affected:
                if v['status']!='DRAFT':c.execute("UPDATE month_versions SET status='DRAFT' WHERE id=?",(v['id'],))
            c.execute('DELETE FROM plans WHERE source_id=?',(sid,))
            for v in affected:
                c.execute('''UPDATE month_versions SET status=?,salary_snapshot=NULL,
                         snapshot_hash=NULL,edit_revision=edit_revision+1 WHERE id=?''',(v['status'],v['id']))
            c.execute('DELETE FROM project_files WHERE project_id=?',(pid,))
            c.execute('DELETE FROM project_irim_recipients WHERE project_id=?',(pid,))
            c.execute('DELETE FROM assignments WHERE project_id=?',(pid,))
            c.execute('DELETE FROM sources WHERE project_id=?',(pid,))
            c.execute('DELETE FROM projects WHERE id=?',(pid,))
            # Keep action/audit trails; all finance-source FKs are removed.
            c.execute("DELETE FROM action_notifications WHERE topic_key LIKE ? OR topic_key LIKE ?",(f'plan:{pid}%',f'refund:{pid}:%'))
            fk=list(c.execute('PRAGMA foreign_key_check'))
            if fk:raise HTTPException(409,'연결기록 정합성 검증에 실패해 삭제를 취소했습니다.')
            audit(c,u['id'],'project.delete.linked',pid,
                  {'project_name':impact['project_name'],'backup_archive':backup_name,
                   'affected':impact['affected']})
        # DB has committed. Remove linked originals only after a complete backup.
        # Backup archive remains retained on the local server.
        for file in attachments:
            (UPLOAD_DIR/Path(file['storage_name']).name).unlink(missing_ok=True)
    return {'ok':True,'deleted':True,'backup_file':backup_name,'cleared':impact['affected'],
            'note':'삭제 전 DB·원본 백업이 서버의 project_delete_backups에 보관되었습니다.'}


# Local payroll reconciliation. Only read named business fields, never run SQL from an upload.
import tempfile
import sys
from contextlib import closing
from collections import defaultdict
from functools import partial

_MERGE_LIMIT=64*1024*1024

def merge_source(blob):
    if blob.startswith(b'PK'):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            entries=[i for i in z.infolist() if i.filename.replace('\\','/').split('/')[-1] in ('payroll.sqlite3','payroll_compare.sqlite3')]
            if len(entries)!=1 or entries[0].file_size>_MERGE_LIMIT:
                raise ValueError()
            if any(i.filename.endswith(('payroll.sqlite3-wal','payroll.sqlite3-journal')) for i in z.infolist()):
                raise ValueError()
            blob=z.read(entries[0])
    if not blob.startswith(b'SQLite format 3\0'):raise ValueError()
    return blob


def merge_index(c,export=None):
    # Read through a fixed list. No user/account data, credentials, files or audit rows.
    def read(table,cols,optional=False):
        if table not in tables:
            if optional:return []
            raise ValueError(table)
        if tables[table]!='table':raise ValueError(table)
        items=rows(c,'SELECT '+cols+' FROM '+table+' ORDER BY rowid LIMIT 50001')
        if len(items)>50000:raise ValueError()
        if export is not None:
            # Create a fresh projection; never copy login tables, deleted pages or user secrets.
            keys=[d[0] for d in c.execute('SELECT '+cols+' FROM '+table+' LIMIT 0').description]
            export.execute('CREATE TABLE '+table+' ('+','.join(keys)+')')
            export.executemany('INSERT INTO '+table+' VALUES ('+','.join('?' for k in keys)+')',
                               [tuple(item[k] for k in keys) for item in items])
        return items
    tables={x[1]:x[2] for x in c.execute('PRAGMA table_list') if x[0]=='main'}
    people=read('researchers','id,name,created_at,deleted_at,department,degree,admission_date,official_program,graduation_month,payroll_start,payroll_end,internship_start,manual_graduated,archived,admission_profile_pending')
    pool='pooling' if any(col[1]=='pooling' for col in c.execute('PRAGMA table_info(projects)')) else "(kind='NATIONAL') AS pooling"
    projects=read('projects','id,name,created_at,deleted_at,sponsor,kind,start_date,end_date,status,note,requires_assignment,'+pool)
    sources=read('sources','id,name,project_id,kind')
    versions={}
    rank={'DRAFT':4,'SUBMITTED':3,'APPROVED':2,'SUPERSEDED':1}
    for v in read('month_versions','id,month,revision,status,edit_revision'):
        m=v['month']
        if v['status'] not in rank or m<OPERATIONS_START_MONTH:continue
        prev=versions.get(m)
        if not prev or (rank[v['status']],v['revision'])>(rank[prev['status']],prev['revision']):versions[m]=v
    byid={v['id']:m for m,v in versions.items()}
    plans=[dict(p,month=byid[p['version_id']]) for p in read('plans','version_id,researcher_id,source_id,amount_krw') if p['version_id'] in byid]
    adjustments=[dict(p,month=byid[p['version_id']]) for p in read('adjustments','id,version_id,researcher_id,category,amount_krw,reason,graduation_exception') if p['version_id'] in byid]
    return dict(people=people,projects=projects,sources=sources,versions=versions,plans=plans,adjustments=adjustments,
      carry=read('carryforward_2026_final','researcher_id,shortfall_krw,note'),
      bases=read('researcher_base_settings','researcher_id,kind,start_month,end_month,amount_krw,note'),
      tracks=read('track_changes','id,researcher_id,from_month,to_track,action,status,reason'),
      periods=read('researcher_academic_periods','researcher_id,program_type,stage,start_month,end_month,graduation_month,admission_date'),
      roles=read('assignments','researcher_id,project_id,role,start_month,end_month,note'),
      refunds=read('payroll_refunds','id,researcher_id,source_id,month,amount_krw,note,status,request_key',True))


def merge_read(blob):
    try:
        raw=merge_source(blob)
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'incoming.sqlite3'
            path.write_bytes(raw)
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
                src.row_factory=sqlite3.Row
                src.execute('PRAGMA trusted_schema=OFF')
                src.execute('PRAGMA query_only=ON')
                budget=iter(range(20000))
                src.set_progress_handler(lambda:next(budget,None) is None,1000)
                if any(x[2]=='virtual' for x in src.execute('PRAGMA table_list')):raise ValueError()
                if src.execute('PRAGMA quick_check(1)').fetchone()[0]!='ok':raise ValueError()
                result=merge_index(src)
                json.dumps(result,allow_nan=False)
                return result
    except Exception:
        raise HTTPException(422,'비교 파일을 읽을 수 없습니다. FEM LAB PAYROLL에서 만든 백업 ZIP 또는 단일 payroll.sqlite3를 선택하세요.')


def merge_won(n):
    return '미입력' if n is None else f'{n:,}원'


def merge_changes(c,b,u):
    a=merge_index(c)
    changes=[]
    keep='기준 유지'
    def diff(group,person,month,label,old,new,fn=None,why=''):
        if old==new:return
        changes.append((dict(id=len(changes),group=group,person=person,month=month,label=label,
            old=old,new=new,blocked=why or ('' if fn else keep)),fn))
    def groupby(items,field):
        d=defaultdict(list)
        for item in items:d[item[field]].append(item)
        return d
    def fields(x,keys):return {k:x[k] for k in keys}
    def describe(x,labels):
        def display(k,v):
            if k not in ('degree','official_program','kind','status','pooling','requires_assignment'):return v or '—'
            if k in ('pooling','requires_assignment'):return '적용' if v else '해제'
            return {'MASTER':'석사','DOCTOR':'박사','INTEGRATED':'석박통합','PLANNED':'계획','ACTIVE':'진행 중',
                    'COMPLETED':'완료','NATIONAL':'국가과제','COMPANY':'기업과제','OTHER':'기타'}.get(v,v or '—')
        return ' · '.join(f'{label} {display(k,x[k])}' for k,label in labels.items())
    persons={};projects={};sources={}
    names={p['id']:p['name'] for p in a['people']}
    projects_a={p['id']:p for p in a['projects']}
    sources_a={p['id']:p for p in a['sources']}
    profile=dict(name='이름',department='학과',degree='학위',official_program='과정',admission_date='입학일',
                 graduation_month='졸업월',payroll_start='급여 시작',payroll_end='급여 종료',internship_start='인턴 시작')
    master=dict(name='과제명',sponsor='기관',kind='구분',start_date='시작',end_date='종료',status='상태',requires_assignment='배정',pooling='풀링제',note='비고')
    for table,mapping,title,labels in [('people',persons,'연구원',profile),('projects',projects,'과제',master)]:
        local=groupby(a[table],'name');remote=groupby(b[table],'name')
        byid={r['id']:r for r in a[table]}
        for r in b[table]:
            if r['deleted_at']:continue
            name=r['name']
            same=byid.get(r['id'])
            shared=same and same['created_at']==r['created_at'] and r['created_at']
            matches=local[name]
            item=same if shared else (matches[0] if len(matches)==1 else None)
            if item is None and not matches and len(remote[name])==1:
                if table=='projects':
                    action=partial(add_project,fields(r,master),u)
                    details=describe(r,master)
                else:
                    tracks=[t for t in b['tracks'] if t['researcher_id']==r['id'] and t['status']=='APPROVED']
                    track=tracks[0]['to_track'] if tracks else 'MASTER'
                    action=partial(add_researcher,dict(fields(r,profile),track=track),u) if not r['admission_profile_pending'] else None
                    details=describe(r,profile)+' · 최초 트랙 '+track
                diff(title,name,'','신규 등록 후 다시 비교','미등록',details,action,'' if action else '입학 정보 확인 필요')
                continue
            identity='admission_date' if table=='people' else 'sponsor'
            if (not item or item['deleted_at'] or item['id'] in mapping.values() or
                (not shared and (len(remote[name])!=1 or not r[identity] or item[identity]!=r[identity])) or
                (shared and name!=item['name'] and (matches or not r[identity] or r[identity]!=item[identity] or table=='people'))):
                diff(title,name,'','연결 확인','자동 연결 불가','비교 파일에 존재',None,'중복·삭제 또는 식별 정보 불일치')
                continue
            rid=item['id']
            mapping[r['id']]=rid
            changed={k:label for k,label in labels.items() if r[k]!=item[k]}
            if changed:
                fn=edit_researcher if table=='people' else change_project
                # Keep dependent date pairs together; unrelated edits stay independently selectable.
                bundles=(('admission_date','official_program','degree','internship_start'),('payroll_start','payroll_end')) if table=='people' else (('kind','pooling'),('start_date','end_date','status'))
                for keys in (*bundles,*[(k,) for k in changed]):
                    subset={k:changed.pop(k) for k in keys if k in changed}
                    if not subset:continue
                    diff(title,item['name'],'',' · '.join(subset.values()),describe(item,subset),describe(r,subset),partial(fn,rid,fields(r,subset),u))
            if table=='people' and item['manual_graduated']!=r['manual_graduated']:
                diff(title,name,'','졸업 처리', '졸업' if item['manual_graduated'] else '일반','졸업' if r['manual_graduated'] else '일반',
                     partial(mark_researcher_graduated,rid,{'graduated':bool(r['manual_graduated'])},u))
        for r in a[table]:
            if not r['deleted_at'] and r['id'] not in mapping.values():
                diff(title,r['name'],'','기준에만 존재','등록됨','연결 항목 없음')
    for s in b['sources']:
        if s['project_id'] and s['project_id'] not in projects:continue
        found=[x for x in a['sources'] if (s['project_id'] and x['project_id']==projects[s['project_id']]) or
            (not s['project_id'] and not x['project_id'] and x['kind']==s['kind'])]
        if len(found)==1:sources[s['id']]=found[0]['id']
    def pairs(table,keys):
        def idx(data,incoming):
            d={}
            for x in data[table]:
                if table=='tracks' and x['status']!='APPROVED':continue
                row=x.copy()
                if incoming:
                    for k,mapping in [('researcher_id',persons),('source_id',sources),('project_id',projects)]:
                        if k in row:row[k]=mapping.get(row[k])
                key=tuple(row[k] for k in keys)
                if None in key:continue
                if key in d:raise HTTPException(422,'중복된 항목이 있어 자동 비교할 수 없습니다.')
                d[key]=row
            return d
        left=idx(a,False);right=idx(b,True)
        for key in sorted(left.keys()|right.keys()):
            yield key,left.get(key),right.get(key)
    for (rid,),x,y in pairs('carry',['researcher_id']):
        if not y and rid not in persons.values():continue
        def carry(rid=rid,y=y):
            money(y['shortfall_krw'],True)
            c.execute("""INSERT INTO carryforward_2026_final(researcher_id,shortfall_krw,note,entered_by)
                VALUES(?,?,?,?) ON CONFLICT(researcher_id) DO UPDATE SET shortfall_krw=excluded.shortfall_krw,
                updated_at=CURRENT_TIMESTAMP,entered_by=excluded.entered_by""",(rid,y['shortfall_krw'],str(y['note'] or '')[:500],u['id']))
        diff('이월금',names[rid],'2027','2026년 최종 차액',merge_won(x and x['shortfall_krw']),merge_won(y and y['shortfall_krw']),carry if y else None)
    for (rid,kind,m),x,y in pairs('bases',['researcher_id','kind','start_month']):
        def show(t):return (merge_won(t['amount_krw'])+' · '+(t['end_month'] or '계속')+' '+(t['note'] or '')) if t else '없음'
        diff('개인 기본급',names[rid],m,kind,show(x),show(y),partial(save_base_setting,rid,y,u) if y else None)
    for (rid,m),x,y in pairs('tracks',['researcher_id','from_month']):
        if (x and x['status']!='APPROVED') or (y and y['status']!='APPROVED'):continue
        def show(t):return t['to_track']+' · '+t['action'] if t else '없음'
        fn=partial(request_track,rid,y,u) if y and not x and m>=OPERATIONS_START_MONTH else None
        diff('트랙',names[rid],m,'적용 이력',show(x),show(y),fn,'기존 이력은 연구원 메뉴에서 확인' if y and not fn else '')
    for (pid,rid),x,y in merge_roles(a,b,persons,projects):
        def show(t):return ' / '.join(f"{v['start_month']}~{v['end_month']} {v['role']} {v['note'] or ''}" for v in t) or '없음'
        diff('참여 인력',names[rid],'전체 기간',projects_a[pid]['name'],show(x),show(y),partial(merge_set_roles,c,pid,rid,y,u) if y else None)
    def locked(m):
        v=a['versions'].get(m)
        return '마감·제출 월' if v and v['status']!='DRAFT' else ''
    def revision(m):
        v=best_version(c,m)
        return v['edit_revision'] if v else 0
    for (rid,m),x,y in pairs_for_adjustments(a,b,persons):
        def show(t):return ' / '.join(f"{p['category']} {merge_won(p['amount_krw'])} ({p['reason']})" for p in t) or '없음'
        def adjust(rid=rid,m=m,x=x,y=y):
            for item in x:del_adjustment(item['id'],u)
            for item in sorted(y,key=lambda t:-t['amount_krw']):
                add_adjustment(m,dict(item,researcher_id=rid,expected_edit_revision=revision(m)),u)
        diff('결정액 조정',names[rid],m,'해당 월 조정 내역 전체 교체',show(x),show(y),adjust if y else None,locked(m))
    for (rid,m,sid),x,y in pairs('plans',['researcher_id','month','source_id']):
        src=sources_a[sid]
        why=locked(m)
        if c.execute('SELECT 1 FROM payment_confirmations WHERE researcher_id=? AND month=? AND source_id=? AND amount_krw>0',(rid,m,sid)).fetchone() or (src['project_id'] and c.execute(
            "SELECT 1 FROM irim_current_monthly WHERE researcher_id=? AND project_id=? AND month=? AND (paid_krw>0 OR payment_status='지급')",(rid,src['project_id'],m)).fetchone()):why='지급 확인 완료'
        if c.execute("SELECT 1 FROM payroll_refund_entries WHERE researcher_id=? AND month=? AND source_id=? AND status='COMPLETED'",(rid,m,sid)).fetchone():why='환수 완료 내역 있음'
        def plan(rid=rid,m=m,sid=sid,y=y):
            set_plan(m,dict(researcher_id=rid,source_id=sid,amount_krw=money(y['amount_krw']),expected_edit_revision=revision(m)),u)
        diff('지급 편성',names[rid],m,src['name'],merge_won(x and x['amount_krw']),merge_won(y and y['amount_krw']),plan if y else None,why)
    for (key,),x,y in pairs('refunds',['request_key']):
        p=y or x
        def show(t):return (merge_won(t['amount_krw'])+(' · 완료' if t['status']=='COMPLETED' else ' · 진행 중')+' '+(t['note'] or '')) if t else '없음'
        def refund(x=x,y=y):
            entry=x or create_payroll_refund(y,u)
            if entry['status']!=y['status']:
                set_payroll_refund_status(entry['id'],dict(expected_status=entry['status'],status=y['status']),u)
        why=''
        if x and y and any(x[k]!=y[k] for k in ('researcher_id','month','source_id','amount_krw','note')):why='환수 식별자 충돌'
        if not x and any(all(t[k]==y[k] for k in ('researcher_id','source_id','month','amount_krw')) for t in a['refunds']):why='동일 금액 환수 중복 확인'
        diff('환수',names[p['researcher_id']],p['month'],sources_a[p['source_id']]['name'],show(x),show(y),refund if y else None,why)
    return changes


def merge_roles(a,b,persons,projects):
    def index(data,src):
        d=defaultdict(list)
        for t in data['roles']:
            p,r=t['project_id'],t['researcher_id']
            if src:
                if p not in projects or r not in persons:continue
                p,r=projects[p],persons[r]
            d[p,r].append(t)
        return d
    left=index(a,False);right=index(b,True)
    for key in sorted(left.keys()|right.keys()):
        yield key,*[sorted(t[key],key=lambda x:x['start_month']) for t in (left,right)]


def merge_set_roles(c,pid,rid,items,u):
    c.execute('DELETE FROM assignments WHERE project_id=? AND researcher_id=?',(pid,rid))
    for t in items:
        if t['role']=='LEAD' and c.execute("""SELECT 1 FROM assignments WHERE project_id=? AND role='LEAD'
                AND start_month<=? AND end_month>=?""",(pid,t['end_month'],t['start_month'])).fetchone():
            raise HTTPException(409,'기존 실무책임자와 기간이 겹칩니다. 과제 메뉴에서 확인하세요.')
        add_assignment(pid,dict(t,researcher_id=rid),u)


def pairs_for_adjustments(a,b,persons):
    def index(data,src):
        d=defaultdict(list)
        for t in data['adjustments']:
            rid=t['researcher_id']
            if src:
                if rid not in persons:continue
                rid=persons[rid]
            d[rid,t['month']].append(dict(t,category='GRADUATION_EXCEPTION' if t['graduation_exception'] else t['category']))
        return d
    left=index(a,False);right=index(b,True)
    for key in sorted(left.keys()|right.keys()):
        yield key,*[sorted(t[key],key=lambda x:(x['category'],x['reason'],x['amount_krw'])) for t in (left,right)]


def merge_backup(c,drive_copy):
    stamp=datetime.now(KOREA_TZ).strftime('%Y%m%d_%H%M%S')
    name=f'payroll_before_merge_{stamp}_{secrets.token_hex(4)}.zip'
    if sys.platform=='emscripten':
        # The Drive adapter must acknowledge the persistent copy before entering this transaction.
        if re.fullmatch(r'payroll_before_merge_[0-9_]+[a-f0-9]+\.zip',drive_copy):return 'Google Drive / '+drive_copy
        raise HTTPException(409,'웹 버전의 백업 모듈을 먼저 업데이트하세요.')
    try:
        target=write_backup(backup_dir(c)/name)
        with zipfile.ZipFile(target) as z:
            if z.testzip() or z.getinfo('data/payroll.sqlite3').file_size==0:raise ValueError()
        return str(target)
    except Exception:
        raise HTTPException(409,'병합 전 백업을 만들거나 검증할 수 없습니다. 백업 경로와 여유 공간을 확인하세요. 변경 사항은 저장되지 않았습니다.')


def merge_process(blob,u,selected=None,token='',drive_copy=''):
    professor_only(u)
    if len(blob)>_MERGE_LIMIT:raise HTTPException(413,'64MB 이하의 백업이나 DB를 선택하세요.')
    incoming=merge_read(blob)
    applying=selected is not None
    with db(write=applying) as c:
        if not applying:c.execute('BEGIN')
        try:
            changes=merge_changes(c,incoming,u)
            visible=[x for x,fn in changes]
            signature=hashlib.sha256(blob)
            signature.update(json.dumps(visible,sort_keys=True).encode())
            # Include target state so stale previews cannot be replayed after another session writes.
            signature.update(json.dumps(merge_index(c),sort_keys=True).encode())
            signature.update(str(c.execute('SELECT MAX(id) FROM audit_log').fetchone()[0]).encode())
            digest=signature.hexdigest()
        except (TypeError,ValueError,KeyError,OverflowError):
            raise HTTPException(422,'항목 형식이 올바르지 않습니다. 원본 프로그램의 백업인지 확인하세요.')
        if not applying:return dict(rows=visible,token=digest)
        if not token or digest!=token:raise HTTPException(409,'비교 후 데이터가 변경되었습니다. 다시 비교하세요.')
        if not isinstance(selected,list) or not selected or any(type(i)!=int or not 0<=i<len(changes) or visible[i]['blocked'] for i in selected) or len(set(selected))!=len(selected):
            raise HTTPException(422,'선택 항목이 유효하지 않습니다. 다시 비교하세요.')
        backup=merge_backup(c,drive_copy)
        handle=_MERGE_DB.set(c)
        try:
            touched=set()
            for i in sorted(selected):
                row,fn=changes[i]
                try:fn()
                except HTTPException as err:
                    raise HTTPException(409,f"{row['person']} · {row['label']} · {err.detail} 전체 변경을 취소했습니다.")
                if row['group']=='지급 편성':touched.add(row['month'])
            for month in touched:
                for p in combined_view(c,month,best_version(c,month)):
                    if p['national_krw']>p['national_limit_krw'] and any(visible[i]['person']==p['name'] and visible[i]['month']==month for i in selected):
                        raise HTTPException(409,f"{month} {p['name']} 국가과제 한도 초과로 전체 변경을 취소했습니다.")
            if c.execute('PRAGMA foreign_key_check').fetchone():raise HTTPException(409,'연결된 데이터 검증에 실패했습니다.')
            audit(c,u['id'],'allocation.merge',len(selected),dict(backup=Path(backup).name,rows=[visible[i] for i in selected]))
        except (sqlite3.Error,ValueError,TypeError,KeyError,OverflowError):
            raise HTTPException(409,'선택한 항목을 저장할 수 없어 전체 변경을 취소했습니다. 연결 정보와 입력값을 확인하세요.')
        finally:_MERGE_DB.reset(handle)
    return dict(count=len(selected),backup=backup)


@app.post('/api/merge/preview')
def merge_preview(file:UploadFile=File(...),u=Depends(current_user)):
    professor_only(u)
    return merge_process(file.file.read(_MERGE_LIMIT+1),u)


@app.post('/api/merge/apply')
def merge_apply(request:Request,file:UploadFile=File(...),token:str=Form(...),selected:str=Form(...),u=Depends(current_user)):
    professor_only(u)
    try:ids=json.loads(selected)
    except ValueError:raise HTTPException(422,'선택 항목을 확인하세요.')
    if not isinstance(ids,list):raise HTTPException(422,'체크한 항목이 없습니다.')
    return merge_process(file.file.read(_MERGE_LIMIT+1),u,ids,token,request.headers.get('X-Merge-Backup',''))



@app.get('/api/merge/export')
def merge_export(u=Depends(current_user)):
    professor_only(u)
    buf=io.BytesIO()
    with tempfile.TemporaryDirectory() as td:
        path=Path(td)/'payroll_compare.sqlite3'
        with db() as c,closing(sqlite3.connect(path)) as dest:
            c.execute('BEGIN')
            merge_index(c,dest)
            dest.commit()
        with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(path,path.name)
    buf.seek(0)
    return StreamingResponse(buf,media_type='application/zip',headers={
        'Content-Disposition':f'attachment; filename="FEM_compare_{datetime.now(KOREA_TZ):%Y%m%d_%H%M%S}.zip"',
        'Cache-Control':'no-store'})

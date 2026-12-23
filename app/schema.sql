PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
-- Professor-only local build: there are no login accounts or roles.
-- "users" only keeps the display names written into existing history
-- (created_by / actor_id columns); the professor is the single operator.
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, display_name TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS app_settings (
 key TEXT PRIMARY KEY, value TEXT,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- Non-retroactive base-rate periods. Each policy stores all 6 department/track rates.
-- Approved policy rate rows are immutable; only its end date may be shortened
-- transactionally to make room for its approved successor.
CREATE TABLE IF NOT EXISTS salary_policies (
 id INTEGER PRIMARY KEY,
 start_month TEXT NOT NULL,
 end_month TEXT,
 status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED')),
 reason TEXT NOT NULL,
 decision_note TEXT NOT NULL DEFAULT '',
 created_by INTEGER REFERENCES users(id),
 reviewed_by INTEGER REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 reviewed_at TEXT,
 CHECK(length(start_month)=7 AND substr(start_month,5,1)='-'),
 CHECK(end_month IS NULL OR end_month>=start_month)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_salary_policy_start_approved
 ON salary_policies(start_month) WHERE status='APPROVED';
CREATE UNIQUE INDEX IF NOT EXISTS ux_salary_policy_one_pending
 ON salary_policies(status) WHERE status='PENDING';
CREATE TABLE IF NOT EXISTS salary_policy_rates (
 policy_id INTEGER NOT NULL REFERENCES salary_policies(id) ON DELETE RESTRICT,
 department TEXT NOT NULL CHECK(department IN ('EE','IE')),
 track TEXT NOT NULL CHECK(track IN ('MASTER','LINKED_MASTER','DOCTOR')),
 base_krw INTEGER NOT NULL CHECK(base_krw > 0 AND base_krw < 10000000000),
 PRIMARY KEY(policy_id,department,track)
);
CREATE TRIGGER IF NOT EXISTS freeze_salary_rates_update BEFORE UPDATE ON salary_policy_rates
 WHEN (SELECT status FROM salary_policies WHERE id=OLD.policy_id) != 'PENDING'
 BEGIN SELECT RAISE(ABORT,'salary_rate_immutable'); END;
CREATE TRIGGER IF NOT EXISTS freeze_salary_rates_delete BEFORE DELETE ON salary_policy_rates
 WHEN (SELECT status FROM salary_policies WHERE id=OLD.policy_id) != 'PENDING'
 BEGIN SELECT RAISE(ABORT,'salary_rate_immutable'); END;
CREATE TRIGGER IF NOT EXISTS freeze_salary_rates_insert BEFORE INSERT ON salary_policy_rates
 WHEN (SELECT status FROM salary_policies WHERE id=NEW.policy_id) != 'PENDING'
 BEGIN SELECT RAISE(ABORT,'salary_rate_immutable'); END;
CREATE TRIGGER IF NOT EXISTS freeze_salary_policy_delete BEFORE DELETE ON salary_policies
 WHEN OLD.status='APPROVED'
 BEGIN SELECT RAISE(ABORT,'salary_policy_immutable'); END;
CREATE TRIGGER IF NOT EXISTS freeze_salary_policy_update BEFORE UPDATE ON salary_policies
 WHEN OLD.status='APPROVED' AND (
   NEW.status!=OLD.status OR NEW.start_month!=OLD.start_month
   OR NEW.reason!=OLD.reason OR NEW.created_by IS NOT OLD.created_by
   OR NEW.reviewed_by IS NOT OLD.reviewed_by OR NEW.reviewed_at IS NOT OLD.reviewed_at
   OR NEW.decision_note IS NOT OLD.decision_note
   OR (NEW.end_month IS NOT OLD.end_month AND (
        NEW.end_month IS NULL OR NEW.end_month<OLD.start_month
        OR (OLD.end_month IS NOT NULL AND NEW.end_month>OLD.end_month))))
 BEGIN SELECT RAISE(ABORT,'salary_policy_immutable'); END;

CREATE TABLE IF NOT EXISTS researchers (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL,
 department TEXT NOT NULL CHECK(department IN ('EE','IE')),
 degree TEXT NOT NULL CHECK(degree IN ('MASTER','DOCTOR')),
 admission_date TEXT, expected_graduation TEXT, graduation_month TEXT, payroll_start TEXT NOT NULL DEFAULT '2026-09',
 payroll_end TEXT, archived INTEGER NOT NULL DEFAULT 0, manual_graduated INTEGER NOT NULL DEFAULT 0 CHECK(manual_graduated IN (0,1)), deleted_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 birth_date TEXT, official_program TEXT
);
CREATE TABLE IF NOT EXISTS track_changes (
 id INTEGER PRIMARY KEY, researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 from_month TEXT NOT NULL, to_track TEXT NOT NULL CHECK(to_track IN ('MASTER','LINKED_MASTER','DOCTOR')),
 action TEXT NOT NULL CHECK(action IN ('SET','WITHDRAW')),
 status TEXT NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED')),
 reason TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
 decided_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_track_researcher_month ON track_changes(researcher_id,from_month);
CREATE TABLE IF NOT EXISTS legacy_months (
 id INTEGER PRIMARY KEY, researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 month TEXT NOT NULL, track TEXT NOT NULL CHECK(track IN ('MASTER','LINKED_MASTER','DOCTOR')),
 department TEXT NOT NULL CHECK(department IN ('EE','IE')),
 confirmed_base_krw INTEGER, origin_note TEXT NOT NULL,
 UNIQUE(researcher_id,month)
);
CREATE TABLE IF NOT EXISTS projects (
 id INTEGER PRIMARY KEY, sponsor TEXT NOT NULL, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('NATIONAL','COMPANY','OTHER')),
 start_date TEXT NOT NULL, end_date TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('PLANNED','ACTIVE','COMPLETED')) DEFAULT 'PLANNED',
 requires_assignment INTEGER NOT NULL DEFAULT 1 CHECK(requires_assignment IN (0,1)),
 note TEXT DEFAULT '', deleted_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 CHECK(start_date <= end_date)
);
-- Explicit project iRIMS recipients; distinct from payroll role assignments.
CREATE TABLE IF NOT EXISTS project_irim_recipients (
 project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
 researcher_id INTEGER NOT NULL REFERENCES researchers(id) ON DELETE CASCADE,
 selected_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
 selected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(project_id,researcher_id)
);
CREATE TABLE IF NOT EXISTS assignments (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 role TEXT NOT NULL CHECK(role IN ('LEAD','PARTICIPANT','INTERN')),
 start_month TEXT NOT NULL, end_month TEXT NOT NULL,
 note TEXT DEFAULT '', created_by INTEGER NOT NULL REFERENCES users(id),
 CHECK(start_month <= end_month)
);
CREATE INDEX IF NOT EXISTS idx_assignment_month ON assignments(project_id,start_month,end_month);
CREATE TABLE IF NOT EXISTS sources (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('NATIONAL','COMPANY','OTHER','INSTITUTION','BK','STIPEND')),
 project_id INTEGER UNIQUE REFERENCES projects(id),
 CHECK((kind IN ('NATIONAL','COMPANY','OTHER') AND project_id IS NOT NULL) OR
       (kind IN ('INSTITUTION','BK','STIPEND') AND project_id IS NULL))
);
CREATE TABLE IF NOT EXISTS month_versions (
 id INTEGER PRIMARY KEY, month TEXT NOT NULL, revision INTEGER NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('DRAFT','SUBMITTED','APPROVED','REJECTED','SUPERSEDED')) DEFAULT 'DRAFT',
 edit_revision INTEGER NOT NULL DEFAULT 0,
 based_on_id INTEGER REFERENCES month_versions(id), created_by INTEGER NOT NULL REFERENCES users(id),
 submitted_by INTEGER REFERENCES users(id), reviewed_by INTEGER REFERENCES users(id),
 note TEXT DEFAULT '', variance_reason TEXT DEFAULT '',
 salary_snapshot TEXT, snapshot_hash TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, submitted_at TEXT, reviewed_at TEXT,
 UNIQUE(month,revision)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_open_month ON month_versions(month) WHERE status IN ('DRAFT','SUBMITTED');
CREATE TABLE IF NOT EXISTS plans (
 id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES month_versions(id),
 researcher_id INTEGER NOT NULL REFERENCES researchers(id), source_id INTEGER NOT NULL REFERENCES sources(id),
 amount_krw INTEGER NOT NULL CHECK(amount_krw>=0),
 UNIQUE(version_id,researcher_id,source_id)
);
CREATE TABLE IF NOT EXISTS adjustments (
 id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES month_versions(id),
 researcher_id INTEGER NOT NULL REFERENCES researchers(id), amount_krw INTEGER NOT NULL,
 category TEXT NOT NULL CHECK(category IN ('BONUS','ASSISTANT','OTHER')),
 reason TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
 graduation_exception INTEGER NOT NULL DEFAULT 0 CHECK(graduation_exception IN (0,1))
);
CREATE TABLE IF NOT EXISTS registrations (
 id INTEGER PRIMARY KEY, month TEXT NOT NULL, researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 source_id INTEGER NOT NULL REFERENCES sources(id), amount_krw INTEGER NOT NULL CHECK(amount_krw>=0),
 updated_by INTEGER NOT NULL REFERENCES users(id), evidence_file_id INTEGER REFERENCES project_files(id),
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(month,researcher_id,source_id)
);
CREATE TABLE IF NOT EXISTS registration_events (
 id INTEGER PRIMARY KEY, month TEXT NOT NULL, researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 source_id INTEGER NOT NULL REFERENCES sources(id), old_amount_krw INTEGER,
 new_amount_krw INTEGER NOT NULL CHECK(new_amount_krw>=0),
 evidence_file_id INTEGER REFERENCES project_files(id),
 actor_id INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS payment_confirmations (
 id INTEGER PRIMARY KEY, month TEXT NOT NULL, researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 source_id INTEGER NOT NULL REFERENCES sources(id), amount_krw INTEGER NOT NULL CHECK(amount_krw>=0),
 evidence_file_id INTEGER REFERENCES project_files(id), note TEXT NOT NULL,
 confirmed_by INTEGER NOT NULL REFERENCES users(id), confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS project_files (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 original_name TEXT NOT NULL, storage_name TEXT NOT NULL, mime TEXT NOT NULL, size_bytes INTEGER NOT NULL,
 file_kind TEXT NOT NULL DEFAULT 'OTHER' CHECK(file_kind IN ('OTHER','PROJECT_INFO','REGISTRATION','PAYMENT_PROOF')),
 sha256 TEXT NOT NULL, uploaded_by INTEGER REFERENCES users(id),
 uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- iRIMS per-project, per-researcher monthly exports. Every upload is immutable evidence.
-- Current records are the latest complete snapshot for each project+researcher.
CREATE TABLE IF NOT EXISTS irim_import_batches (
 id INTEGER PRIMARY KEY,
 project_id INTEGER NOT NULL REFERENCES projects(id),
 researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 file_id INTEGER NOT NULL REFERENCES project_files(id),
 file_sha256 TEXT NOT NULL,
 month_from TEXT NOT NULL, month_to TEXT NOT NULL,
 row_count INTEGER NOT NULL CHECK(row_count > 0),
 imported_by INTEGER NOT NULL REFERENCES users(id),
 imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 memo TEXT NOT NULL DEFAULT '',
 UNIQUE(project_id,researcher_id,file_sha256)
);
CREATE INDEX IF NOT EXISTS idx_irim_batch_subject ON irim_import_batches(project_id,researcher_id,id);
CREATE TABLE IF NOT EXISTS irim_preview_tokens (
 token_hash TEXT PRIMARY KEY,
 user_id INTEGER NOT NULL REFERENCES users(id),
 project_id INTEGER NOT NULL REFERENCES projects(id),
 researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 file_sha256 TEXT NOT NULL,
 prior_batch_id INTEGER NOT NULL DEFAULT 0,
 expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS irim_monthly_rows (
 id INTEGER PRIMARY KEY,
 batch_id INTEGER NOT NULL REFERENCES irim_import_batches(id),
 month TEXT NOT NULL,
 payment_status TEXT NOT NULL,
 income_type TEXT,
 participation_rate REAL,
 paid_krw INTEGER CHECK(paid_krw >= 0),
 scheduled_krw INTEGER CHECK(scheduled_krw >= 0),
 retirement_scheduled_krw INTEGER CHECK(retirement_scheduled_krw >= 0),
 retirement_paid_krw INTEGER CHECK(retirement_paid_krw >= 0),
 retirement_status TEXT,
 excluded TEXT,
 refund_target TEXT,
 payroll_item TEXT,
 retirement_item TEXT,
 legal_contribution_item TEXT,
 source_row INTEGER NOT NULL,
 UNIQUE(batch_id,month)
);
CREATE INDEX IF NOT EXISTS idx_irim_rows_batch_month ON irim_monthly_rows(batch_id,month);
CREATE VIEW IF NOT EXISTS irim_current_monthly AS
 SELECT b.project_id,b.researcher_id,b.file_id,b.id batch_id,b.imported_at,r.*
 FROM irim_import_batches b JOIN irim_monthly_rows r ON r.batch_id=b.id
 WHERE b.id=(SELECT MAX(b2.id) FROM irim_import_batches b2
             WHERE b2.project_id=b.project_id AND b2.researcher_id=b.researcher_id);

CREATE TABLE IF NOT EXISTS change_requests (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 researcher_id INTEGER NOT NULL REFERENCES researchers(id), month TEXT NOT NULL,
 requested_krw INTEGER NOT NULL CHECK(requested_krw>=0),
 registered_at_request_krw INTEGER, status TEXT NOT NULL CHECK(status IN
 ('SUBMITTED','DISPUTED','APPROVED','IN_PROGRESS','COMPLETED','REJECTED')) DEFAULT 'SUBMITTED',
 reason TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
 decision_by INTEGER REFERENCES users(id), evidence_file_id INTEGER REFERENCES project_files(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS request_comments (
 id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES change_requests(id),
 author_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS refund_cases (
 id INTEGER PRIMARY KEY, researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 month TEXT NOT NULL, source_id INTEGER REFERENCES sources(id),
 case_type TEXT NOT NULL CHECK(case_type IN ('TRACK_WITHDRAWAL','PAID_CHANGE')),
 trigger_id INTEGER, expected_krw INTEGER NOT NULL CHECK(expected_krw>=0),
 confirmed_refunded_krw INTEGER NOT NULL DEFAULT 0 CHECK(confirmed_refunded_krw>=0),
 status TEXT NOT NULL CHECK(status IN ('REVIEW','APPROVED','PARTIAL','COMPLETED','CANCELLED')) DEFAULT 'REVIEW',
 reason TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(case_type,trigger_id,month,source_id)
);
CREATE TABLE IF NOT EXISTS audit_log (
 id INTEGER PRIMARY KEY, actor_id INTEGER REFERENCES users(id), operation TEXT NOT NULL,
 target TEXT NOT NULL, detail_json TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TRIGGER IF NOT EXISTS immutable_plans_update BEFORE UPDATE ON plans
 WHEN (SELECT status FROM month_versions WHERE id=OLD.version_id) != 'DRAFT'
 BEGIN SELECT RAISE(ABORT,'plans_locked'); END;
CREATE TRIGGER IF NOT EXISTS immutable_plans_delete BEFORE DELETE ON plans
 WHEN (SELECT status FROM month_versions WHERE id=OLD.version_id) != 'DRAFT'
 BEGIN SELECT RAISE(ABORT,'plans_locked'); END;
CREATE TRIGGER IF NOT EXISTS immutable_plans_insert BEFORE INSERT ON plans
 WHEN (SELECT status FROM month_versions WHERE id=NEW.version_id) != 'DRAFT'
 BEGIN SELECT RAISE(ABORT,'plans_locked'); END;
CREATE TRIGGER IF NOT EXISTS immutable_adjustments_update BEFORE UPDATE ON adjustments
 WHEN (SELECT status FROM month_versions WHERE id=OLD.version_id) != 'DRAFT'
 BEGIN SELECT RAISE(ABORT,'adjustments_locked'); END;
CREATE TRIGGER IF NOT EXISTS immutable_adjustments_delete BEFORE DELETE ON adjustments
 WHEN (SELECT status FROM month_versions WHERE id=OLD.version_id) != 'DRAFT'
 BEGIN SELECT RAISE(ABORT,'adjustments_locked'); END;
CREATE TRIGGER IF NOT EXISTS immutable_adjustments_insert BEFORE INSERT ON adjustments
 WHEN (SELECT status FROM month_versions WHERE id=NEW.version_id) != 'DRAFT'
 BEGIN SELECT RAISE(ABORT,'adjustments_locked'); END;

CREATE UNIQUE INDEX IF NOT EXISTS ux_payment_proof_unique ON payment_confirmations(month,researcher_id,source_id,evidence_file_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_refund_no_source ON refund_cases(case_type,trigger_id,month) WHERE source_id IS NULL;

-- v0.1.7: professor's optional correction instructions, never a salary approval gate.
CREATE TABLE IF NOT EXISTS professor_instructions (
 id INTEGER PRIMARY KEY,
 project_id INTEGER REFERENCES projects(id),
 researcher_id INTEGER REFERENCES researchers(id),
 month TEXT,
 body TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','IN_PROGRESS','DONE')),
 created_by INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_professor_instructions_status ON professor_instructions(status,id);
CREATE TABLE IF NOT EXISTS instruction_comments (
 id INTEGER PRIMARY KEY, instruction_id INTEGER NOT NULL REFERENCES professor_instructions(id),
 author_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 2026-01 through 2026-08 have already been handled outside the program.
-- Store ONLY the cumulative decided-minus-paid difference, never synthetic monthly pay.
-- Positive means underpaid (additional funding is needed); negative means overpaid.
CREATE TABLE IF NOT EXISTS opening_settlements_2026 (
 researcher_id INTEGER PRIMARY KEY REFERENCES researchers(id) ON DELETE RESTRICT,
 shortfall_krw INTEGER NOT NULL CHECK(shortfall_krw BETWEEN -100000000000 AND 100000000000),
 note TEXT NOT NULL DEFAULT '',
 edited_by INTEGER NOT NULL REFERENCES users(id),
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- v0.2.9: informational manager reports (not approval requests).
CREATE TABLE IF NOT EXISTS manager_reports (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
 project_id INTEGER REFERENCES projects(id), researcher_id INTEGER REFERENCES researchers(id),
 month TEXT, status TEXT NOT NULL DEFAULT 'NEW' CHECK(status IN ('NEW','REVIEWED')),
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS manager_report_comments (
 id INTEGER PRIMARY KEY, report_id INTEGER NOT NULL REFERENCES manager_reports(id),
 author_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- v0.3.0: post-change professor feedback; actions are already effective.
CREATE TABLE IF NOT EXISTS change_log_reviews (
 audit_id INTEGER PRIMARY KEY REFERENCES audit_log(id) ON DELETE RESTRICT,
 status TEXT NOT NULL CHECK(status IN ('PENDING','ACCEPTED','REVISE','INFO')) DEFAULT 'PENDING',
 reviewer_id INTEGER REFERENCES users(id), feedback TEXT NOT NULL DEFAULT '',
 reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS change_log_comments (
 id INTEGER PRIMARY KEY, audit_id INTEGER NOT NULL REFERENCES audit_log(id),
 author_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_change_log_reviews_status ON change_log_reviews(status,audit_id);
CREATE INDEX IF NOT EXISTS ix_change_log_comments ON change_log_comments(audit_id,id);


-- v0.3.1: 2027 onward payroll review requests are the primary professor workflow.
-- Audit log remains for historical reference, not approval.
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

-- Per-user dashboard confirmation. Confirmation never deletes underlying cases.
CREATE TABLE IF NOT EXISTS notification_acknowledgements (
  user_id INTEGER NOT NULL REFERENCES users(id),
  notice_key TEXT NOT NULL,
  acknowledged_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(user_id,notice_key)
);

-- Final signed 2026 Jan-Dec net underpayment, manually carried into 2027.
-- Distinct from the legacy opening_settlements_2026 (Jan-Aug only).
CREATE TABLE IF NOT EXISTS carryforward_2026_final (
  researcher_id INTEGER PRIMARY KEY REFERENCES researchers(id),
  shortfall_krw INTEGER NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  entered_by INTEGER NOT NULL REFERENCES users(id),
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- v0.3.22: Semester batch presets, staged reimbursement/repayment workflow,
-- deduplicated actionable notifications. Never rewrite historical paid evidence.
CREATE TABLE IF NOT EXISTS semester_batch_runs (
 id INTEGER PRIMARY KEY, semester TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, entry_count INTEGER NOT NULL,
 from_month TEXT NOT NULL,to_month TEXT NOT NULL,summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS refund_workflows (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 researcher_id INTEGER NOT NULL REFERENCES researchers(id), reason TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('IN_PROGRESS','APPLIED','COMPLETED','CANCELLED')) DEFAULT 'IN_PROGRESS',
 requested_by INTEGER NOT NULL REFERENCES users(id),requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 application_by INTEGER REFERENCES users(id),application_at TEXT,
 application_note TEXT,completed_by INTEGER REFERENCES users(id),completed_at TEXT,
 completion_note TEXT,cancelled_at TEXT
);
CREATE TABLE IF NOT EXISTS refund_workflow_items (
 id INTEGER PRIMARY KEY,workflow_id INTEGER NOT NULL REFERENCES refund_workflows(id),
 month TEXT NOT NULL,amount_krw INTEGER NOT NULL CHECK(amount_krw>0),
 UNIQUE(workflow_id,month)
);
CREATE TABLE IF NOT EXISTS refund_workflow_events (
 id INTEGER PRIMARY KEY,workflow_id INTEGER NOT NULL REFERENCES refund_workflows(id),
 event_type TEXT NOT NULL, actor_id INTEGER NOT NULL REFERENCES users(id),
 detail TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS action_notifications (
 id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),
 topic_key TEXT NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,
 tab TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 acknowledged_at TEXT,UNIQUE(user_id,topic_key)
);
CREATE INDEX IF NOT EXISTS idx_refund_workflow_subject ON refund_workflows(project_id,researcher_id,status);
CREATE INDEX IF NOT EXISTS idx_action_notices_user ON action_notifications(user_id,acknowledged_at);


-- Records entered directly by the professor, one payroll month and source per entry.
CREATE TABLE IF NOT EXISTS payroll_refunds (
 id INTEGER PRIMARY KEY,
 researcher_id INTEGER NOT NULL REFERENCES researchers(id),
 source_id INTEGER NOT NULL REFERENCES sources(id),
 month TEXT NOT NULL,
 amount_krw INTEGER NOT NULL CHECK(amount_krw>0),
 note TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'IN_PROGRESS' CHECK(status IN ('IN_PROGRESS','COMPLETED')),
 request_key TEXT NOT NULL UNIQUE,
 created_by INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 completed_at TEXT
);
CREATE INDEX IF NOT EXISTS payroll_refunds_month_status ON payroll_refunds(month,status);
CREATE VIEW IF NOT EXISTS payroll_refund_entries AS
 SELECT 'DIRECT' origin,d.id,d.researcher_id,d.source_id,d.month,d.amount_krw,d.note,d.status,
        d.completed_at,s.name source_name,s.kind source_kind
 FROM payroll_refunds d JOIN sources s ON s.id=d.source_id
 UNION ALL
 SELECT 'LEGACY',i.id,w.researcher_id,s.id,i.month,i.amount_krw,w.reason,
        CASE w.status WHEN 'APPLIED' THEN 'IN_PROGRESS' ELSE w.status END,
        w.completed_at,COALESCE(s.name,p.name),COALESCE(s.kind,p.kind)
 FROM refund_workflows w JOIN refund_workflow_items i ON w.id=i.workflow_id
 JOIN projects p ON p.id=w.project_id LEFT JOIN sources s ON s.project_id=p.id;

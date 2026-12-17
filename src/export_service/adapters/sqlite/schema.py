"""The service's schema, as numbered migrations. Later tickets append to this list; never edit a released one."""

from export_service.adapters.sqlite.migrations import Migration

MIGRATIONS: list[Migration] = [
    Migration(
        1,
        """
        CREATE TABLE accounts (
            id                   INTEGER PRIMARY KEY,
            username             TEXT    NOT NULL UNIQUE COLLATE NOCASE,
            source               TEXT    NOT NULL CHECK (source IN ('local', 'ldap')),
            status               TEXT    NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'disabled')),
            role                 TEXT             CHECK (role IN ('admin', 'user')),
            display_name         TEXT,
            email                TEXT,
            password_hash        TEXT,
            must_change_password INTEGER NOT NULL DEFAULT 0,
            created_at           TEXT    NOT NULL,
            last_login_at        TEXT
        );

        CREATE TABLE audit_log (
            id               INTEGER PRIMARY KEY,
            ts               TEXT    NOT NULL,
            actor_account_id INTEGER REFERENCES accounts (id),
            action           TEXT    NOT NULL,
            target_type      TEXT,
            target_id        INTEGER,
            details          TEXT    NOT NULL DEFAULT '{}'
        );
        CREATE INDEX audit_log_ts ON audit_log (ts);
        """,
    ),
    Migration(
        2,
        """
        ALTER TABLE accounts ADD COLUMN requested_at TEXT;
        ALTER TABLE accounts ADD COLUMN decided_by INTEGER REFERENCES accounts (id);
        ALTER TABLE accounts ADD COLUMN decided_at TEXT;
        CREATE INDEX accounts_status ON accounts (status);
        """,
    ),
    Migration(
        3,
        """
        CREATE TABLE definitions (
            id                INTEGER PRIMARY KEY,
            name              TEXT    NOT NULL COLLATE NOCASE,
            description       TEXT    NOT NULL DEFAULT '',
            connection_name   TEXT    NOT NULL,
            sql_text          TEXT    NOT NULL,
            output_xlsx       INTEGER NOT NULL,
            output_json       INTEGER NOT NULL,
            template_blob     BLOB,
            template_filename TEXT,
            template_sha256   TEXT,
            target_sheet      TEXT,
            start_cell        TEXT    NOT NULL DEFAULT 'A1',
            write_headers     INTEGER NOT NULL DEFAULT 0,
            rows_per_sheet    INTEGER NOT NULL DEFAULT 1000000,
            created_by        INTEGER REFERENCES accounts (id),
            created_at        TEXT    NOT NULL,
            updated_by        INTEGER REFERENCES accounts (id),
            updated_at        TEXT    NOT NULL,
            deleted_at        TEXT,
            deleted_by        INTEGER REFERENCES accounts (id)
        );
        -- Names are unique among Definitions that aren't deleted.
        CREATE UNIQUE INDEX definitions_live_name ON definitions (name) WHERE deleted_at IS NULL;
        """,
    ),
    Migration(
        4,
        """
        -- The Job Log. Columns for Schedules and Ramp Tests arrive with their tickets.
        CREATE TABLE jobs (
            id                       INTEGER PRIMARY KEY,
            kind                     TEXT    NOT NULL,
            definition_id            INTEGER NOT NULL REFERENCES definitions (id),
            definition_snapshot      TEXT    NOT NULL,
            params                   TEXT    NOT NULL,
            requested_by             INTEGER REFERENCES accounts (id),
            row_limit                INTEGER,
            status                   TEXT    NOT NULL,
            stage                    TEXT    NOT NULL,
            error_type               TEXT,
            error_message            TEXT,
            queued_at                TEXT    NOT NULL,
            started_at               TEXT,
            finished_at              TEXT,
            "rows"                   INTEGER,
            "columns"                INTEGER,
            sheets                   INTEGER,
            fetch_ms                 INTEGER,
            xlsx_ms                  INTEGER,
            json_ms                  INTEGER,
            peak_rss_bytes           INTEGER,
            memory_cap_bytes         INTEGER,
            rows_done_at_failure     INTEGER,
            xlsx_bytes               INTEGER,
            json_bytes               INTEGER,
            host_total_mem           INTEGER,
            host_avail_mem_at_start  INTEGER,
            concurrent_jobs_at_start INTEGER,
            worker_pid               INTEGER,
            fetch_method             TEXT,
            cleaning_counts          TEXT,
            retry_of_job_id          INTEGER REFERENCES jobs (id)
        );
        CREATE INDEX jobs_definition ON jobs (definition_id, id);
        CREATE INDEX jobs_requested_by ON jobs (requested_by, id);
        CREATE INDEX jobs_status ON jobs (status);
        """,
    ),
    Migration(
        5,
        """
        -- Each Job's progress and memory timeline, sampled about once a second.
        CREATE TABLE job_events (
            id        INTEGER PRIMARY KEY,
            job_id    INTEGER NOT NULL REFERENCES jobs (id),
            ts        TEXT    NOT NULL,
            stage     TEXT,
            message   TEXT,
            rss_bytes INTEGER,
            rows_done INTEGER
        );
        CREATE INDEX job_events_job ON job_events (job_id, ts);
        CREATE INDEX job_events_ts ON job_events (ts);
        """,
    ),
    Migration(
        6,
        """
        -- Ramp Tests: a Definition run at growing row counts until a resource runs out.
        CREATE TABLE ramp_tests (
            id                  INTEGER PRIMARY KEY,
            definition_id       INTEGER NOT NULL REFERENCES definitions (id),
            definition_snapshot TEXT    NOT NULL,
            params              TEXT    NOT NULL,
            steps               TEXT    NOT NULL,
            memory_cap_bytes    INTEGER NOT NULL,
            narrow_down         INTEGER NOT NULL DEFAULT 0,
            fetch_method        TEXT    NOT NULL,
            status              TEXT    NOT NULL,
            created_by          INTEGER NOT NULL REFERENCES accounts (id),
            started_at          TEXT    NOT NULL,
            finished_at         TEXT,
            last_pass_rows      INTEGER,
            first_fail_rows     INTEGER,
            outcome_text        TEXT,
            is_demo             INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX ramp_tests_definition ON ramp_tests (definition_id, id);
        ALTER TABLE jobs ADD COLUMN ramp_test_id INTEGER REFERENCES ramp_tests (id);
        ALTER TABLE jobs ADD COLUMN ramp_step_no INTEGER;
        CREATE INDEX jobs_ramp_test ON jobs (ramp_test_id, id);
        """,
    ),
    Migration(
        7,
        """
        -- The Template each Ramp Test started with: part of its Snapshot, kept to narrow it down later.
        CREATE TABLE ramp_test_templates (
            ramp_test_id INTEGER PRIMARY KEY REFERENCES ramp_tests (id),
            data         BLOB    NOT NULL
        );
        """,
    ),
    Migration(
        8,
        """
        -- Schedules: at most one per Definition. The poller starts a Scheduled Run when next_run_at is due.
        CREATE TABLE schedules (
            id            INTEGER PRIMARY KEY,
            definition_id INTEGER NOT NULL UNIQUE REFERENCES definitions (id),
            cron_expr     TEXT    NOT NULL,
            enabled       INTEGER NOT NULL DEFAULT 0,
            param_values  TEXT    NOT NULL,
            next_run_at   TEXT,
            last_job_id   INTEGER REFERENCES jobs (id),
            updated_by    INTEGER REFERENCES accounts (id),
            updated_at    TEXT    NOT NULL
        );
        CREATE INDEX schedules_due ON schedules (enabled, next_run_at);
        -- The newest Scheduled Run Output per Definition and type: a file under OUTPUT_DIR (ADR 0004).
        CREATE TABLE latest_outputs (
            definition_id INTEGER NOT NULL REFERENCES definitions (id),
            output_type   TEXT    NOT NULL,
            file_path     TEXT    NOT NULL,
            size_bytes    INTEGER NOT NULL,
            sha256        TEXT    NOT NULL,
            job_id        INTEGER NOT NULL REFERENCES jobs (id),
            produced_at   TEXT    NOT NULL,
            PRIMARY KEY (definition_id, output_type)
        );
        ALTER TABLE jobs ADD COLUMN schedule_id INTEGER REFERENCES schedules (id);
        ALTER TABLE jobs ADD COLUMN is_catch_up INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE jobs ADD COLUMN schedule_edited_by INTEGER REFERENCES accounts (id);
        """,
    ),
    Migration(
        9,
        """
        -- Request metrics: per-minute totals, so the table stays small (spec §10).
        CREATE TABLE http_metrics (
            minute       TEXT    NOT NULL,
            route        TEXT    NOT NULL,
            method       TEXT    NOT NULL,
            status_class TEXT    NOT NULL,
            count        INTEGER NOT NULL,
            total_ms     REAL    NOT NULL,
            max_ms       REAL    NOT NULL,
            PRIMARY KEY (minute, route, method, status_class)
        );
        """,
    ),
]

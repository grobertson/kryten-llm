CREATE TABLE IF NOT EXISTS llm_memory_record (
    bot text NOT NULL,
    room text NOT NULL,
    record_id text NOT NULL,
    ordinal bigint GENERATED ALWAYS AS IDENTITY,
    kind text NOT NULL CHECK (kind IN ('fact', 'episode')),
    revision int NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    expires_at timestamptz NOT NULL,
    state text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'expired', 'erased')),
    PRIMARY KEY (bot, room, record_id)
);
CREATE INDEX IF NOT EXISTS llm_memory_records_page ON llm_memory_record (bot, room, ordinal DESC)
    WHERE state = 'active';
CREATE INDEX IF NOT EXISTS llm_memory_records_expiry ON llm_memory_record (bot, expires_at)
    WHERE state = 'active';

CREATE TABLE IF NOT EXISTS llm_memory_revision (
    bot text NOT NULL,
    room text NOT NULL,
    record_id text NOT NULL,
    revision int NOT NULL,
    content text NOT NULL,
    reason text,
    created_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (bot, room, record_id, revision),
    FOREIGN KEY (bot, room, record_id) REFERENCES llm_memory_record (bot, room, record_id)
);
CREATE TABLE IF NOT EXISTS llm_memory_evidence (
    bot text NOT NULL,
    room text NOT NULL,
    record_id text NOT NULL,
    source_id text NOT NULL,
    quotation text NOT NULL,
    PRIMARY KEY (bot, room, record_id, source_id, quotation),
    FOREIGN KEY (bot, room, record_id) REFERENCES llm_memory_record (bot, room, record_id)
);
CREATE TABLE IF NOT EXISTS llm_memory_subject (
    bot text NOT NULL,
    room text NOT NULL,
    record_id text NOT NULL,
    subject_id text NOT NULL,
    PRIMARY KEY (bot, room, record_id, subject_id),
    FOREIGN KEY (bot, room, record_id) REFERENCES llm_memory_record (bot, room, record_id)
);
CREATE INDEX IF NOT EXISTS llm_memory_subject_erasure ON llm_memory_subject (bot, subject_id);

CREATE TABLE IF NOT EXISTS llm_memory_epoch (
    bot text NOT NULL,
    subject_id text NOT NULL,
    epoch bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (bot, subject_id)
);
CREATE TABLE IF NOT EXISTS llm_memory_retention (
    bot text NOT NULL,
    room text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('fact', 'episode')),
    revision int NOT NULL,
    days int NOT NULL CHECK (days BETWEEN 1 AND 3650),
    PRIMARY KEY (bot, room, kind)
);
CREATE TABLE IF NOT EXISTS llm_memory_operation (
    bot text NOT NULL,
    room text NOT NULL,
    operation_id text NOT NULL,
    digest text NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY (bot, room, operation_id)
);

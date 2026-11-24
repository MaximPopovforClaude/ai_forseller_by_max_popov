ALTER TABLE photo_snaps ADD COLUMN IF NOT EXISTS observed_limit smallint NOT NULL DEFAULT 7;
ALTER TABLE photo_snaps ADD COLUMN IF NOT EXISTS coverage_parent bigint REFERENCES photo_snaps(id);

CREATE UNIQUE INDEX IF NOT EXISTS card_stock_observation
ON card_changes(account_id,nm_id,field,detected_at) WHERE kind='stock_level';

CREATE TABLE IF NOT EXISTS review_point_states (
    account_id int NOT NULL REFERENCES accounts(id), nm_id bigint NOT NULL,
    state text NOT NULL CHECK (state IN ('on','off','paused')),
    observed_at timestamptz NOT NULL, PRIMARY KEY(account_id,nm_id)
);

CREATE TABLE IF NOT EXISTS vis_video_projects (
    project_id int PRIMARY KEY REFERENCES vis_projects(id), revision int NOT NULL DEFAULT 0,
    state text NOT NULL DEFAULT 'idle', stage text NOT NULL DEFAULT '', problem text,
    created_by int REFERENCES users(id), target smallint NOT NULL DEFAULT 1,
    model text NOT NULL DEFAULT 'kling3_0', cover_seconds smallint NOT NULL DEFAULT 5,
    credit_limit numeric NOT NULL DEFAULT 0, reserved numeric NOT NULL DEFAULT 0,
    source_file int REFERENCES vis_files(id), analysis text, brief text,
    scenes jsonb NOT NULL DEFAULT '[]', clips jsonb NOT NULL DEFAULT '{}', final_file text
);


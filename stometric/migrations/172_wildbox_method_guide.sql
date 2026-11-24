CREATE TABLE IF NOT EXISTS wildbox_method_guides (
    workspace_id int PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    revision uuid NOT NULL,
    connection_id text NOT NULL,
    catalog jsonb NOT NULL,
    discovered_at timestamptz NOT NULL DEFAULT now(),
    checks jsonb NOT NULL DEFAULT '{}'
);


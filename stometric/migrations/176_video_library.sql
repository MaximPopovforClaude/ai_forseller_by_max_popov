ALTER TABLE vis_video_projects ADD COLUMN IF NOT EXISTS main_file text;
ALTER TABLE vis_video_projects ADD COLUMN IF NOT EXISTS funnel jsonb;
CREATE TABLE IF NOT EXISTS vis_video_library (
    id bigserial PRIMARY KEY, project_id int NOT NULL REFERENCES vis_projects(id),
    kind text NOT NULL CHECK(kind IN ('cover','main','final')), filename text NOT NULL,
    revision int NOT NULL, saved_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(project_id,kind,filename)
);

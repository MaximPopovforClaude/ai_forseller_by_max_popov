ALTER TABLE vis_projects ADD COLUMN IF NOT EXISTS source_mode text NOT NULL DEFAULT 'legacy';
ALTER TABLE vis_projects ADD COLUMN IF NOT EXISTS source_ids bigint[] NOT NULL DEFAULT '{}';
ALTER TABLE vis_video_projects ADD COLUMN IF NOT EXISTS direct_render boolean NOT NULL DEFAULT false;
ALTER TABLE vis_video_projects ADD COLUMN IF NOT EXISTS total_seconds integer;
ALTER TABLE vis_video_projects ADD COLUMN IF NOT EXISTS script_notes text;

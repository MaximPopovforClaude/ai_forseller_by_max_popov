

ALTER TABLE vis_jobs ADD COLUMN batch_id uuid;
ALTER TABLE vis_jobs ADD COLUMN requested_by integer;
ALTER TABLE vis_jobs ADD COLUMN step_order integer;
ALTER TABLE vis_jobs ADD COLUMN parameters jsonb;
ALTER TABLE vis_jobs ADD COLUMN attempt integer NOT NULL DEFAULT 1;

CREATE INDEX vis_jobs_active_project ON vis_jobs(project_id, step_order)
    WHERE state = 'running';

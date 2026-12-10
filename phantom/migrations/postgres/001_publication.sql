CREATE TABLE phantom_public.events (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    published_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    significance SMALLINT NOT NULL CHECK (significance BETWEEN 0 AND 100),
    payload JSONB NOT NULL
);

CREATE INDEX events_significance_idx ON phantom_public.events (significance DESC, published_at DESC, id);
CREATE INDEX events_category_idx ON phantom_public.events (category, significance DESC, published_at DESC, id);
CREATE INDEX events_published_at_idx ON phantom_public.events (published_at);

CREATE TABLE phantom_public.sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    last_success_at TIMESTAMPTZ NOT NULL
);

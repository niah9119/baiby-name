-- Origin and meaning text per Given Name, in one language per row.
-- English only to start; the language column lets Swedish (or more) be added
-- without a schema change. Most names will have no row at all.
-- At most one row per name and language.

CREATE TABLE name_description (
    id SERIAL PRIMARY KEY,
    given_name_id INTEGER NOT NULL REFERENCES given_name(id),
    language VARCHAR(10) NOT NULL,          -- ISO language code, e.g. 'en', 'sv'
    text TEXT NOT NULL,                     -- the origin and meaning prose; data, not a message key
    source_url VARCHAR(2048),               -- where the text came from
    source_licence VARCHAR(255),            -- licence under which the text may be shown
    reviewed_at TIMESTAMP WITH TIME ZONE,   -- when a human last reviewed the text; null while unreviewed
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_name_description_name_language UNIQUE (given_name_id, language)
);

-- Lookup by name (the name page fetches all languages for one name)
CREATE INDEX idx_name_description_given_name_id ON name_description(given_name_id);
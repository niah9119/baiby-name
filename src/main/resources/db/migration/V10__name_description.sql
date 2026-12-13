-- Origin and meaning text per Given Name, in one language per row.
-- English only to start; the language column lets Swedish (or more) be added
-- without a schema change. Most names will have no row at all.
-- At most one row per name and language.
--
-- Every row is shown to visitors, so source, licence and review time are
-- required: text cannot be stored without its credit, or before a human reviewed it
-- (ADR 0001). Unreviewed drafts stay outside the database.

CREATE TABLE name_description (
    id SERIAL PRIMARY KEY,
    given_name_id INT NOT NULL REFERENCES given_name(id) ON DELETE CASCADE,
    language VARCHAR(10) NOT NULL,          -- ISO language code, e.g. 'en', 'sv'
    text TEXT NOT NULL,                     -- the origin and meaning prose; data, not a message key
    source_url VARCHAR(2048) NOT NULL CHECK (source_url ~ '^https?://'),  -- rendered as a link
    source_licence VARCHAR(255) NOT NULL,   -- licence under which the text may be shown
    reviewed_at TIMESTAMP WITH TIME ZONE NOT NULL,  -- when a human last reviewed the text
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_name_description_name_language UNIQUE (given_name_id, language)  -- also serves lookup by name
);

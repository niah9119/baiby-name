-- Recorded births per Given Name, country and sex, summed over all years.
--
-- The sex filter keeps a name when the selected sexes make up at least a share
-- of its recorded use. Computing that from name_stat means aggregating every
-- yearly row (2.6M with all five countries loaded) on each filter click, which
-- took over a second per query. These totals are one row per name, country and
-- sex (about 160k rows), so the same question is answered in tens of milliseconds.
--
-- Triggers on name_stat keep the totals current within the same transaction, so
-- the pipeline loader and tests need no refresh step. Never write to this table
-- directly: it is derived data.
CREATE TABLE name_sex_total (
    given_name_id INT NOT NULL REFERENCES given_name(id) ON DELETE CASCADE,
    country_id INT NOT NULL REFERENCES country(id) ON DELETE CASCADE,
    sex VARCHAR(10) NOT NULL,
    total BIGINT NOT NULL,
    PRIMARY KEY (given_name_id, country_id, sex)
);

INSERT INTO name_sex_total (given_name_id, country_id, sex, total)
SELECT given_name_id, country_id, sex, SUM(count)
FROM name_stat
GROUP BY given_name_id, country_id, sex;

-- Without statistics the planner assumes a few hundred rows, picks a nested loop
-- and spills the aggregate to disk: 140 ms instead of under 100 on the full data.
ANALYZE name_sex_total;

-- Statement-level, so a bulk insert of many rows costs one aggregate, not one
-- upsert per row. Transition tables need one trigger per event; all three share
-- this function. For an UPDATE the old rows are subtracted and the new added.
CREATE FUNCTION name_sex_total_apply() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('DELETE', 'UPDATE') THEN
        UPDATE name_sex_total t
        SET total = t.total - o.total
        FROM (SELECT given_name_id, country_id, sex, SUM(count) AS total
              FROM old_rows GROUP BY given_name_id, country_id, sex) o
        WHERE t.given_name_id = o.given_name_id
          AND t.country_id = o.country_id
          AND t.sex = o.sex;

        DELETE FROM name_sex_total t
        USING (SELECT DISTINCT given_name_id, country_id, sex FROM old_rows) o
        WHERE t.given_name_id = o.given_name_id
          AND t.country_id = o.country_id
          AND t.sex = o.sex
          AND NOT EXISTS (SELECT 1 FROM name_stat ns
                          WHERE ns.given_name_id = o.given_name_id
                            AND ns.country_id = o.country_id
                            AND ns.sex = o.sex);
    END IF;

    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        INSERT INTO name_sex_total AS t (given_name_id, country_id, sex, total)
        SELECT given_name_id, country_id, sex, SUM(count)
        FROM new_rows
        GROUP BY given_name_id, country_id, sex
        ON CONFLICT (given_name_id, country_id, sex)
        DO UPDATE SET total = t.total + EXCLUDED.total;
    END IF;

    RETURN NULL;
END;
$$;

CREATE TRIGGER name_sex_total_on_insert
    AFTER INSERT ON name_stat
    REFERENCING NEW TABLE AS new_rows
    FOR EACH STATEMENT EXECUTE FUNCTION name_sex_total_apply();

CREATE TRIGGER name_sex_total_on_update
    AFTER UPDATE ON name_stat
    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
    FOR EACH STATEMENT EXECUTE FUNCTION name_sex_total_apply();

CREATE TRIGGER name_sex_total_on_delete
    AFTER DELETE ON name_stat
    REFERENCING OLD TABLE AS old_rows
    FOR EACH STATEMENT EXECUTE FUNCTION name_sex_total_apply();

CREATE FUNCTION name_sex_total_clear() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM name_sex_total;
    RETURN NULL;
END;
$$;

CREATE TRIGGER name_sex_total_on_truncate
    AFTER TRUNCATE ON name_stat
    FOR EACH STATEMENT EXECUTE FUNCTION name_sex_total_clear();

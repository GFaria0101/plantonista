-- The rules that decide whether the automation may act.
-- They are functions with row locks because Alertmanager repeats itself and may
-- deliver the same alert twice at once: only one delivery may win.

CREATE TABLE policy (
    alert        text PRIMARY KEY,
    action       text NOT NULL,
    max_attempts int NOT NULL,
    per          interval NOT NULL,
    settle       interval NOT NULL -- time for monitoring to notice the result
);

INSERT INTO policy VALUES
    ('SiteDown',    'restart_nginx', 2, '10 minutes', '20 seconds'),
    ('LogDiskFull', 'free_disk',     1, '10 minutes', '20 seconds');

CREATE TABLE incidents (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert       text NOT NULL,
    host        text NOT NULL,
    summary     text NOT NULL,
    status      text NOT NULL CHECK (status IN ('acting', 'awaiting_approval', 'rejected', 'escalated', 'closed')),
    fingerprint text, -- drift only: identifies the diff that a person was shown
    outcome     text,
    opened_at   timestamptz NOT NULL DEFAULT now(),
    closed_at   timestamptz
);
CREATE UNIQUE INDEX one_open_incident ON incidents (alert, host) WHERE closed_at IS NULL;

CREATE TABLE actions (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id bigint NOT NULL REFERENCES incidents,
    action      text NOT NULL,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    ok          boolean,
    detail      text,
    counts      boolean NOT NULL DEFAULT true -- against the attempt limit
);

CREATE FUNCTION history(incident bigint) RETURNS text LANGUAGE sql STABLE AS $$
    SELECT coalesce(string_agg(
        format('%s  %s  %s', to_char(started_at AT TIME ZONE 'UTC', 'HH24:MI:SS'), action,
               CASE WHEN finished_at IS NULL THEN 'no answer'
                    WHEN ok THEN 'worked (' || detail || ')'
                    ELSE 'FAILED: ' || detail END),
        E'\n' ORDER BY id), 'none')
    FROM actions WHERE incident_id = incident
$$;

-- Called for every alert that arrives. Decisions: act, escalate, closed, ignore.
CREATE FUNCTION on_alert(p_alert text, p_host text, p_status text, p_summary text)
RETURNS TABLE (decision text, incident_id bigint, alert text, host text, summary text,
               action text, action_id bigint, outcome text, seconds int, history text)
LANGUAGE plpgsql AS $$
#variable_conflict use_column
DECLARE
    i incidents;
    rule policy;
    last actions;
    used int;
    chosen text;
    new_action bigint;
BEGIN
    IF p_status = 'firing' THEN
        INSERT INTO incidents (alert, host, summary, status) VALUES (p_alert, p_host, p_summary, 'acting')
        ON CONFLICT (alert, host) WHERE closed_at IS NULL DO NOTHING;
    END IF;
    SELECT * INTO i FROM incidents x
        WHERE x.alert = p_alert AND x.host = p_host AND x.closed_at IS NULL FOR UPDATE;
    SELECT * INTO rule FROM policy x WHERE x.alert = p_alert;
    SELECT * INTO last FROM actions x WHERE x.incident_id = i.id ORDER BY x.id DESC LIMIT 1;

    IF i.id IS NULL THEN
        chosen := 'ignore';
    ELSIF p_status = 'resolved' THEN
        chosen := 'closed';
        UPDATE incidents x SET status = 'closed', closed_at = now(), outcome =
            CASE WHEN i.status = 'escalated' THEN 'closed after escalation'
                 WHEN last.ok THEN 'fixed automatically'
                 ELSE 'went away without a successful action' END
            WHERE x.id = i.id RETURNING * INTO i;
    ELSIF i.status = 'escalated' THEN
        chosen := 'ignore'; -- a person was called; stay out of the way
    ELSIF last.finished_at IS NULL AND last.started_at > now() - interval '5 minutes' THEN
        chosen := 'ignore'; -- still running; after 5 minutes it counts as lost
    ELSIF last.finished_at > now() - rule.settle THEN
        chosen := 'ignore';
    ELSE
        -- Counted across incidents: a service that keeps coming back and dying
        -- opens a new incident each time and must not restart forever.
        SELECT count(*) INTO used FROM actions a JOIN incidents x ON x.id = a.incident_id
            WHERE x.alert = p_alert AND x.host = p_host AND a.counts AND a.started_at > now() - rule.per;
        IF rule.alert IS NULL OR used >= rule.max_attempts THEN
            chosen := 'escalate';
            UPDATE incidents x SET status = 'escalated' WHERE x.id = i.id;
        ELSE
            chosen := 'act';
            INSERT INTO actions (incident_id, action) VALUES (i.id, rule.action) RETURNING id INTO new_action;
        END IF;
    END IF;

    RETURN QUERY SELECT chosen, i.id, p_alert, p_host, coalesce(i.summary, p_summary), rule.action, new_action,
        i.outcome, extract(epoch FROM now() - i.opened_at)::int, history(i.id);
END $$;

CREATE FUNCTION on_action_finished(p_action bigint, p_ok boolean, p_detail text)
RETURNS TABLE (incident_id bigint, ok boolean, detail text) LANGUAGE sql AS $$
    UPDATE actions SET finished_at = now(), ok = p_ok, detail = left(p_detail, 1000)
    WHERE id = p_action RETURNING incident_id, ok, detail
$$;

-- Called for every server on every audit. Decisions: ask, closed, ignore.
CREATE FUNCTION on_audit(p_host text, p_ok boolean, p_fingerprint text, p_diff text)
RETURNS TABLE (decision text, incident_id bigint, host text, fingerprint text, diff text)
LANGUAGE plpgsql AS $$
#variable_conflict use_column
DECLARE
    i incidents;
    chosen text := 'ignore';
BEGIN
    SELECT * INTO i FROM incidents x
        WHERE x.alert = 'ConfigDrift' AND x.host = p_host AND x.closed_at IS NULL FOR UPDATE;
    IF NOT p_ok OR i.status = 'acting' OR i.fingerprint = p_fingerprint THEN
        NULL; -- server unreachable, being fixed, or a diff that was already shown
    ELSE
        IF i.id IS NOT NULL THEN
            UPDATE incidents x SET status = 'closed', closed_at = now(), outcome =
                CASE WHEN p_fingerprint = '' THEN 'the difference is gone' ELSE 'replaced by a newer diff' END
                WHERE x.id = i.id;
            chosen := 'closed';
        END IF;
        -- An audit that started just before a fix may report it late.
        IF p_fingerprint <> '' AND NOT EXISTS (
            SELECT FROM incidents x WHERE x.host = p_host AND x.fingerprint = p_fingerprint
                AND x.closed_at > now() - interval '1 minute') THEN
            INSERT INTO incidents (alert, host, summary, status, fingerprint)
                VALUES ('ConfigDrift', p_host, 'The configuration differs from the repository',
                        'awaiting_approval', p_fingerprint)
                RETURNING * INTO i;
            chosen := 'ask';
        END IF;
    END IF;
    RETURN QUERY SELECT chosen, i.id, p_host, p_fingerprint, p_diff;
END $$;

-- Called when a person answers, or when nobody does (p_answer is null).
-- Decisions: apply, rejected, expired, late.
CREATE FUNCTION on_answer(p_incident bigint, p_answer text)
RETURNS TABLE (decision text, incident_id bigint, host text, fingerprint text, action_id bigint)
LANGUAGE plpgsql AS $$
#variable_conflict use_column
DECLARE
    i incidents;
    chosen text;
    new_action bigint;
BEGIN
    SELECT * INTO i FROM incidents x WHERE x.id = p_incident FOR UPDATE;
    IF i.status <> 'awaiting_approval' THEN
        chosen := 'late';
    ELSIF p_answer = 'Approve' THEN
        chosen := 'apply';
        UPDATE incidents x SET status = 'acting' WHERE x.id = i.id;
        INSERT INTO actions (incident_id, action) VALUES (i.id, 'apply_config') RETURNING id INTO new_action;
    ELSIF p_answer IS NULL OR p_answer = '' THEN
        chosen := 'expired'; -- closed, so the next audit asks again
        UPDATE incidents x SET status = 'closed', closed_at = now(), outcome = 'nobody answered' WHERE x.id = i.id;
    ELSE
        chosen := 'rejected'; -- stays open, so the same diff is not asked about again
        UPDATE incidents x SET status = 'rejected' WHERE x.id = i.id;
    END IF;
    RETURN QUERY SELECT chosen, i.id, i.host, i.fingerprint, new_action;
END $$;

CREATE FUNCTION on_config_applied(p_action bigint, p_ok boolean, p_detail text)
RETURNS TABLE (incident_id bigint, host text, ok boolean, detail text) LANGUAGE sql AS $$
    WITH done AS (SELECT * FROM on_action_finished(p_action, p_ok, p_detail))
    UPDATE incidents i SET status = 'closed', closed_at = now(),
        -- On failure the next audit finds the drift again and asks again.
        outcome = CASE WHEN p_ok THEN 'fixed after approval' ELSE 'approved, but not applied' END
    FROM done WHERE i.id = done.incident_id
    RETURNING i.id, i.host, done.ok, done.detail
$$;

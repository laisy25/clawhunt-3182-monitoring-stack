-- dev 演示库结构：只造虚构数据，用于让三个面板都有真实曲线。
-- 表数量与死元组刻意造得不均匀，方便验证「膨胀最严重的前 10 张表」面板排序。
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE TABLE IF NOT EXISTS org (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS member_company (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL REFERENCES org (id),
    name text NOT NULL,
    industry text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz
);

CREATE TABLE IF NOT EXISTS space_site (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL REFERENCES org (id),
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS event_log (
    id bigserial PRIMARY KEY,
    org_id uuid NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit_trail (
    id bigserial PRIMARY KEY,
    actor text NOT NULL,
    action text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 12 张业务表，便于「Top 10 膨胀表」有足够多的候选
DO $$
DECLARE
    i integer;
BEGIN
    FOR i IN 1..7 LOOP
        EXECUTE format(
            'CREATE TABLE IF NOT EXISTS biz_%s (id bigserial PRIMARY KEY, org_id uuid NOT NULL, note text, created_at timestamptz NOT NULL DEFAULT now())',
            i
        );
    END LOOP;
END
$$;

INSERT INTO org (name)
SELECT '演示会员空间 ' || g
FROM generate_series(1, 20) AS g
ON CONFLICT DO NOTHING;

INSERT INTO member_company (org_id, name, industry)
SELECT o.id, '示例企业 ' || row_number() OVER (), '制造业'
FROM org o
LIMIT 60;

INSERT INTO space_site (org_id, name)
SELECT o.id, '示例园区 ' || row_number() OVER ()
FROM org o
LIMIT 12;

-- 造死元组：更新后再删除一部分，VACUUM 前即为「膨胀」
INSERT INTO event_log (org_id, payload)
SELECT gen_random_uuid(), jsonb_build_object('i', g)
FROM generate_series(1, 5000) AS g;

UPDATE event_log SET payload = jsonb_build_object('i2', id) WHERE id % 3 = 0;
DELETE FROM event_log WHERE id % 11 = 0;

INSERT INTO audit_trail (actor, action)
SELECT 'tester-' || (g % 50), 'login'
FROM generate_series(1, 500) AS g;

UPDATE audit_trail SET action = 'logout' WHERE id % 4 = 0;
DELETE FROM audit_trail WHERE id % 7 = 0;

DO $$
DECLARE
    i integer;
BEGIN
    FOR i IN 1..7 LOOP
        EXECUTE format(
            'INSERT INTO biz_%s (org_id, note) SELECT gen_random_uuid(), ''row '' || g FROM generate_series(1, %s) AS g',
            i,
            500 * i
        );
    END LOOP;
END
$$;

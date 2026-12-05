-- 只读监控账号：给 postgres_exporter 用（权限最小化）。
-- 口令不写死在本文件：由部署脚本从凭据服务（KMS）取出口令，用 psql 变量注入：
--   psql -v monitor_password="$PG_MONITOR_PASSWORD" -f 01-monitor-role.sql
-- 只负责「建角色 + 授权」，不打印口令，也不具备任何写权限。
-- 幂等：重复执行只会重置口令，不会重复建角色。
SELECT 'CREATE ROLE monitor LOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'monitor')\gexec

ALTER ROLE monitor LOGIN PASSWORD :'monitor_password';

-- pg_monitor 覆盖 pg_stat_activity / pg_stat_replication / pg_stat_database /
-- pg_locks 等统计视图，但不含 pg_read_all_data：看得到统计，看不到业务表内容。
GRANT pg_monitor TO monitor;

-- 只连接、不建对象
GRANT CONNECT ON DATABASE appdb TO monitor;
REVOKE CREATE ON SCHEMA public FROM monitor;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- 慢查询面板需要 pg_stat_statements 的只读视图（扩展由 02-demo-schema.sql 创建）。
-- 扩展还没建时跳过而不是报错：初始化阶段的 postgres 可能只完成了建库、还没跑完 demo schema。
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements') THEN
    EXECUTE 'GRANT SELECT ON pg_stat_statements TO monitor';
  END IF;
END
$$;

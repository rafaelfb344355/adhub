-- Rode UMA vez no Azure Database for PostgreSQL, conectado como o ADMINISTRADOR do servidor
-- no banco "adhub" (criado antes com: az postgres flexible-server db create ... --database-name adhub).
-- O administrador do Azure tem BYPASSRLS: o app NUNCA deve usá-lo. Este papel não tem.
-- Troque a senha por uma forte e guarde-a só no Key Vault.
CREATE ROLE adhub_app LOGIN PASSWORD 'TROQUE-POR-UMA-SENHA-FORTE' NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB;
GRANT CONNECT, TEMPORARY ON DATABASE adhub TO adhub_app;
-- No Azure o schema public pertence a azure_pg_admin: o app precisa poder criar as tabelas nele.
GRANT USAGE, CREATE ON SCHEMA public TO adhub_app;
-- Conferência: deve mostrar f (false) nas duas colunas.
SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'adhub_app';

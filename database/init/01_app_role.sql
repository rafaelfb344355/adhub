-- Executado pelo container do PostgreSQL na primeira inicialização (docker-compose).
-- O app conecta com um papel SEM superusuário e SEM BYPASSRLS: superusuários
-- ignoram Row-Level Security. Troque a senha fora do ambiente de desenvolvimento.
CREATE ROLE adhub_app LOGIN PASSWORD 'adhub_app' NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB;
CREATE DATABASE adhub OWNER adhub_app;

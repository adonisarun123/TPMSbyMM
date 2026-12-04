-- Runs once when the local PostgreSQL container is first created.
-- The test suite uses its own database so it never touches development data.
CREATE DATABASE mmpms_test OWNER mmpms;

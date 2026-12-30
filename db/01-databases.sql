-- n8n keeps its own data in one database. Incidents live in another, so they
-- can be queried, backed up and tested without n8n.
CREATE DATABASE n8n;
CREATE DATABASE plantonista;
\connect plantonista
\ir schema/plantonista.sql

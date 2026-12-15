# PostgreSQL 16 + pgvector, plus the legacy time zone names.
#
# Debian 13 (trixie), which the pgvector image is built on, moved old zone aliases such as
# "Asia/Calcutta" out of `tzdata` into `tzdata-legacy`. Java on Windows in India still reports
# "Asia/Calcutta", and the PostgreSQL JDBC driver sends it at login, so tools such as DBeaver
# failed with: FATAL: invalid value for parameter "TimeZone": "Asia/Calcutta".
FROM pgvector/pgvector:pg16

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata-legacy \
    && rm -rf /var/lib/apt/lists/*

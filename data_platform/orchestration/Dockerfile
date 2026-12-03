# Airflow 3 image + the data platform's own virtual environment.
# Build context is the data_platform folder (see docker-compose.yml).
FROM apache/airflow:3.3.2-python3.12

USER root

# - Java (the distribution's default JRE, 17+) for the PySpark step
# - Microsoft ODBC Driver 18 - needed only to extract from the real SQL Server
#   (TDP_SOURCE=sqlserver). The repository matching the image's Debian version is used.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl gnupg ca-certificates unixodbc default-jre-headless \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && . /etc/os-release \
    && curl -fsSL "https://packages.microsoft.com/config/debian/${VERSION_ID}/prod.list" \
        -o /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && rm -rf /var/lib/apt/lists/*

USER airflow

# Pipeline + dbt in a separate venv so they never conflict with Airflow's own packages
COPY requirements.txt requirements-spark.txt /tmp/
RUN python -m venv /opt/airflow/tdp_venv \
    && /opt/airflow/tdp_venv/bin/pip install --no-cache-dir \
        -r /tmp/requirements.txt -r /tmp/requirements-spark.txt

# The Spark step must run here (TDP_SPARK=on makes a missing Java/PySpark an error, not a skip)
ENV TDP_SPARK=on

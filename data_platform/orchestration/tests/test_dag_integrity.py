"""DAG integrity: the DAG imports cleanly and has the expected shape. Needs Apache Airflow (CI installs it)."""

from pathlib import Path

import pytest

pytest.importorskip("airflow")

from airflow.dag_processing.dagbag import DagBag   # noqa: E402

DAGS = Path(__file__).resolve().parents[1] / "dags"


@pytest.fixture(scope="module")
def dag():
    bag = DagBag(dag_folder=str(DAGS))
    assert bag.import_errors == {}
    return bag.get_dag("telecom_daily_pipeline")


def test_tasks_run_in_pipeline_order(dag):
    order = ["simulate_source", "extract", "generate_cdr", "ingest", "transform", "export", "spark_kpis",
             "quality", "finish"]
    assert {t.task_id for t in dag.tasks} == set(order)
    for upstream, downstream in zip(order, order[1:]):
        assert dag.get_task(upstream).downstream_task_ids == {downstream}


def test_safety_settings(dag):
    assert dag.max_active_runs == 1                         # one DuckDB writer at a time
    assert dag.catchup is False
    assert dag.get_task("finish").trigger_rule == "all_done"
    assert dag.get_task("transform").retries == 0           # failed data tests need a person, not a retry

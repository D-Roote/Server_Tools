import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oci_monitor import docker_metrics as docker
from oci_monitor.monitor import command, connect


class DockerMetricsTest(unittest.TestCase):
    def test_stats_calculation(self):
        row = docker.metrics({
            "cpu_stats": {"system_cpu_usage": 2000, "online_cpus": 2,
                          "cpu_usage": {"total_usage": 250}},
            "precpu_stats": {"system_cpu_usage": 1000, "cpu_usage": {"total_usage": 100}},
            "memory_stats": {"usage": 100, "limit": 200, "stats": {"inactive_file": 30}},
            "networks": {"eth0": {"rx_bytes": 20, "tx_bytes": 10}, "eth1": {"rx_bytes": 5}},
            "blkio_stats": {"io_service_bytes_recursive": [
                {"op": "Read", "value": 5}, {"op": "write", "value": 12},
            ]},
        })
        self.assertEqual(row, {"cpu": 30.0, "memory": 70, "limit": 200, "rx": 25,
                               "tx": 10, "read": 5, "write": 12})

    def test_missing_stats_and_stopped_container(self):
        self.assertTrue(all(value is None for value in docker.metrics({}).values()))
        with patch.object(docker, "docker_get", side_effect=OSError) as request:
            row = docker.read_container({"Id": "a" * 64, "Names": ["/web"]})
        request.assert_called_once_with("/containers/" + "a" * 64 + "/stats?stream=false")
        self.assertEqual(row, {"id": "a" * 12, "name": "web"})

    def test_telegram_list_and_detail(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        rows = [{"id": f"{i:012x}", "name": f"web{i}", **docker.metrics({})}
                for i in range(12)]
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "latest.json"
            snapshot.write_text(json.dumps({"at": 100, "rows": rows}), encoding="utf-8")
            with patch.object(docker, "SNAPSHOT", snapshot):
                self.assertIn("2/2", command(db, "/docker 2", 300))
                self.assertNotIn("web8", command(db, "/docker", 100))
                self.assertIn("web8", command(db, "/docker web8", 100))
                self.assertIn("/docker", command(db, "/help docker", 100))

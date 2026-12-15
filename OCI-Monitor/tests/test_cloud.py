import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from oci_monitor import cloud


class CloudTest(unittest.TestCase):
    def check_result(self, minutes):
        sdk = MagicMock()
        client = sdk.monitoring.MonitoringClient.return_value
        points = [] if minutes is None else [SimpleNamespace(
            timestamp=datetime.now(timezone.utc) - timedelta(minutes=minutes), value=23.5)]
        client.summarize_metrics_data.return_value.data = [SimpleNamespace(aggregated_datapoints=points)]
        with patch.dict("sys.modules", oci=sdk), patch.dict(os.environ, INSTANCE_OCID="instance",
                                                            COMPARTMENT_OCID="compartment"):
            result = cloud.fetch()
        self.assertEqual(client.summarize_metrics_data.call_count, 2)
        calls = sdk.monitoring.models.SummarizeMetricsDataDetails.call_args_list
        self.assertEqual(calls[0].kwargs["query"], 'CpuUtilization[5m]{resourceId="instance"}.mean()')
        return result

    def test_fresh(self):
        ok, message = self.check_result(5)
        self.assertTrue(ok)
        self.assertIn("23.5%", message)

    def test_missing(self):
        ok, message = self.check_result(None)
        self.assertFalse(ok)
        self.assertIn("데이터 없음", message)

    def test_delayed(self):
        ok, message = self.check_result(20)
        self.assertFalse(ok)
        self.assertIn("지연", message)

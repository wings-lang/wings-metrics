from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from threading import Thread
import unittest

import prometheus


def snapshot():
    return {
        "workers": 4, "draining": False, "closed": True, "live_actors": 12, "active_actors": 2,
        "queued_messages": 5, "completed_messages": 2**64 - 1, "failed_messages": 1,
        "rejected_messages": 3, "reactor_wake_writes": 2, "fault_reports_recorded": 1,
        "requests_active": 7, "requests_ready": 1, "requests_replied": 20, "requests_timed_out": 4,
        "requests_cancelled": 2, "requests_failed": 1, "timers_pending": 6, "host_io_inflight": 3,
        "allocator_requested_bytes": 1024, "allocator_usable_bytes": 1280, "allocator_slack_bytes": 256,
        "process_rss_bytes": 4096,
        "handlers": [{"actor": 'A"B', "handler": "foo\\bar\n", "samples": 3, "sum_ns": 3000, "max_ns": 2000}],
        "latencies": {
            name: {"buckets": [1, 0, 1] + [0] * 24 + [1], "count": 3, "sum_ns": 2**64 - 1, "max_ns": 2**63}
            for name in ("ask_lifecycle", "ask_timeout_lag", "execution_slice", "schedule_delay", "gc_pause")
        },
    }


def convert(data):
    return prometheus.convert(BytesIO(json.dumps(data).encode())).decode()


@contextmanager
def serve(handler):
    with HTTPServer((prometheus.LOOPBACK, 0), handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class Vm(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            return self.send_error(404)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.server.data)


class ExportTests(unittest.TestCase):
    def test_metrics_and_handler_labels(self):
        output = convert(snapshot())
        self.assertTrue(output.endswith("\n"))
        for line in (
            "wings_vm_reactor_wake_writes_total 2", "wings_vm_workers 4", "wings_vm_draining 0", "wings_vm_closed 1",
            "wings_vm_completed_messages_total 18446744073709551615", "wings_vm_rejected_messages_total 3",
            "wings_vm_requests_active 7", 'wings_vm_requests_completed_total{outcome="timed_out"} 4',
            "wings_vm_timers_pending 6", "wings_vm_host_io_inflight 3", "wings_vm_fault_reports_total 1", "wings_vm_process_rss_bytes 4096",
            r'wings_vm_handler_execution_seconds_count{actor="A\"B",handler="foo\\bar\n"} 3',
            r'wings_vm_handler_execution_max_seconds{actor="A\"B",handler="foo\\bar\n"} 2e-6',
        ):
            self.assertIn(line, output.splitlines())

    def test_cumulative_buckets_and_exact_seconds(self):
        data = snapshot()
        output = convert(data)
        for field in data["latencies"]:
            name = f"wings_vm_{field}_seconds"
            self.assertIn(f"# TYPE {name} histogram\n", output)
            self.assertIn(f'{name}_bucket{{le="2.56e-7"}} 1\n', output)
            self.assertIn(f'{name}_bucket{{le="1.024e-6"}} 2\n', output)
            self.assertIn(f'{name}_bucket{{le="+Inf"}} 3\n', output)
            self.assertIn(f"{name}_sum 1.8446744073709551615e10\n", output)
            self.assertIn(f"{name}_count 3\n", output)
            self.assertIn(f"{name}_max 9.223372036854775808e9\n", output)

    def test_optional_series_are_omitted(self):
        output = convert(dict(snapshot(), process_rss_bytes=None, handlers=[]))
        self.assertNotIn("process_rss_bytes", output)
        self.assertNotIn("handler_execution", output)

    def test_invalid_snapshot_is_rejected(self):
        for invalid in ({}, {"workers": True}, {"requests_failed": -1}, {"timers_pending": 2**64}, {"closed": 1}):
            with self.assertRaises(ValueError):
                convert(dict(snapshot(), **invalid) if invalid else invalid)
        for invalid in ({"buckets": []}, {"count": 1}):
            data = snapshot()
            data["latencies"]["gc_pause"].update(invalid)
            with self.assertRaises(ValueError):
                convert(data)
        with self.assertRaises(ValueError):
            prometheus.convert(BytesIO(b" " * (prometheus.MAX_BYTES + 1)))

    def test_loopback_scrape_and_upstream_failure(self):
        with serve(Vm) as vm, serve(prometheus.Exporter) as exporter:
            exporter.vm_port = vm.server_port
            vm.data = json.dumps(snapshot()).encode()

            def scrape(path="/metrics", **headers):
                with closing(HTTPConnection(*exporter.server_address, timeout=3)) as client:
                    client.request("GET", path, headers=headers)
                    with client.getresponse() as response:
                        return response.status, response.read(), response.getheader("Content-Type")

            self.assertEqual(scrape(), (200, convert(snapshot()).encode(), "text/plain; version=0.0.4; charset=utf-8"))
            self.assertEqual(scrape("/faults")[0], 404)
            self.assertEqual(scrape(Host="example.org")[0], 403)
            self.assertEqual(scrape(Origin="https://example.org")[0], 403)
            vm.data = b"{}"
            self.assertEqual(scrape()[0], 502)

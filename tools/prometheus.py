import argparse
from contextlib import closing
from decimal import Decimal
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import sys


LOOPBACK = "127.0.0.1"
MAX_BYTES = 4 * 1024 * 1024
GAUGES = (
    "workers", "live_actors", "active_actors", "queued_messages", "requests_active",
    "requests_ready", "timers_pending", "host_io_inflight", "allocator_requested_bytes",
    "allocator_usable_bytes", "allocator_slack_bytes",
)
COUNTERS = ("reactor_wake_writes", "completed_messages", "failed_messages", "rejected_messages")
OUTCOMES = ("replied", "timed_out", "cancelled", "failed")
LATENCIES = {
    "ask_lifecycle": "Time from an ask until its completion is queued for the owner.",
    "ask_timeout_lag": "Time past the deadline when a request was timed out.",
    "execution_slice": "Worker time per handler or slice (sampled 1 in 64).",
    "schedule_delay": "Time from runnable to claimed by a worker (sampled 1 in 16).",
    "gc_pause": "Garbage collection duration, process-wide.",
}


def unsigned(value):
    if type(value) is not int or not 0 <= value < 2**64:
        raise ValueError("expected an unsigned 64-bit integer")
    return value


def seconds(nanos):
    value = Decimal(unsigned(nanos)).scaleb(-9).normalize()
    return format(value, "e").replace("e+", "e")


BOUNDS = [seconds(256 << index) for index in range(27)] + ["+Inf"]


def label(value):
    if not isinstance(value, str):
        raise ValueError("expected a handler label")
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def samples(snapshot):
    for field in GAUGES + ("process_rss_bytes",):
        if field == "process_rss_bytes" and snapshot[field] is None:
            continue
        yield f"# TYPE wings_vm_{field} gauge"
        yield f"wings_vm_{field} {unsigned(snapshot[field])}"
    for field in ("draining", "closed"):
        if not isinstance(snapshot[field], bool):
            raise ValueError(f"expected a boolean for {field}")
        yield f"# TYPE wings_vm_{field} gauge"
        yield f"wings_vm_{field} {int(snapshot[field])}"
    for field in COUNTERS + ("fault_reports_recorded",):
        name = f"wings_vm_{field.removesuffix('_recorded')}_total"
        yield f"# TYPE {name} counter"
        yield f"{name} {unsigned(snapshot[field])}"
    yield "# TYPE wings_vm_requests_completed_total counter"
    for outcome in OUTCOMES:
        value = unsigned(snapshot[f"requests_{outcome}"])
        yield f'wings_vm_requests_completed_total{{outcome="{outcome}"}} {value}'

    for field, help_text in LATENCIES.items():
        name = f"wings_vm_{field}_seconds"
        histogram = snapshot["latencies"][field]
        buckets = histogram["buckets"]
        if not isinstance(buckets, list) or len(buckets) != len(BOUNDS):
            raise ValueError(f"unexpected bucket layout for {field}")
        yield f"# HELP {name} {help_text}"
        yield f"# TYPE {name} histogram"
        cumulative = 0
        for bound, count in zip(BOUNDS, buckets):
            cumulative += unsigned(count)
            yield f'{name}_bucket{{le="{bound}"}} {cumulative}'
        if cumulative != unsigned(histogram["count"]):
            raise ValueError(f"inconsistent bucket counts for {field}")
        yield f"{name}_sum {seconds(histogram['sum_ns'])}"
        yield f"{name}_count {cumulative}"
        yield f"# TYPE {name}_max gauge"
        yield f"{name}_max {seconds(histogram['max_ns'])}"

    handlers = snapshot["handlers"]
    if not isinstance(handlers, list):
        raise ValueError("expected a handler list")
    if handlers:
        yield "# HELP wings_vm_handler_execution_seconds Handler time (sampled 1 in 64)."
        yield "# TYPE wings_vm_handler_execution_seconds summary"
        maxima = []
        for row in handlers:
            labels = f'actor="{label(row["actor"])}",handler="{label(row["handler"])}"'
            yield f"wings_vm_handler_execution_seconds_sum{{{labels}}} {seconds(row['sum_ns'])}"
            yield f"wings_vm_handler_execution_seconds_count{{{labels}}} {unsigned(row['samples'])}"
            maxima.append(f"wings_vm_handler_execution_max_seconds{{{labels}}} {seconds(row['max_ns'])}")
        yield "# TYPE wings_vm_handler_execution_max_seconds gauge"
        yield from maxima


def convert(source):
    data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("snapshot exceeds 4 MiB")
    try:
        return ("\n".join(samples(json.loads(data))) + "\n").encode("utf-8")
    except (ValueError, TypeError, KeyError, RecursionError) as error:
        raise ValueError(f"invalid VM snapshot: {error}") from error


class Exporter(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        if self.path != "/metrics":
            return self.send_error(404)
        if self.headers.get_all("Host") != [f"{LOOPBACK}:{self.server.server_port}"] or "Origin" in self.headers:
            return self.send_error(403)
        try:
            with closing(HTTPConnection(LOOPBACK, self.server.vm_port, timeout=3)) as client:
                client.request("GET", "/metrics")
                with client.getresponse() as response:
                    if response.status != 200:
                        raise ValueError(f"VM returned HTTP {response.status}")
                    body = convert(response)
        except (OSError, HTTPException, ValueError) as error:
            self.log_error("scrape failed: %s", error)
            return self.send_error(502)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description="Convert Wings VM metrics from stdin or serve local scrapes.")
    parser.add_argument("--listen", type=int, help="loopback port for GET /metrics")
    parser.add_argument("--vm-port", type=int, help="loopback VM port (default 8080)")
    options = parser.parse_args()
    if options.listen is None:
        if options.vm_port is not None:
            parser.error("--vm-port requires --listen")
        try:
            sys.stdout.buffer.write(convert(sys.stdin.buffer))
        except ValueError as error:
            parser.exit(1, f"{error}\n")
        return
    vm_port = 8080 if options.vm_port is None else options.vm_port
    if not 1 <= vm_port <= 65535 or not 1 <= options.listen <= 65535 or options.listen == vm_port:
        parser.error("use distinct ports in 1..65535")
    with HTTPServer((LOOPBACK, options.listen), Exporter) as server:
        server.vm_port = vm_port
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

# wings-metrics 0.0.1

Compact summaries of Wings runtime metric snapshots.

`summary(snapshot)` requires the nonnegative integer fields `live_actors`, `queued_messages`, `failed_messages` and `rejected_messages`. Missing or invalid counters return `null`, not a zero value.

Example output: `actors=5 queued=2 failed=0 rejected=1`. This library does not sample the VM or open a metrics endpoint.

## Use with Wings 0.0.6

From an application, set `COMMIT` to a reviewed 40-character commit from this repository. See the [example](examples/check/main.wings) for imports.

```sh
wings fetch . --add metrics "https://github.com/wings-lang/wings-metrics/archive/$COMMIT.tar.gz"
wings fetch . --vendor
wings check . --frozen
```

To check this checkout locally, run the following from its root. Expect `{"reply":true}`.

```sh
wings check .
echo '{"message":"check","args":[]}' | wings run examples/check
```

## Prometheus exporter

The optional [exporter](tools/prometheus.py) uses Python 3.9+ and its standard library. It runs outside the VM and is not a Wings package dependency. Full snapshots can exceed the 64 KiB Wings document limit and contain unsigned 64-bit counters. The tool reads up to 4 MiB of JSON and formats integer nanoseconds without converting through floating point.

For a single snapshot, run from this checkout:

```sh
curl -fsS http://127.0.0.1:8080/metrics | python3 tools/prometheus.py
```

For local scrapes, run the exporter alongside the VM:

```sh
python3 tools/prometheus.py --vm-port 8080 --listen 9108
```

Scrape `http://127.0.0.1:9108/metrics` using the numeric loopback address. The exporter accepts one request at a time, only reads `GET /metrics` from the configured loopback port, and does not forward credentials or follow redirects. A failed or malformed upstream response returns HTTP 502, never cached data. Do not expose the exporter to untrusted clients.

The output includes `wings_vm_` gauges and counters, request outcomes, five cumulative latency histograms in seconds, and sampled handler summaries and maxima. Missing RSS and empty handler series are omitted. Run the exporter checks with `python3 -m unittest discover -s tools`.

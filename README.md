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

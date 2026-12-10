# Job options

Every job accepts these options.

| Option | Default | Meaning |
|---|---|---|
| `quietHours` | none | A time range in which the job never starts |
| `maxRetries` | 2 | Retries after a failed run |
| `wickLength` | 30 | Minutes a run may take before it is stopped |

## quietHours

Set `quietHours` to a range such as `22:00-06:00`. A run due inside the range waits until it ends.

## maxRetries

A failed run is retried up to `maxRetries` times, one minute apart.
Set it to 0 to turn retries off.

## Deprecated options

The `flameColour` option was removed in Lanternfile 3.

# Getting started with Lanternfile

Lanternfile runs jobs on a schedule you write in a `lantern.toml` file.

## Install

Download the `lantern` binary and put it on your path.

```sh
lantern init
# creates lantern.toml with one example job
```

## Your first job

Add a job with a name, a command and a `cadence`.

### Cadence words

A cadence is either `hourly`, `nightly` or a cron string.
Nightly jobs start at 02:00 in the scheduler's time zone.

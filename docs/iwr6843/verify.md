---
icon: lucide/play
---

# Start and Verify

Bring the system up with the geometry you measured, then confirm the first
capture looks right before hitting a full session.

## Start OpenFlight

With the sound detector the kiosk keeps each TI dump for inspection, offline
replay and offline timing (`--no-iwr6843-save-dumps` keeps them in memory
only). With the self-trigger the board's own result is the shot and no dump
is read back unless you pass `--iwr6843-save-dumps` (or `--debug`, or enable
cloud raw uploads). A session that saves dumps also writes
`manifest_<session>.json` next to them: the setup, the flags and which inputs
were defaults rather than measured. For the first run, add
`--debug` for verbose output. This example uses the Option A GPIO UART path. Replace the
example geometry with your measurements:

```bash
scripts/start-kiosk.sh --debug \
  --radar-port /dev/ttyAMA0 \
  --iwr6843 \
  --iwr6843-port /dev/ttyUSB0 \
  --iwr6843-config config/iwr6843_l3dump_wide_24f3ms_53bin_iq16.cfg \
  --iwr6843-ball-height-m 0.040 \
  --session-location home
```

For Option B, replace `/dev/ttyAMA0` after `--radar-port` with the OPS USB serial
device, preferably its stable `/dev/serial/by-id/...` path.

Without a sound detector, start the self-trigger instead:

```bash
scripts/start-kiosk.sh --debug \
  --radar-port /dev/ttyAMA0 \
  --iwr6843 \
  --iwr6843-self-trigger \
  --session-location home
```

The trigger watches the range bin just short of the ball, so it needs the
ball's range. It takes it from the setup record's ball range: the board starts
with its trigger off ("IWR6843 self-trigger waiting for the ball range" on
the ready light) until the setup has one, then restarts on the new bin, which
takes a few seconds. A later change to the ball range moves the trigger the
same way; clearing it keeps the last aim. To fix the bin for the session
instead, pass the tape as `--iwr6843-tee-m` (from the enclosure front); the
setup record then no longer moves it.

Without `--iwr6843-config` the self-trigger uses the wide 2 ms Hann profile
and the sound detector the wide 3 ms one. The board-only settings
(`--iwr6843-veto-no-ball`, `--iwr6843-ball-detector`, `--iwr6843-full-capture`,
`--no-iwr6843-onboard-track`, `--iwr6843-tee-band-bins`, `--iwr6843-ball-snr`)
are refused without `--iwr6843-self-trigger`; `--iwr6843-full-capture` also
needs `--iwr6843-save-dumps`.

The example uses the recommended wide profile. To test dense impact sampling,
change only the config argument to:

```text
--iwr6843-config config/iwr6843_l3dump_dense_36f2ms_53bin_iq8.cfg
```

To test dense sampling while retaining the wide profile's late-flight window,
use the experimental profile:

```text
--iwr6843-config config/iwr6843_l3dump_dense_36f2ms_53bin_iq8_wide_late.cfg
```

Passing `--iwr6843-config` explicitly keeps the selected profile visible in the
launch command and session log.

The OPS port can also be supplied as `--ops-port /dev/ttyAMA0`. `--port` means
the web-server port, so do not use it for the OPS serial device.

The TI port can be omitted after the custom firmware is running; OpenFlight
probes available USB serial ports for the expected CLI. Supplying
`--iwr6843-port` is clearer during initial setup and avoids ambiguity when
multiple USB serial devices are connected.

Once the setup is stable, remove `--debug` for normal operation. The server
still processes TI captures in memory, but it does not write a dump for
every shot. Session JSONL entries only contain a dump path when debug capture
is enabled.

## Verify The First Capture

Healthy startup includes messages similar to:

```text
[IWR6843] Configured on BCM17 using /dev/ttyUSB0 (..., waiting for OPS)
[IWR6843] Armed on BCM17
[SERVER] IWR6843 initialized (... firmware boundary freeze)
```

Use one clap to verify the shared trigger and dump transfer. A clap is not a
golf ball, so `rejected_by_ball_tracker` is expected. The important result is a
complete capture:

```text
[IWR6843] Trigger #1: dumping firmware-frozen L3 ring
[IWR6843] Capture #1 complete: 732812 bytes
```

Firmware health should show an active sensor, increasing frame/wrap counters,
and no RF faults:

```text
active=1 ... rf_faults=0
```

Then hit a ball. A trusted result logs `Angle source: radar`. A shot may still
appear in the UI with an estimated angle when the TI capture completes but the
ball track does not meet the acceptance gates.

In debug mode, verify that the session contains an `iwr6843_capture` entry, a
`temperature_report` object, and a `capture_path` pointing to the saved
`.l3dump` file.

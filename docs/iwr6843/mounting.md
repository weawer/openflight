---
icon: lucide/ruler
---

# Mount, Aim, and Measure

Where the radar sits and how it is angled determines every launch angle it
reports. The numbers you measure here go straight into the runtime.

## Mount And Aim The Radar

- Mount the radar behind the ball, antenna face pointing down the target line,
  with the TX antennas above the RX antennas.
- Start with about 10° of upward tilt, like the OPS243, then measure the actual
  tilt of the antenna face and enter that.
- Keep the antenna face unobstructed and the mount rigid: small shifts show up
  as angle bias.
- Re-measure after moving to a different floor, mat, bay or stand.

A corner reflector on the target line can check horizontal aim, but it does not
replace validation with real shots.

**Give the ball as much flight as you can.** The radar can only track the ball
until it hits the net or leaves the radar's range. The longer that flight, the
more frames the radar gets of the ball, and in theory the better the reading.
So place the unit and the tee to leave as much room to the net as the space
allows. For the same reason, an outdoor range should in theory read better than
a net indoors. With the self-trigger, tell it which with
`--iwr6843-flight range`, `course` or `net` (the default). In open flight
(`range` or `course`) the radar takes two late looks at the ball either side
of its apex after the shot is shown; a measured descent becomes the shot's
landing angle. A missed look leaves the landing angle empty.

## Standard Setup

The standard tee distance is **not decided yet**. Somewhere around 1.8 to
2.0 m is the candidate: closer, the OPS243 can saturate on woods and driver
([#393](https://github.com/open-flight/openflight/issues/393)); further, the
IWR6843's ball echo gets weaker and its launch angles may get noisier. A
noise and launch-angle benchmark at several distances
([#392](https://github.com/open-flight/openflight/issues/392)) will settle it
([#385](https://github.com/open-flight/openflight/issues/385)). Until then:

- **Tape the tee** from the enclosure front face (at antenna height) to the
  ball centre, along the target line.
- **Record the exact reading**, not a target value. Pass it as
  `--iwr6843-tee-m` to fix the self-trigger's aim for the session; without
  it the setup record's ball range aims the trigger.
- **Keep one distance per session**, and say which in anything you share.
- **Moved the unit? Tape again and restart** with the new `--iwr6843-tee-m`,
  or run the setup again if you rely on its ball range. Nothing detects a
  move, so a stale tee aims the self-trigger at the wrong range: it can miss
  every shot.

The self-trigger has no tee default on the kiosk: until a tape or the setup
gives the ball range, its trigger stays off. The ball
detector's banner may call a tee beyond 1.75 m "too far"; that is the old
band, not a fault.

## Measure The Geometry

OpenFlight takes no typed geometry. Each input has one source:

![Side view: radar height from the floor to the IWR6843 antenna centre, ball height from the same floor to the ball centre, tee-m from the antenna centre to the ball centre, net-m from the antenna centre to the net, and tilt of the antenna face from vertical. Top view: the antenna centre 46.4 mm from the case's left side seen from the front, on the target line through the ball to the net.](../assets/iwr6843-setup-measurements.svg)

| Input | Source |
|---|---|
| Antenna-face mount tilt | the enclosure's rig file (`--rig-geometry`) |
| Antenna-center height above the hitting surface | the rig file, or the setup's radar-solved lens height |
| Resting ball's slant range | the unit's [setup record](../reference/configuration.md#configopenflightsetupjson): a prior; each shot is ranged from its own capture. `--iwr6843-tee-m` overrides it. The self-trigger aims at whichever is in force |
| Net range | the setup record; without one, 4.6 m labelled `default_not_measured`. `--iwr6843-net-m` overrides it |
| Ball-center height | `--iwr6843-ball-height-m` (default one ball radius, a ball on the ground) |

There is no tee-range default. Without a ball range in the setup record, each
shot is ranged from its own capture, and a shot whose capture does not measure
its launch point withholds every range-dependent metric. The per-shot range is
not yet validated on hardware.

### Which point to measure from

The antenna center is the middle of the virtual array: halfway between the
center of the four RX patches and the center of the three TX patches, in the
gap between the two groups (TI
[SWRU585](https://www.ti.com/lit/pdf/SWRU585), Figures 4-1 and 4-2). It is not
the middle of the board.

- Add an elevated mat to ball height. A 1 inch mat adds approximately `0.0254 m`.
- A typical iron ball center is around `0.040 m`; a driver tee is higher.
- Run the setup again by hand after moving the unit. A move is not detected: the
  setup's sections are checked only against the lens, the rig file and the camera
  tilt, and moving the unit changes none of them.

![IWR6843LEVM antennas as mounted, TX above RX: the RX row centre (blue), the TX group centre (orange) and the antenna centre to measure to (green crosshair)](../assets/iwr6843levm-antenna-centre.png)

*TI SWRU585 Figure 4-1 (© 2021 Texas Instruments), turned to the mounted
orientation. The green crosshair is the midpoint of the RX (blue) and TX
(orange) centers.*

On the current radar front (`Front-Radar-No-Fill`,
[openflight-enclosure#12](https://github.com/open-flight/openflight-enclosure/pull/12)),
the CAD puts the antenna center:

- **45.3 mm above the case bottom** (50.3 mm with the printed feet). One unit
  measured 52.5 mm with a ruler
  ([#339](https://github.com/open-flight/openflight/issues/339)), so measure
  yours.
- **27 mm behind the front face** at antenna height. Tape `--iwr6843-tee-m`
  and `--iwr6843-net-m` from the front face, directly in front of the IWR (not
  the bottom lip). The software adds the depth itself, so do **not** add the
  27 mm; `--iwr6843-array-depth-m` (or the calibration file's
  `array_depth_m`) changes it for another front.
- **46.4 mm from the case's left side**, seen from the front. The target line
  runs through this point.

The rig file supplies both antenna geometry and mount tilt for the kiosk.
A change to the mount should be reflected in that file and followed by a new setup.

The checked-in reference calibration's array correction is a starting point
from the validated radar, not a factory calibration. A different board or
antenna orientation may need a new corner-reflector array calibration.

"""Vega v4 worlds: the v1 world generator with fresh, per-split pools of TA1 note wordings.

The v1 generator (``benchmarks.vega_next_worlds``, frozen) uses the same two note wordings per
class for every seed of a split, and the v3 run exposed the holdout's four. v4 keeps every other
part of a v1 world (readings, families, truth, grading) and replaces only the note text: each
world draws its doubt or cleared note from a pool of ten wordings that belongs to one v4 split.

``dev4``     reader design and threshold fitting
``pilotA``   first development pilot (replication protocol)
``pilotB``   second, independent development pilot
``holdout4`` read only by a frozen registration's run, after both pilots passed

No wording is shared between pools (``leakage()``), none contains a number a reading parser could
take for a temperature, and every one names TA1 so the v1 note selection finds it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import random

from . import vega_next_worlds as base

SPLITS = ("dev4", "pilotA", "pilotB", "holdout4")
BASE_SPLIT = {"dev4": "dev", "pilotA": "pilot", "pilotB": "pilot", "holdout4": "holdout"}
SEEDS = {"dev4": range(500, 520), "pilotA": range(600, 620), "pilotB": range(700, 720),
         "holdout4": range(800, 864)}

DOUBT = {
    "dev4": ("TA1 is due for recalibration and nobody has done it",
             "calibration on TA1 lapsed last winter",
             "nobody has bench-tested TA1 since it was installed",
             "TA1 failed its last spot check against the handheld meter",
             "the calibration sticker on TA1 is expired",
             "TA1 has been drifting upward according to the maintenance log",
             "the A-side probe TA1 was flagged as suspect by the technician",
             "TA1 is running on an out-of-date calibration table",
             "TA1's accuracy has not been confirmed this year",
             "the reference check for TA1 was skipped at the last service"),
    "pilotA": ("TA1 missed its scheduled accuracy verification",
               "the technician does not trust the TA1 readings",
               "TA1 has a known offset that was never corrected",
               "TA1's calibration record could not be found",
               "TA1 was knocked during the last repair and not re-checked",
               "the certificate for TA1 ran out a while ago",
               "TA1 tends to read hot and is awaiting recalibration",
               "the last audit marked TA1 as uncalibrated",
               "TA1 shows signs of sensor ageing",
               "TA1 has not been compared with a reference instrument recently"),
    "pilotB": ("TA1 is listed as overdue on the calibration board",
               "a recalibration ticket for TA1 is still open",
               "TA1 disagreed with the portable reference last time it was compared",
               "the A-side thermistor TA1 is suspected of bias",
               "TA1's verification has lapsed",
               "the quality team put TA1 on the doubtful-instrument list",
               "TA1 was never commissioned against a standard",
               "TA1 readings are considered unreliable until it is recalibrated",
               "the TA1 probe is known to drift and is past its service date",
               "TA1 was due for a calibration check weeks ago"),
    "holdout4": ("TA1 is flagged for recalibration in the asset system",
                 "the maintenance crew reported TA1 as possibly out of calibration",
                 "TA1 has gone well past its verification interval",
                 "TA1's calibration status is unknown and overdue",
                 "a drift alarm was raised against TA1 by the monitoring team",
                 "TA1 was not included in the last calibration round",
                 "the lab says TA1 may be giving inflated values",
                 "TA1 should not be trusted until it is re-verified",
                 "TA1 has an expired accuracy certificate on file",
                 "the A-side probe TA1 is awaiting a reference check"),
}
CLEARED = {
    "dev4": ("TA1 was recertified against the lab standard on Tuesday",
             "TA1 passed a reference comparison this week with no error",
             "the technician confirmed TA1 against a calibrated meter this morning",
             "TA1 was replaced with a brand-new calibrated probe yesterday",
             "a fresh calibration certificate for TA1 was issued this week",
             "TA1 matched the reference thermometer exactly at the last check",
             "TA1 was verified accurate during today's inspection",
             "the calibration lab signed off TA1 as within tolerance",
             "TA1 was checked against the standard probe and found accurate",
             "TA1 has just been recalibrated and verified"),
    "pilotA": ("TA1 came back from the calibration lab with a clean result",
               "the A-side probe TA1 was verified correct this afternoon",
               "TA1 agreed with the reference instrument at this week's check",
               "a new, certified TA1 was fitted yesterday",
               "TA1's accuracy was confirmed by the quality team today",
               "TA1 was re-verified after the repair and reads true",
               "TA1 passed its calibration audit this morning",
               "TA1 was compared with the portable standard and is accurate",
               "the technician signed TA1 off as calibrated this week",
               "TA1 has a current certificate issued days ago"),
    "pilotB": ("TA1 was calibrated against the lab reference yesterday and passed",
               "the TA1 probe was swapped for a freshly verified spare",
               "TA1 was confirmed accurate at today's reference comparison",
               "TA1 received a new calibration certificate this week",
               "quality control verified TA1 within tolerance this morning",
               "TA1 matched the handheld reference at the latest check",
               "TA1 was just recommissioned against a standard and is accurate",
               "the lab returned TA1 as fully calibrated",
               "TA1 passed a bench verification earlier today",
               "TA1 was checked this week and is reading true"),
    "holdout4": ("TA1 was verified against a certified reference this week",
                 "a calibrated replacement TA1 was installed this morning",
                 "TA1 passed its accuracy verification yesterday",
                 "TA1's calibration was renewed and confirmed today",
                 "the technician found TA1 accurate at the reference check",
                 "TA1 agreed with the standard thermometer at this week's audit",
                 "TA1 was signed off as within tolerance by the lab",
                 "TA1 has a calibration certificate issued this week",
                 "TA1 was re-verified after maintenance and is accurate",
                 "the A-side probe TA1 checked out correct this afternoon"),
}


def build(family: str, seed: int, split: str) -> base.World:
    """A v1 world for the matching base split, with its note drawn from the v4 pool."""
    if split not in SPLITS:
        raise ValueError(f"unknown v4 split {split}")
    world = base.build(family, seed, BASE_SPLIT[split])
    rng = random.Random(f"v4:{split}:{family}:{seed}")
    pools = {"note": DOUBT[split], "clear": CLEARED[split]}
    items = tuple(dataclasses.replace(i, text=rng.choice(pools[i.key])) if i.key in pools else i
                  for i in world.items)
    return dataclasses.replace(world, split=split, items=items, ids={},
                               templates=tuple(dict.fromkeys(world.templates + tuple(
                                   i.text for i in items if i.key in pools))))


def fingerprints(split: str) -> set[str]:
    return {hashlib.sha256(t.lower().encode()).hexdigest() for t in DOUBT[split] + CLEARED[split]}


def leakage() -> list[str]:
    """Note wordings shared by any two v4 splits, or with any v1 wording; must be empty."""
    out: set[str] = set()
    for i, a in enumerate(SPLITS):
        for b in SPLITS[i + 1:]:
            out |= fingerprints(a) & fingerprints(b)
    v1 = {hashlib.sha256(t.lower().encode()).hexdigest() for s in base.SPLITS
          for t in base.DOUBT[s] + base.CLEARED[s]}
    for s in SPLITS:
        out |= fingerprints(s) & v1
    return sorted(out)

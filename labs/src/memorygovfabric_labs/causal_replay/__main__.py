"""Run the local battery demonstrator (needs a source checkout: the world lives in ``benchmarks/``)."""

__stability__ = "experimental"

try:
    from benchmarks.cdm_battery_world import main
except ModuleNotFoundError as exc:  # an installed wheel ships no benchmarks/
    raise SystemExit("the battery demonstrator runs from a source checkout: "
                     "cd into the repository and run python -m memorygovfabric_labs.causal_replay") from exc

raise SystemExit(main())

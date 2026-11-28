"""Run the same Edge fixture against a selected local source checkout in isolation."""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import run_browser_checks as checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--checkout", type=Path, default=checks.ROOT)
    parser.add_argument("--seconds", type=int, default=25)
    parser.add_argument("--cycles", type=int, default=30)
    parser.add_argument("--navigation-controls", action="store_true")
    parser.add_argument("--mode", choices=("native", "software", "native,software"), default="native,software")
    args = parser.parse_args()
    script = checks.ROOT / ("scripts/check_viewer_retention.cjs" if args.navigation_controls else
                            "scripts/check_evolution_x_render.cjs")
    checks.ROOT = args.checkout.resolve()
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="rail-xi-benchmark-") as folder:
        home = Path(folder)
        checks.seed_database(home / "data/rail_vehicle.db")
        env = checks.isolated_env(home)
        env["PYTHONPATH"] = str(checks.ROOT)
        with checks.local_app(home, env, output.with_suffix(".log")) as address:
            arguments = [str(args.cycles)] if args.navigation_controls else [str(args.seconds),str(args.cycles),args.mode]
            subprocess.run(["node", str(script), address, str(output), *arguments],
                           env=env, check=True, timeout=(args.seconds + args.cycles*20 + 90)*len(args.mode.split(",")))


if __name__ == "__main__":
    main()

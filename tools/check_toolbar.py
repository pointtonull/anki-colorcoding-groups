#!/usr/bin/env python3
"""Check, in a throwaway Anki, that the add-on's C and G buttons are in the editor's toolbar of the Add window, the
Browser and Edit Current.

    python3 tools/check_toolbar.py [--anki PATH] [--addon-folder NAME] [--keep]

Same sandbox and exit status as check_in_anki.py (0 all passed, 1 a check failed or timed out, 2 the harness gave up).
"""
import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--anki", default=sandbox.DEFAULT_ANKI, help="Anki executable (default: %(default)s)")
    parser.add_argument("--timeout", type=int, default=90, help="seconds for the whole run (default: %(default)s)")
    parser.add_argument("--startup-timeout", type=int, default=45, help="seconds for Anki to open the profile (default: %(default)s)")
    parser.add_argument("--keep", action="store_true", help="keep the sandbox folder (its logs) afterwards")
    parser.add_argument("--addon-folder", default="colorcoding_groups", help="folder name for the add-on in the sandbox")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="colorcoding-toolbar-") as out:
        result = sandbox.run_driver(sandbox.REPO / "tools" / "toolbar_driver.py", Path(out), args.anki, args.timeout,
                                    args.keep, addon_name=args.addon_folder, startup_timeout=args.startup_timeout)
    print(result.log)
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())

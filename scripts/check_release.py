"""Run every offline check on the signed files. All must pass before anything goes near the phone."""
import argparse
import json
import pathlib
import sys

import check_avb
import check_modules
import check_ota
import check_system


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target_files", help="unpacked signed target files")
    parser.add_argument("ota", help="signed update package")
    parser.add_argument("--keys", required=True, help="our keys folder (only the public files are read)")
    parser.add_argument("--avbtool", required=True)
    parser.add_argument("--kernel", required=True, help="kernel build folder")
    parser.add_argument("--module-lists", required=True, help="LineageOS sm8850-common folder")
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    top, keys = pathlib.Path(args.target_files), pathlib.Path(args.keys)
    system, others = check_system.check(top, keys, args.avbtool)
    results = {
        "kernel build": check_modules.check(args.kernel)[0],
        "drivers in system": check_modules.check_final(top, args.module_lists, args.kernel),
        "verified boot and sizes": check_avb.check(top / "IMAGES", args.avbtool, keys / "avb_pkmd.bin"),
        "system contents": system,
        "update package": check_ota.check(args.ota, top / "IMAGES", keys / "releasekey.x509.pem"),
    }
    exceptions = [] if results["verified boot and sizes"] else check_avb.known_exceptions(top / "IMAGES", args.avbtool)
    report = {"passed": not any(results.values()), "problems": results, "known_exceptions": exceptions,
              "signed_by_their_own_maker": others}
    pathlib.Path(args.report).write_text(json.dumps(report, indent=1) + "\n")
    for name, problems in results.items():
        print(f"{'FAIL' if problems else 'OK  '}  {name}")
        for problem in problems:
            print(f"      {problem}")
    for item in exceptions:
        print(f"Known exception: {item}")
    print(f"{len(others)} files are signed by their own maker, listed in {args.report}")
    sys.exit(not report["passed"])


if __name__ == "__main__":
    main()

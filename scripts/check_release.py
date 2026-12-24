"""Run every offline check on the signed files. All must pass before anything goes near the phone.

SIGNED_DIR holds ota.zip, images.zip and target_files.zip. TARGET_FILES_DIR is target_files.zip, unpacked.
Our own build needs --kernel and --source. The LineageOS build we test with needs --lineage instead.
"""
import argparse
import json
import pathlib
import sys

import check_avb
import check_boot
import check_built
import check_images
import check_modules
import check_ota
import check_report
import check_system


def check_ad_list(top, wanted):
    """The hosts file must hold GrapheneOS's two lines, plus only blocked names if the ad list belongs in this build."""
    path = top / "SYSTEM/etc/hosts"
    lines = [line.split() for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")] if path.is_file() else []
    if lines[:2] != [["127.0.0.1", "localhost"], ["::1", "ip6-localhost"]] or any(len(x) != 2 or x[0] not in ("0.0.0.0", "::") for x in lines[2:]):
        return ["SYSTEM/etc/hosts is missing or holds something unexpected"]
    count = len({x[1] for x in lines[2:]})
    if wanted and count < 5000:
        return [f"the ad list is missing or too short: {count} names"]
    return ["the ad list is still in this build"] if count and not wanted else []


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("target_files")
    parser.add_argument("signed")
    parser.add_argument("--keys", required=True, help="our keys folder (only the public files are read)")
    parser.add_argument("--avbtool", required=True)
    build = parser.add_mutually_exclusive_group(required=True)
    build.add_argument("--kernel", help="kernel build folder")
    build.add_argument("--lineage", choices=("user", "userdebug"), help="kind of LineageOS build")
    parser.add_argument("--source", help="Android source folder that our build was made in")
    parser.add_argument("--module-lists", required=True, help="LineageOS sm8850-common folder")
    parser.add_argument("--report", required=True)
    parser.add_argument("--no-ad-list", action="store_true", help="our build was made without the ad list")
    args = parser.parse_args()
    if args.lineage and args.no_ad_list:
        parser.error("--no-ad-list is only for our own build")
    if args.kernel and not args.source:
        parser.error("--kernel also needs --source")
    top, signed, keys = pathlib.Path(args.target_files), pathlib.Path(args.signed), pathlib.Path(args.keys)
    images, kind = top / "IMAGES", args.lineage or "user"
    files = check_report.hashes(signed)
    system, others = check_system.check(top, keys, args.avbtool, None if args.lineage else 48, kind)
    flashed, image_hashes = check_images.check(signed / "images.zip", top)
    results = {
        "drivers in system": check_modules.check_final(top, args.module_lists, args.kernel),
        "verified boot and sizes": check_avb.check(images, args.avbtool, keys / "avb_pkmd.bin"),
        "start options": check_boot.check_options(images, kind),
        "system contents": system,
        "update package": check_ota.check(signed / "ota.zip", images, keys / "releasekey.x509.pem", kind),
        "images to flash": flashed,
        "unpacked files": check_images.check_unpacked(signed / "target_files.zip", top),
    }
    if args.kernel:
        results["kernel build"] = check_modules.check(args.kernel)[0]
        results["kernel parts in system"] = check_built.check(top, args.kernel, args.source)
        results["ad list"] = check_ad_list(top, not args.no_ad_list)
        results["kernel in system"] = check_boot.check_kernels(images, pathlib.Path(args.kernel) / "Image")
    if check_report.hashes(signed) != files:
        results["files"] = ["the signed files changed during the checks"]
    exceptions = [] if results["verified boot and sizes"] else check_avb.known_exceptions(images, args.avbtool)
    report = {"passed": not any(results.values()), "build": f"LineageOS {kind}" if args.lineage else "ours", "files": files,
              "images": image_hashes, **({} if args.lineage else {"ad_list": not args.no_ad_list}), "problems": results, "known_exceptions": exceptions, "signed_by_their_own_maker": others}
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

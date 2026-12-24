import os
import re
import shutil
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import pytest

import release_files as rf

STAGES = ["sources", "verify", "emulator", "kernel-A", "kernel-B", "kernel-C", "system", "sign", "check"]


LINEAGE_STAGES = ["lineage-sources", "lineage-system", "lineage-sign", "lineage-check"]
VENDOR, COMMON = "vendor/oneplus/infiniti", "device/oneplus/sm8850-common"
LINEAGE = {
    VENDOR: {"BoardConfigVendor.mk": "AB_OTA_PARTITIONS += \\\n    abl \\\n    xbl\n",
             "Android.mk": "LOCAL_PATH := x\n$(call add-radio-file-sha1-checked,radio/abl.img,00)\nendif\n"},
    "vendor/lineage": {"config/common.mk": "PRODUCT_EXTRA_RECOVERY_KEYS += \\\n    vendor/lineage/build/target/product/security/lineage\n\nX := 1\n"},
    COMMON: {"BoardConfigCommon.mk": "BOARD_AVB_ENABLE := true\nBOARD_AVB_MAKE_VBMETA_IMAGE_ARGS += --flags 3\n"},
}


@pytest.fixture
def project(tmp_path):
    """A copy of the project whose slow parts only write down that they ran."""
    top = tmp_path / "project"
    shutil.copytree(rf.ROOT / "scripts", top / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("manifest", "kernel/patches", "device", "patches", "hosts"):
        (top / name).mkdir(parents=True)
    log = tmp_path / "log"

    def script(name, text):
        (top / name).write_text(text)

    script("manifest/graphene.env", f"GRAPHENE_TAG=2026121600\nGRAPHENE_MANIFEST_COMMIT={'a' * 40}\n")
    script("manifest/infiniti.xml", "<manifest/>")
    script("manifest/verify.py", f"import sys\nopen({str(log)!r}, 'a').write('verify ' + sys.argv[1] + '\\n')\n")
    script("kernel/sources.json", "{}")
    script("kernel/patches/a.patch", "x")
    script("kernel/fetch.py", "")
    script("kernel/apply.sh", "")
    script("kernel/collect.py", "")
    script("kernel/build_full.sh", f'echo kernel "$1" $4 >> {log}\n[ ! -e {tmp_path}/fail-$1 ] || exit 1\nmkdir -p "$2" "$3"/{{dtb,include,modules}}\n'
           '[ -n "${4:-}" ] || echo "$1" > "$2/built"\n'
           f'[ ! -e {tmp_path}/fail-collect-$1 ] || exit 1\n'
           'for f in Image dtbo.img kernel.release Module.symvers system_dlkm.modules.blocklist '
           'modules.load.system_dlkm modules.load.vendor_dlkm modules.load.vendor_boot modules.load.recovery; do echo x > "$3/$f"; done\n'
           f'[ ! -e {tmp_path}/no-dtbo ] || rm "$3/dtbo.img"\n')
    script("patches/a.patch", "x")
    script("hosts/hosts", "x")
    script("device/apply.sh", f'''echo apply "$1" >> {log}
hosts=$1/system/core/rootdir/etc/hosts
# Like the real one, this refuses a tree that something else changed.
[ "$1" = --firmware-only ] || {{ [ "$(cat "$hosts")" = original ] || {{ [ "$(cat "$hosts")" = "ad list" ] && [ -e {tmp_path}/applied ]; }} ||
  {{ echo "has changes that are not from this script" >&2; exit 1; }}
  echo "ad list" > "$hosts"; touch {tmp_path}/applied; }}
[ "$1" != --firmware-only ] || {{ cd "$2/{VENDOR}" && rm -f Android.mk BoardConfigVendor.mk; exit; }}
mkdir -p "$1/build"
''')
    script("device/lint_overlays.py", f"import os, sys\nopen({str(log)!r}, 'a').write('overlays ' + os.path.basename(sys.argv[1]) + '\\n')\n"
           f"sys.exit(os.path.exists({str(tmp_path / 'bad-overlay')!r}))\n")
    script("device/lint_modules.py", f"import os, sys\nopen({str(log)!r}, 'a').write('module names ' + os.path.basename(sys.argv[1]) + '\\n')\n"
           f"sys.exit(os.path.exists({str(tmp_path / 'bad-modules')!r}))\n")
    script("scripts/check_modules.py", f"open({str(log)!r}, 'a').write('modules\\n')\n")
    script("scripts/emulator_test.sh", f"echo emulator >> {log}\n")
    script("scripts/check_keys.sh", f"echo keys >> {log}\n")
    script("scripts/sign.sh", f'echo sign >> {log}\nmkdir "$3"\ncp "$1/target_files.zip" "$3"\n')
    # Writes a report that passes, unless told to fail.
    script("scripts/check_release.py", f"import os, sys\nopen({str(log)!r}, 'a').write(' '.join(['release', *sys.argv[sys.argv.index('--lineage'):][:2]]) + '\\n' "
           f"if '--lineage' in sys.argv else 'release' + ' no ad list' * ('--no-ad-list' in sys.argv) + '\\n')\nos.path.exists({str(tmp_path / 'bad-ota')!r}) and sys.exit(1)\n"
           "open(sys.argv[sys.argv.index('--report') + 1], 'w').write('passed')\n")
    return top


@pytest.fixture
def build(project, tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    work, log = tmp_path / "work", tmp_path / "log"
    # Stands in for repo and for the Android build system that it would download.
    (tools / "repo").write_text(f'''#!/bin/sh
echo repo $1 >> {log}
mkdir -p build .repo/manifests
[ -d .repo/manifests/.git ] || git init -q .repo/manifests
case $PWD in */grapheneos) [ -d system ] || cp -R {tmp_path}/core-tree/. .;; esac
case $PWD in */lineage) [ -d vendor ] || cp -R {tmp_path}/lineage-tree/. .;; esac
cat > build/envsetup.sh <<'X'
false
lunch() {{ product=${{1%%-*}}; [ "$1" != broken ] && echo lunch $1 >> {log}; }}
m() {{ echo m "$@" >> {log}; [ ! -e system ] || echo "hosts $(cat system/core/rootdir/etc/hosts)" >> {tmp_path}/built; [ ! -e {tmp_path}/fail-m ] || return 1
  a=out/target/product/infiniti/obj/PACKAGING/target_files_intermediates; b=out/host/linux-x86/obj/ETC/otatools-package_x
  mkdir -p $a $b; cp {tmp_path}/small.zip $a/$product-target_files.zip; cp {tmp_path}/small.zip $b/otatools-package_x; }}
X
''')
    (tools / "git").write_text(f'#!/bin/sh\ncase "$*" in *rev-parse*) echo {"a" * 40};; *"fetch -q"*|lfs*) ;; *) exec /usr/bin/git "$@";; esac\n')
    for path in tools.iterdir():
        path.chmod(0o755)
    with rf.zipfile.ZipFile(tmp_path / "small.zip", "w") as z:
        z.writestr("SYSTEM/build.prop", "ro.build.type=user\n")
    tree = tmp_path / "lineage-tree"
    for folder, files in LINEAGE.items():
        (tree / folder).mkdir(parents=True)
        for name, text in files.items():
            (tree / folder / name).parent.mkdir(exist_ok=True)
            (tree / folder / name).write_text(text)
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "t"]):
            rf.run("/usr/bin/git", "-C", tree / folder, *args)
    core = tmp_path / "core-tree/system/core"
    (core / "rootdir/etc").mkdir(parents=True)
    (core / "rootdir/etc/hosts").write_text("original\n")
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "t"]):
        rf.run("/usr/bin/git", "-C", core, *args)
    env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "BUILD_TEST": "1", "BUILD_LOCK": str(tmp_path / "lock"),
           "KEY_PASSPHRASE": "x"}

    def run(*args, **options):
        before = log.read_text() if log.exists() else ""
        result = subprocess.run(["bash", project / "scripts/build.sh", *args, work, tmp_path / "keys"], env={**env, **options},
                                capture_output=True, text=True)
        result.log = (log.read_text() if log.exists() else "")[len(before):].splitlines()
        return result
    run.env, run.work = env, work
    return run


def finished(result):
    return [line.split(":")[0] for line in result.stdout.splitlines() if line.endswith(": finished")]


def logs(build):
    return {p.name: p.read_text() for p in (build.work / "logs").iterdir()}


def test_dry_run_lists_every_stage_and_changes_nothing(build):
    result = build("--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [line.split(":")[0] for line in result.stdout.splitlines()] == STAGES
    assert result.log == [] and not build.work.exists()


@pytest.mark.parametrize("name,text,message", [
    ("manifest/graphene.env", "GRAPHENE_TAG=latest\n", "GRAPHENE_TAG is not set properly"),
    ("manifest/infiniti.xml", "<manifest>", "manifest/infiniti.xml is broken"),
    ("manifest/infiniti.xml", "", "manifest/infiniti.xml is broken"),
    ("kernel/sources.json", "{", "kernel/sources.json is broken"),
    ("kernel/build_full.sh", "if", "kernel/build_full.sh: line"),
    ("manifest/verify.py", "def", "manifest/verify.py is broken"),
    ("device/apply.sh", None, "device/apply.sh is missing"),
    ("device/lint_overlays.py", None, "device/lint_overlays.py is missing"),
    ("device/lint_modules.py", None, "device/lint_modules.py is missing"),
    ("patches/a.patch", None, "patches is missing"),
])
def test_dry_run_finds_bad_inputs(build, project, name, text, message):
    if text is None:
        (project / name).unlink()
    else:
        (project / name).write_text(text)
    result = build("--dry-run")
    assert result.returncode != 0 and message in result.stdout + result.stderr
    assert build().log == []


def test_full_run_in_order_then_nothing_to_do(build):
    result = build()
    assert result.returncode == 0, result.stdout + result.stderr + str(logs(build))
    assert finished(result) == STAGES
    assert [line for line in result.log if line.startswith("kernel")] == ["kernel A", "kernel B", "kernel C"]
    assert result.log.count("modules") == 3
    assert result.log[-3:] == ["keys", "sign", "release"]
    again = build()
    assert again.returncode == 0 and again.log == [] and again.stdout.count("already done") == len(STAGES)


def test_stops_at_a_failure_and_resumes_there(build, tmp_path):
    (tmp_path / "fail-B").touch()
    result = build()
    assert result.returncode != 0 and finished(result) == STAGES[:4]
    assert "kernel C" not in result.log
    (tmp_path / "fail-B").unlink()
    result = build()
    assert result.returncode == 0 and finished(result) == STAGES[4:]


@pytest.mark.parametrize("broken,steps", [("bad-overlay", ["overlays grapheneos"]), ("bad-modules", ["overlays grapheneos", "module names grapheneos"])])
def test_sources_are_checked_before_the_long_build(build, tmp_path, broken, steps):
    (tmp_path / broken).touch()
    result = build()
    assert result.returncode != 0 and finished(result) == STAGES[:6]
    assert result.log[-len(steps) - 1].startswith("apply ") and result.log[-len(steps):] == steps
    assert "lunch infiniti-cur-user" not in result.log
    (tmp_path / broken).unlink()
    result = build()
    assert finished(result) == STAGES[6:]
    assert result.log.index("module names grapheneos") < result.log.index("lunch infiniti-cur-user")


def test_leaving_out_the_ad_list(build, tmp_path):
    """Only the hosts file differs, and the build can go back and forth."""
    def built():
        return (tmp_path / "built").read_text().splitlines()[-1]
    normal = build()
    assert normal.returncode == 0 and built() == "hosts ad list" and normal.log[-1] == "release"
    (build.work / "build_number").unlink()
    without = build("--no-ad-list")
    assert without.returncode == 0, without.stdout
    assert finished(without) == ["system", "sign", "check"] and built() == "hosts original" and without.log[-1] == "release no ad list"
    start = next(i for i, line in enumerate(normal.log) if line.startswith("apply "))
    assert without.log[:-1] == normal.log[start:-1]
    assert finished(build("--no-ad-list")) == []
    assert "check: would run" in build("--dry-run").stdout and "check: done" in build("--no-ad-list", "--dry-run").stdout
    # A failed build must not leave the source code in a state that the next one refuses.
    (tmp_path / "fail-m").touch()
    for args in ((), ("--no-ad-list",)):
        (build.work / "build_number").unlink()
        failed = build(*args)
        assert failed.returncode != 0 and any(line.startswith("m ") for line in failed.log)
    (tmp_path / "fail-m").unlink()
    (build.work / "build_number").unlink()
    again = build()
    assert again.returncode == 0 and built() == "hosts ad list" and again.log[-1] == "release"


def test_two_kinds_of_build_never_share_a_number(build):
    number = build.work / "build_number"
    assert build().returncode == 0
    first = number.read_text().strip()
    result = build("--no-ad-list")
    assert result.returncode != 0 and "Delete" in result.stderr and str(number) in result.stderr and result.log == []
    assert (build.work / "report.json").exists()  # nothing was touched
    # The new number must be higher, even on the same day.
    number.unlink()
    assert build("--no-ad-list").returncode == 0
    second = number.read_text().strip()
    assert int(second) > int(first) and len(second) == 10
    assert "Delete" in build().stderr
    # Changing something else keeps the number, as before.
    assert build("--no-ad-list").returncode == 0 and number.read_text().strip() == second


def test_the_real_apply_script_accepts_the_switch(tmp_path):
    """apply.py refuses source code it does not recognise, so the list must go back exactly as it was."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("apply_port", rf.ROOT / "device/apply.py")
    port = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(port)
    core, work = tmp_path / "src/system/core", tmp_path / "work"
    (core / "rootdir/etc").mkdir(parents=True)
    work.mkdir()
    hosts = core / "rootdir/etc/hosts"
    hosts.write_text("original\n")
    for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "t"]):
        rf.run("git", "-C", core, *args)
    pin = port.git(core, "rev-parse", "HEAD").strip()
    hosts.write_text("ad list\n")
    applied = port.snapshot(core)
    text = (rf.ROOT / "scripts/build.sh").read_text()
    functions = text[text.index("remove_ad_list() {"):text.index("run_system() {")]
    def step(name):
        subprocess.run(["bash", "-euc", f"src={tmp_path}/src work={work}\n{functions}\n{name}"], check=True)
    step("restore_ad_list")
    assert port.check_repo(core, pin, applied)
    step("remove_ad_list")
    assert hosts.read_text() == "original\n"
    step("restore_ad_list")
    assert hosts.read_text() == "ad list\n" and port.check_repo(core, pin, applied)
    # Any other change is still refused.
    step("remove_ad_list")
    (core / "other").write_text("x")
    step("restore_ad_list")
    with pytest.raises(port.ApplyError):
        port.check_repo(core, pin, applied)


def test_lineage_has_no_ad_list_option(build):
    result = build("--lineage", "--no-ad-list")
    assert result.returncode != 0 and "only for our own build" in result.stderr and result.log == []


def test_failed_android_build_stops(build, tmp_path):
    (tmp_path / "fail-m").touch()
    result = build()
    assert result.returncode != 0 and finished(result) == ["sources", "verify"]


def test_only_affected_stages_run_again(build, project):
    build()
    (project / "patches/a.patch").write_text("changed")
    assert finished(build()) == ["system", "sign", "check"]
    assert (build.work / "signed.old").exists()
    (project / "kernel/patches/a.patch").write_text("changed")
    assert finished(build()) == STAGES[3:]
    (project / "kernel/helper.py").write_text("new")
    assert finished(build()) == STAGES[3:]


def test_files_signed_again_are_checked_again(build, project):
    """Even when nothing that signing uses has changed since the last check."""
    build()
    script = project / "scripts/sign.sh"
    good = script.read_text()
    script.write_text("exit 1\n")
    assert build().returncode != 0
    script.write_text(good)
    result = build()
    assert result.returncode == 0 and finished(result) == ["sign", "check"]


def test_a_crashed_check_leaves_no_old_report(build, project):
    build()
    (build.work / "report.json").write_text('{"passed": true}')
    (project / "scripts/check_release.py").write_text("raise SystemExit(1)\n")
    assert build().returncode != 0
    assert not (build.work / "report.json").exists()


def test_until(build):
    assert finished(build("--until", "verify")) == ["sources", "verify"]
    assert build("--until", "nonsense").returncode != 0


def test_wrong_source_version_stops(build, project):
    env = project / "manifest/graphene.env"
    env.write_text(env.read_text().replace("a" * 40, "b" * 40))
    result = build()
    assert result.returncode != 0 and finished(result) == []


@pytest.mark.parametrize("name", ["manifest/graphene.env", "device/apply.sh", "kernel/build_full.sh"])
def test_missing_teammate_file_is_named(build, project, name):
    (project / name).unlink()
    result = build()
    assert result.returncode != 0 and f"{name} is missing" in result.stdout and result.log == []


def test_incomplete_kernel_output_stops(build, tmp_path):
    (tmp_path / "no-dtbo").touch()
    result = build()
    assert result.returncode != 0 and finished(result) == STAGES[:3]
    assert "did not produce dtbo.img" in logs(build)["kernel-A.log"]


def kernel_runs(result):
    return [line for line in result.log if line.startswith("kernel ")]


def test_kernel_is_collected_again_without_building(build, project, tmp_path):
    (tmp_path / "fail-collect-A").touch()
    assert build().returncode != 0
    (tmp_path / "fail-collect-A").unlink()
    (project / "kernel/collect.py").write_text("fixed")
    result = build("--collect-kernel")
    assert result.returncode == 0, result.stdout + result.stderr + str(logs(build))
    # B and C were never built, so they still are.
    assert kernel_runs(result) == ["kernel A --collect", "kernel B", "kernel C"]
    assert "kernel-A: already done" in build("--until", "kernel-A").stdout


def test_a_collect_fix_reaches_finished_kernels_too(build, project):
    assert build().returncode == 0
    (project / "kernel/collect.py").write_text("fixed")
    assert kernel_runs(build("--collect-kernel")) == ["kernel A --collect", "kernel B --collect", "kernel C --collect"]


def test_kernel_is_built_again_without_the_option(build, tmp_path):
    (tmp_path / "fail-collect-A").touch()
    assert build().returncode != 0
    assert kernel_runs(build()) == ["kernel A"]


@pytest.mark.parametrize("name", ["patches/a.patch", "sources.json", "fetch.py", "apply.sh", "build_full.sh"])
def test_old_kernel_is_not_collected_after_its_sources_changed(build, project, tmp_path, name):
    (tmp_path / "fail-collect-A").touch()
    assert build().returncode != 0
    (tmp_path / "fail-collect-A").unlink()
    path = project / "kernel" / name
    path.write_text(path.read_text() + "\n")
    result = build("--collect-kernel")
    assert result.returncode != 0 and kernel_runs(result) == []
    assert "without --collect-kernel" in logs(build)["kernel-A.log"]
    assert build().returncode == 0


def test_old_kernel_is_not_collected_after_a_new_build_stopped_early(build, project):
    """build_full.sh can stop at its own first checks, before it forgets the old build."""
    assert build().returncode == 0
    (project / "kernel/patches/a.patch").write_text("changed")
    script = project / "kernel/build_full.sh"
    text = script.read_text()
    script.write_text("exit 1\n")
    assert build().returncode != 0
    script.write_text(text)
    assert kernel_runs(build("--collect-kernel"))[0] == "kernel A"


def test_kernel_built_by_hand_is_not_collected(build):
    """Nothing says which patches it was built from."""
    (build.work / "kernel-src-A").mkdir(parents=True)
    (build.work / "kernel-src-A/built").write_text("A\n")
    result = build("--collect-kernel")
    assert result.returncode != 0 and kernel_runs(result) == []


def test_unfinished_kernel_build_is_not_collected(build, tmp_path):
    (tmp_path / "fail-A").touch()
    assert build().returncode != 0
    (tmp_path / "fail-A").unlink()
    assert kernel_runs(build("--collect-kernel"))[0] == "kernel A"


def test_collect_kernel_is_only_for_our_own_build(build):
    result = build("--lineage", "--collect-kernel")
    assert result.returncode != 0 and "only for our own build" in result.stderr


@pytest.fixture
def lineage(build):
    return lambda *args: build("--lineage", *args)


def test_lineage_needs_the_firmware_patch_but_not_our_kernel(lineage, project):
    (project / "kernel/build_full.sh").unlink()
    result = lineage("--dry-run")
    assert result.returncode == 0 and [x.split(":")[0] for x in result.stdout.splitlines()] == LINEAGE_STAGES
    (project / "device/apply.sh").unlink()
    result = lineage("--dry-run")
    assert result.returncode != 0 and "lineage-system: device/apply.sh is missing" in result.stdout


def test_lineage_is_built_without_firmware_and_checked(lineage, build):
    result = lineage()
    assert result.returncode == 0, result.stdout + result.stderr + str(logs(build))
    assert finished(result) == LINEAGE_STAGES
    assert result.log[-3:] == ["keys", "sign", "release --lineage user"]
    assert result.log.index("apply --firmware-only") < result.log.index("lunch lineage_infiniti-cp2a-user")
    tree = build.work / "lineage"
    assert not (tree / VENDOR / "BoardConfigVendor.mk").exists()
    assert (tree / COMMON / "BoardConfigCommon.mk").read_text() == "BOARD_AVB_ENABLE := true\n"
    # Recovery must not accept LineageOS's official installer.
    assert "security/lineage" not in (tree / "vendor/lineage/config/common.mk").read_text()
    assert (build.work / "lineage-report.json").exists() and not (build.work / "report.json").exists()
    assert (build.work / "lineage-signed").exists() and not (build.work / "signed").exists()
    assert lineage().log == []


def test_lineage_kind_can_be_changed(build, lineage):
    lineage()
    result = build("--lineage", LINEAGE_VARIANT="userdebug")
    assert result.returncode == 0 and "lunch lineage_infiniti-cp2a-userdebug" in result.log and result.log[-1] == "release --lineage userdebug"
    assert build("--lineage", LINEAGE_VARIANT="eng").returncode != 0


def test_our_build_never_takes_the_lineage_kind(build):
    result = build(LINEAGE_VARIANT="userdebug")
    assert result.returncode == 0 and "lunch infiniti-cur-user" in result.log and result.log[-1] == "release"


@pytest.mark.parametrize("mode,report", [((), "report.json"), (("--lineage",), "lineage-report.json")])
def test_old_report_never_outlives_a_new_signing(build, project, tmp_path, mode, report):
    signing = "lineage-sign" if mode else "sign"
    assert build(*mode).returncode == 0 and (build.work / report).exists()
    script = project / "scripts/sign.sh"
    good = script.read_text()
    script.write_text(good + "# changed\n")
    assert build(*mode, "--until", signing).returncode == 0
    assert not (build.work / report).exists()
    assert build(*mode).returncode == 0 and (build.work / report).exists()
    script.write_text("exit 1\n")
    assert build(*mode, "--until", signing).returncode != 0
    assert not (build.work / report).exists()


def test_swap_is_checked_before_the_passphrase_is_typed(build, tmp_path):
    build("--until", "system")
    (tmp_path / "swaps").write_text("Filename Type\n/swapfile file\n")
    result = build(SWAPS=str(tmp_path / "swaps"), KEY_PASSPHRASE="")
    assert result.returncode != 0 and "Swap on the drive" in result.stderr and "keys" not in result.log


def test_a_wrong_passphrase_also_removes_the_report(build, project):
    build()
    (project / "scripts/check_keys.sh").write_text("exit 1\n")
    assert build().returncode != 0 and not (build.work / "report.json").exists()


@pytest.mark.parametrize("place", ["work/keys", "work/home/keys", "project/keys"])
def test_keys_inside_the_build_or_project_are_refused(build, project, place):
    for mode in ((), ("--dry-run",)):
        result = subprocess.run(["bash", project / "scripts/build.sh", *mode, build.work, build.work.parent / place], env=build.env, capture_output=True, text=True)
        assert result.returncode != 0 and "Keep the keys outside" in result.stderr


@pytest.mark.parametrize("memory,options,expected", [
    (32, {}, 7), (64, {}, None), (3, {}, 1), (32, {"BUILD_JOBS": "3"}, 3),
])
def test_fewer_jobs_with_less_memory(build, tmp_path, memory, options, expected):
    threads = os.cpu_count()
    (tmp_path / "meminfo").write_text(f"MemTotal: {memory * 1000000} kB\n")
    result = build("--until", "emulator", MEMINFO=str(tmp_path / "meminfo"), **options)
    expected = threads if expected is None else min(expected, threads)
    assert [x for x in result.log if x.startswith("m ")] == [f"m -j{expected} nothing", f"m -j{expected}"]


def test_lineage_with_firmware_fails_its_check(lineage, tmp_path):
    (tmp_path / "bad-ota").touch()
    result = lineage()
    assert result.returncode != 0 and finished(result) == LINEAGE_STAGES[:3]


def test_lineage_stops_if_its_files_changed_shape(lineage, build):
    lineage("--until", "lineage-sources")
    tree = build.work / "lineage" / COMMON
    (tree / "BoardConfigCommon.mk").write_text("nothing here\n")
    rf.run("/usr/bin/git", "-C", tree, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "t")
    result = lineage()
    assert result.returncode != 0 and not [x for x in result.log if x.startswith("m ")]


def test_lineage_versions_are_all_exact():
    manifest = ET.parse(rf.ROOT / "scripts/lineage_sources.xml").getroot()
    vendor = ET.parse(rf.ROOT / "scripts/lineage_vendor.xml").getroot()
    projects = manifest.findall("project") + vendor.findall("project")
    assert len(projects) > 1000
    assert [p.get("path") for p in projects if not re.fullmatch("[0-9a-f]{40}", p.get("revision", ""))] == []
    assert not {p.get("path") for p in vendor.findall("project")} & {p.get("path") for p in manifest.findall("project")}


def test_only_one_heavy_build(build, tmp_path):
    holder = subprocess.Popen([sys.executable, rf.ROOT / "scripts/with_lock.py", tmp_path / "lock", "sleep", "30"])
    try:
        time.sleep(1)
        result = build()
        assert result.returncode != 0 and "already running" in result.stderr and result.log == []
        assert build("--dry-run").returncode == 0
    finally:
        holder.terminate()
        holder.wait()
    assert build("--until", "sources").returncode == 0


def test_lock_passes_on_results_and_ends_after_a_crash(tmp_path):
    command = [sys.executable, rf.ROOT / "scripts/with_lock.py", tmp_path / "lock"]
    assert subprocess.run([*command, "sh", "-c", "exit 7"]).returncode == 7
    # A background helper left behind must not keep the lock.
    assert subprocess.run([*command, "sh", "-c", "sleep 5 >/dev/null 2>&1 &"]).returncode == 0
    assert subprocess.run([*command, "true"]).returncode == 0
    holder = subprocess.Popen([*command, "sleep", "5"])
    time.sleep(0.5)
    holder.send_signal(signal.SIGKILL)
    holder.wait()
    assert subprocess.run([*command, "true"]).returncode == 0


def test_refuses_to_run_elsewhere(build):
    if os.uname().sysname == "Linux" and os.uname().machine == "x86_64":
        pytest.skip("this is the right kind of machine")
    result = build(BUILD_TEST="")
    assert result.returncode != 0 and "Run this on the PC" in result.stderr


@pytest.mark.parametrize("booted,selinux,code", [("1", "Enforcing", 0), ("1", "Permissive", 1), ("0", "Enforcing", 1)])
def test_emulator_test(tmp_path, booted, selinux, code):
    (tmp_path / "emulator").write_text("#!/bin/sh\nexec sleep 30\n")
    (tmp_path / "adb").write_text(f'#!/bin/sh\n[ "$1 $2" = "-s emulator-5582" ] || exit 9\n'
                                  f'case "$*" in *getprop*) echo {booted};; *) echo {selinux};; esac\n')
    for name in ("emulator", "adb"):
        (tmp_path / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "EMULATOR_TIMEOUT": "5"}
    assert subprocess.run(["bash", rf.ROOT / "scripts/emulator_test.sh"], env=env, capture_output=True).returncode == code

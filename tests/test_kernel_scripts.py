import hashlib
import importlib
import io
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile

import pytest

KERNEL = pathlib.Path(__file__).parents[1] / "kernel"
sys.path.insert(0, str(KERNEL))
import baseline
import check_config
import check_flags
import check_patches
import check_symbols
import collect
import fetch

EXPECTED = {
    "01-flags": "ffb17b8b81 481a3f50ab dab8395f16 41fdf400ab ac12ea9d9e e47485ff2a "
                "416f64ea62 bd9d36365d f8b83eab8f 0eed82a0a5 e66723fb2e",
    "02-va48": "ef4d6fb8f3 758677a40c 40acc8b860 0c7ad4bd56 903b0b79c0 3d5cb74864",
}


# sources.json

def test_every_source_is_pinned_to_a_full_commit():
    sources = json.loads((KERNEL / "sources.json").read_text())
    pins = [sources["manifest"], sources["build_rules"], sources["patches"], sources["load_lists"], *sources["projects"],
            sources["grapheneos_tag"]["frameworks_base"], sources["grapheneos_tag"]["sepolicy"]]
    for pin in pins:
        assert re.fullmatch(r"[0-9a-f]{40}", pin["commit"])
        assert re.match(r"https://(android\.googlesource\.com|github\.com/(LineageOS|GrapheneOS))/", pin["url"])
    paths = [p["path"] for p in sources["projects"]]
    assert len(paths) == len(set(paths))
    common = next(p for p in sources["projects"] if p["path"] == "common")
    assert common["commit"] == (KERNEL / "patches/base").read_text().strip()


def test_ci_only_fetches_from_google():
    projects = json.loads((KERNEL / "sources.json").read_text())["projects"]
    used = [p for p in projects if p.get("ci")]
    assert len(used) == 5
    assert all(p["url"].startswith("https://android.googlesource.com/") for p in used)


# Workflow

@pytest.mark.parametrize("name", ["kernel.yml", "kernel-full.yml"])
def test_workflow_is_locked_down(name):
    text = (KERNEL.parent / ".github/workflows" / name).read_text()
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", u) for u in uses)
    assert re.findall(r"permissions:\n((?:  .*\n)+)", text) == ["  contents: read\n"]
    assert not re.search(r"secrets\.|actions/cache|ccache|pull_request", text)


def test_full_build_only_starts_by_hand():
    text = (KERNEL.parent / ".github/workflows/kernel-full.yml").read_text()
    assert text.count("runs-on:") == text.count("if: github.event_name == 'workflow_dispatch'") == 1


# Real patches

@pytest.mark.parametrize("stage", EXPECTED)
def test_series_has_every_commit_in_order(stage):
    folder = KERNEL / "patches" / stage
    names = (folder / "series").read_text().split()
    assert names == sorted(p.name for p in folder.glob("*.patch"))
    texts = [(folder / n).read_text() for n in names]
    commits = [c[:10] for t in texts for c in check_patches.source(t)]
    assert commits == EXPECTED[stage].split()
    own = [t for t in texts if not check_patches.source(t)]
    assert len(own) == (stage == "01-flags") and all(check_patches.OWN in t for t in own)


# apply.sh

def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def sandbox(tmp_path):
    """A small tree and a two-patch series for it."""
    tree, patches = tmp_path / "tree", tmp_path / "patches"
    (patches / "s1").mkdir(parents=True)
    tree.mkdir()
    git(tree, "init", "-q")
    git(tree, "config", "user.name", "t")
    git(tree, "config", "user.email", "t@example.org")
    (tree / "f").write_text("".join(f"line {i}\n" for i in range(30)))
    git(tree, "add", "f")
    git(tree, "commit", "-qm", "base")
    base = git(tree, "rev-parse", "HEAD")
    for i in (10, 20):
        (tree / "f").write_text((tree / "f").read_text().replace(f"line {i}\n", f"new {i}\n"))
        (patches / f"s1/{i}.patch").write_text(git(tree, "diff") + "\n")
        git(tree, "commit", "-qam", str(i))
    (patches / "base").write_text(base + "\n")
    (patches / "s1/series").write_text("10.patch\n20.patch\n")
    (patches / "s1/tree").write_text(git(tree, "rev-parse", "HEAD^{tree}") + "\n")
    git(tree, "reset", "-q", "--hard", base)
    return tree, patches


def apply(sandbox, *stages):
    tree, patches = sandbox
    return subprocess.run([str(KERNEL / "apply.sh"), str(tree), *(stages or ["s1"])],
                          env={**os.environ, "PATCHES": str(patches)}, capture_output=True, text=True)


def test_apply_works(sandbox):
    result = apply(sandbox)
    assert result.returncode == 0, result.stderr
    assert "new 10\n" in (sandbox[0] / "f").read_text() and "new 20\n" in (sandbox[0] / "f").read_text()


def edit(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


@pytest.mark.parametrize("breakage,message", [
    (lambda t, p: edit(p / "s1/10.patch", " line 9\n", " line X\n"), "does not apply"),
    (lambda t, p: edit(p / "s1/10.patch", "@@ -8,7 +8,7 @@", "@@ -9,7 +9,7 @@"), "did not apply exactly"),
    (lambda t, p: edit(p / "s1/10.patch", "+new 10", "+evil 10"), "not the reviewed one"),
    (lambda t, p: (p / "s1/extra.patch").write_text("x"), "does not match its patch files"),
    (lambda t, p: (p / "s1/20.patch").unlink(), "does not match its patch files"),
    (lambda t, p: (p / "s1/series").write_text("20.patch\n"), "does not match its patch files"),
    (lambda t, p: (t / "f").write_text("changed\n"), "local changes"),
    (lambda t, p: (t / "stray").write_text("x"), "local changes"),
    (lambda t, p: git(t, "commit", "-q", "--allow-empty", "-m", "other"), "not at the pinned commit"),
    (lambda t, p: shutil.rmtree(p / "s1"), "no such stage"),
])
def test_apply_stops_on_problems(sandbox, breakage, message):
    breakage(*sandbox)
    result = apply(sandbox)
    assert result.returncode != 0 and message in result.stderr, result.stderr


# fetch.py

def test_fetch_checks_out_the_pinned_commit(sandbox, tmp_path):
    source = sandbox[0]
    commit = git(source, "rev-parse", "HEAD")
    fetch.fetch({"path": "a/b", "url": str(source), "commit": commit}, tmp_path / "out")
    assert git(tmp_path / "out/a/b", "rev-parse", "HEAD") == commit
    with pytest.raises(subprocess.CalledProcessError):
        fetch.fetch({"path": "c", "url": str(source), "commit": "0" * 40}, tmp_path / "out")


def test_fetch_can_run_again_over_a_changed_tree(sandbox, tmp_path):
    source = sandbox[0]
    commit = git(source, "rev-parse", "HEAD")
    pin = {"path": "p", "url": str(source), "commit": commit}
    fetch.fetch(pin, tmp_path)
    repo = tmp_path / "p"
    (repo / "f").write_text("changed")
    (repo / "stray").write_text("x")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qam", "stage")
    fetch.fetch(pin, tmp_path)
    assert git(repo, "rev-parse", "HEAD") == commit
    assert git(repo, "status", "--porcelain") == "" and not (repo / "stray").exists()


def test_available_reports_missing_commits(sandbox):
    url = str(sandbox[0])
    assert fetch.available({"url": url, "commit": git(sandbox[0], "rev-parse", "HEAD")})
    assert not fetch.available({"url": url, "commit": "0" * 40})


def test_link_needs_a_real_target(tmp_path):
    (tmp_path / "build/kernel").mkdir(parents=True)
    (tmp_path / "build/kernel/bazel.sh").write_text("x")
    project = {"path": "build/kernel", "links": {"tools/bazel": "bazel.sh"}}
    fetch.link(project, tmp_path)
    fetch.link(project, tmp_path)
    assert (tmp_path / "tools/bazel").read_text() == "x"
    with pytest.raises(SystemExit):
        fetch.link({"path": "build/kernel", "links": {"y": "missing"}}, tmp_path)


# check_config.py

def config(va, **changes):
    values = {
        "ARM64": "y", "ARM64_4K_PAGES": "y", "PAGE_SHIFT": "12", "ARM64_VA_BITS": va, f"ARM64_VA_BITS_{va}": "y",
        "PGTABLE_LEVELS": {"39": "3", "48": "4"}[va], "ARCH_MMAP_RND_BITS": {"39": "18", "48": "33"}[va],
        "SECURITY_SELINUX": "y", "COMPAT": "y", **changes}
    return check_config.parse("".join(f"CONFIG_{k}={v}\n" for k, v in values.items()))


@pytest.mark.parametrize("va", ["39", "48"])
def test_config_accepts_only_its_own_layout(va):
    assert check_config.problems(config(va), va) == []
    assert check_config.problems(config(va), {"39": "48", "48": "39"}[va])


@pytest.mark.parametrize("change", [
    {"PGTABLE_LEVELS": "3"}, {"ARM64_16K_PAGES": "y"}, {"PAGE_SHIFT": "14"}, {"ARCH_MMAP_RND_BITS": "24"},
    {"ARM64_VA_BITS_39": "y"}, {"SECURITY_SELINUX": "n"},
])
def test_config_rejects_wrong_values(change):
    assert check_config.problems(config("48", **change), "48")


def test_config_reports_values_kconfig_dropped():
    wanted = check_config.parse("CONFIG_KEPT=y\nCONFIG_DROPPED=m\n# CONFIG_OFF is not set\n")
    assert check_config.problems(config("39", KEPT="y"), "39", wanted) == ["CONFIG_DROPPED is n, wanted m"]


# check_flags.py

NAMES = [f"F{i}" for i in range(11)]
TYPES = [f"t{i}" for i in range(9)]
OBJSEC = ("".join(f"#define TSEC_FLAG_{n} (1 << {i})\n" for i, n in enumerate(NAMES))
          + "#define TSEC_ALL_DENY_EXECUTE_FLAGS (\\\n\tTSEC_FLAG_F0 | \\\n\tTSEC_FLAG_F1 | \\\n0)\n"
          + "#define TSEC_ALL_FLAGS (\\\n\tTSEC_ALL_DENY_EXECUTE_FLAGS | \\\n"
          + "".join(f"\tTSEC_FLAG_{n} | \\\n" for n in NAMES[2:]) + "0)\n")
JAVA = "    public static final long F0 = 1;\n" + "".join(
    f"    public static final long {n} = (1 << {i});\n" for i, n in enumerate(NAMES) if i)
SELINUXFS = "".join(f"\tRESOLVE_TYPE({t});\n" for t in TYPES)
SECURITY = "struct context_types {\n" + "".join(f"\tu32 {t};\n" for t in TYPES) + "};\n"
GOOD = {"objsec": OBJSEC, "java": JAVA, "selinuxfs": SELINUXFS, "security": SECURITY, "policy": set(TYPES)}


def test_flags_match():
    assert check_flags.problems(**GOOD) == []


@pytest.mark.parametrize("change", [
    {"objsec": OBJSEC.replace("F3 (1 << 3)", "F3 (1 << 4)")},
    {"objsec": OBJSEC.replace("\tTSEC_FLAG_F5 | \\\n", "")},
    {"objsec": OBJSEC.replace("#define TSEC_FLAG_F6 (1 << 6)\n", "")},
    {"java": JAVA.replace("F9 = (1 << 9)", "F9 = (1 << 8)")},
    {"java": JAVA + "    public static final long EXTRA = (1 << 11);\n"},
    {"java": ""},
    {"selinuxfs": SELINUXFS.replace("\tRESOLVE_TYPE(t4);\n", "")},
    {"security": SECURITY.replace("\tu32 t4;\n", "")},
    {"policy": set(TYPES) - {"t8"}},
])
def test_flags_mismatch_is_found(change):
    assert check_flags.problems(**{**GOOD, **change})


def test_policy_types_ignores_microdroid(tmp_path):
    for folder, name in (("public", "real"), ("microdroid/system/public", "guest_only")):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "a.te").write_text(f"type {name}, domain;\n# type commented;\n")
    assert check_flags.policy_types(tmp_path) == {"real"}


# check_patches.py

PATCH = """From x Mon Sep 17 00:00:00 2001
From: A <a@example.org>
Date: Mon, 1 Jan 2024 00:00:00 +0000
Subject: [PATCH] x

---
diff --git a/f b/f
--- a/f
+++ b/f
@@ -1,3 +1,4 @@
 a
-b
+c
+--- d
 e
"""


def test_moved_patch_is_equal_but_changed_patch_is_not():
    assert check_patches.changes(PATCH) == {"f": ["-b", "+c", "+--- d"]}
    assert check_patches.problems("p", PATCH.replace("@@ -1,3 +1,4 @@", "@@ -50,3 +50,4 @@"), PATCH) == []
    for old, new in (("+c", "+x"), ("-b\n", " b\n"), ("From: A", "From: B"), ("b/f", "b/g")):
        assert check_patches.problems("p", PATCH.replace(old, new), PATCH)
    assert check_patches.problems("p", PATCH, PATCH.split("diff --git")[0])


# baseline.py and check_symbols.py

def module(imports, exports, vermagic="6.12 test"):
    """Build a minimal arm64 .ko."""
    names = [*imports, *(f"__ksymtab_{e}" for e in exports)]
    strtab, symbols = b"\0", struct.pack("<I2BH2Q", 0, 0, 0, 0, 0, 0)
    for i, name in enumerate(names):
        symbols += struct.pack("<I2BH2Q", len(strtab), 0x10, 0, 0 if i < len(imports) else 1, 0, 0)
        strtab += name.encode() + b"\0"
    bodies = [(".modinfo", f"license=GPL\0vermagic={vermagic} \0".encode(), 0), (".symtab", symbols, 3), (".strtab", strtab, 0)]
    shstr = b"\0" + b"".join(n.encode() + b"\0" for n, _, _ in bodies) + b".shstrtab\0"
    bodies.append((".shstrtab", shstr, 0))
    data, headers = b"", [bytes(64)]
    for name, body, link in bodies:
        headers.append(struct.pack("<2I4Q2I2Q", shstr.index(name.encode() + b"\0"), 1, 0, 0, 64 + len(data), len(body), link, 0, 1, 0))
        data += body
    header = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<2HI3QI6H", 1, 183, 1, 0, 0, 64 + len(data), 0, 64, 0, 0, 64, 5, 4)
    return header + data + b"".join(headers)


def test_read_module():
    assert baseline.read_module(module(["a", "b"], ["c"])) == ({"a", "b"}, {"c"}, "6.12 test")
    with pytest.raises(ValueError):
        baseline.read_module(b"\x7fELF\x01\x01" + bytes(60))
    with pytest.raises(ValueError):
        baseline.read_module(b"not a module")


def test_baseline_then_symbol_report(tmp_path):
    parts = {"vendor_boot": {"v1.ko": module(["core_a", "from_v2"], [])},
             "vendor_dlkm": {"v2.ko": module(["core_b", "from_gki"], ["from_v2"])},
             "system_dlkm": {"g.ko": module(["not_vendor"], ["from_gki"]), "zram.ko": module([], [])}}
    # A vendor driver that shares its name with one of Google's still counts.
    parts["vendor_dlkm"]["zram.ko"] = module(["core_z"], ["from_v2"])
    for part, files in parts.items():
        (tmp_path / part).mkdir()
        for name, data in files.items():
            (tmp_path / part / name).write_bytes(data)
        (tmp_path / part / "modules.load").write_text("".join(f"kernel/{n}\n" for n in files))
        (tmp_path / part / "modules.dep").write_text("".join(f"/lib/modules/{n}: /lib/modules/z.ko\n" for n in files))
    out = tmp_path / "out"
    script = [sys.executable, "-I", str(KERNEL / "baseline.py"), str(out)]
    subprocess.run([*script, *(f"{p}={tmp_path / p}" for p in parts)], check=True)
    assert (out / "core_symbols_needed.txt").read_text() == "core_a\ncore_b\ncore_z\nfrom_gki\n"
    assert (out / "vendor_boot.modules.load").read_text() == "v1.ko\n"
    assert (out / "vendor_dlkm.modules.dep").read_text() == "v2.ko: z.ko\nzram.ko: z.ko\n"
    assert "vendor_boot 1 6.12 test" in (out / "vermagic.txt").read_text()
    assert subprocess.run([*script, f"vendor_boot={tmp_path / 'vendor_boot'}"], capture_output=True).returncode != 0

    symvers = tmp_path / "Module.symvers"
    symvers.write_text("0x1\tcore_a\tvmlinux\tEXPORT_SYMBOL\t\n0x2\tfrom_gki\tg\tEXPORT_SYMBOL_GPL\t\n")
    report = [sys.executable, "-I", str(KERNEL / "check_symbols.py"), str(symvers), str(out / "core_symbols_needed.txt")]
    result = subprocess.run(report, capture_output=True, text=True)
    assert result.returncode != 0 and result.stdout == "core_b\ncore_z\n" and "2 symbols" in result.stderr
    needed = out / "core_symbols_needed.txt"
    known, = check_symbols.KNOWN
    needed.write_text(f"core_a\n{known}\n")
    result = subprocess.run(report, capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout == known + "\n"
    needed.write_text("")
    assert subprocess.run(report, capture_output=True).returncode != 0
    needed.write_text("core_a\n")
    symvers.write_text("")
    assert subprocess.run(report, capture_output=True).returncode != 0


# collect.py and build_full.sh

def built_module(symbol, checksum, release="6.12.81-4k", gpl=True, crc=True, extra=()):
    """Build a minimal .ko exporting one symbol with a checksum."""
    names = [("__ksymtab_" + symbol, 5, 0)] + [("__crc_" + symbol, 6, 4)] * crc
    strtab, symbols = b"\0", bytes(24)
    for name, section, value in names:
        symbols += struct.pack("<I2BH2Q", len(strtab), 0, 0, section, value, 0)
        strtab += name.encode() + b"\0"
    bodies = [(".modinfo", 1, f"vermagic={release} SMP \0".encode(), 0), (".symtab", 2, symbols, 3), (".strtab", 3, strtab, 0),
              (".shstrtab", 3, None, 0), ("__ksymtab_gpl" if gpl else "__ksymtab", 1, bytes(8), 0),
              ("__kcrctab", 1, struct.pack("<2I", 0, checksum), 0), *extra]
    shstr = b"\0" + b"".join(b[0].encode() + b"\0" for b in bodies)
    data, headers = b"", [bytes(64)]
    for name, kind, body, link in bodies:
        body = shstr if body is None else body
        start = shstr.index(b"\0" + name.encode() + b"\0") + 1
        headers.append(struct.pack("<2I4Q2I2Q", start, kind, 0, 0, 64 + len(data), len(body), link, 0, 1, 0))
        data += body
    header = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<2HI3QI6H", 1, 183, 1, 0, 0, 64 + len(data), 0, 64, 0, 0, 64, len(headers), 4)
    return header + data + b"".join(headers)


HEADERS = ("linux/msm_ipa.h", "linux/qti-smmu-proxy.h", "linux/msm_audio.h", "display/drm/sde_drm.h")


def pack_headers(folder, names, prefix="usr/include/"):
    with tarfile.open(folder / "canoe_perf_kernel-uapi-headers.tar.gz", "w:gz") as tar:
        for name in names:
            entry = tarfile.TarInfo(prefix + name)
            entry.size = len(name)
            tar.addfile(entry, io.BytesIO(name.encode()))


DIST_FILES = (KERNEL / "dist_files.txt").read_text().split()


@pytest.fixture
def dist(tmp_path):
    """Every file LineageOS's rules put in dist, but two stand-in drivers, plus the symbol list build_full.sh adds."""
    folder, lists = tmp_path / "dist", tmp_path / "lists"
    (folder / "out_dir").mkdir(parents=True)
    (folder / "out_dir/.config").write_text("CONFIG_X=y\n")
    for name in DIST_FILES:
        if not name.endswith(".ko"):
            (folder / name).write_text("" if name == "Module.symvers" else name)
    lists.mkdir()
    (folder / "Image").write_bytes(b"x\0Linux version 6.12.81-4k (build-user@build-host) y\0Linux version %s (%s@%s)\0")
    (folder / "vmlinux.symvers").write_text("0x00000001\tcore\tvmlinux\tEXPORT_SYMBOL\t\n")
    (folder / "a.ko").write_bytes(built_module("from_a", 0xABC))
    (folder / "b.ko").write_bytes(built_module("from_b", 2, gpl=False))
    (folder / "system_dlkm.modules.load").write_text("kernel/drivers/a.ko\n")
    for place in collect.PLACES[1:]:
        (lists / f"modules.load.{place}").write_text("b.ko\na.ko\n")
    (folder / "dtb.img").write_text("".join(sorted(n for n in DIST_FILES if n.endswith(".dtb"))))
    audio = tmp_path / "audio"
    (audio / "linux").mkdir(parents=True)
    (audio / "linux/msm_audio.h").write_text("source")
    pack_headers(folder, HEADERS)
    return folder, lists, audio, tmp_path / "result"


def run_collect(dist):
    return subprocess.run([sys.executable, str(KERNEL / "collect.py"), *map(str, dist)], capture_output=True, text=True)


def test_collect_makes_the_agreed_layout(dist):
    result = run_collect(dist)
    assert result.returncode == 0, result.stderr
    out = dist[-1]
    assert sorted(p.name for p in out.iterdir()) == [
        "Image", "Module.symvers", "dtb", "dtb.img", "dtbo.img", "include", "kernel.release", "modules",
        "modules.load.recovery", "modules.load.system_dlkm", "modules.load.vendor_boot", "modules.load.vendor_dlkm",
        "system_dlkm.modules.blocklist"]
    assert sorted(p.name for p in (out / "dtb").iterdir()) == [n for n in DIST_FILES if n.endswith(".dtb")]
    assert sorted(str(p.relative_to(out / "include")) for p in (out / "include").rglob("*.h")) == [
        "audio/linux/msm_audio.h", "display/drm/sde_drm.h", "linux/msm_ipa.h", "linux/qti-smmu-proxy.h"]
    assert (out / "include/audio/linux/msm_audio.h").read_text() == "linux/msm_audio.h"
    assert (out / "kernel.release").read_text() == "6.12.81-4k\n"
    assert (out / "modules.load.system_dlkm").read_text() == "a.ko\n"
    assert (out / "modules.load.recovery").read_text() == "b.ko\na.ko\n"
    assert (out / "Module.symvers").read_text().splitlines() == [
        "0x00000001\tcore\tvmlinux\tEXPORT_SYMBOL\t", "0x00000abc\tfrom_a\ta\tEXPORT_SYMBOL_GPL\t",
        "0x00000002\tfrom_b\tb\tEXPORT_SYMBOL\t"]
    assert sorted(p.name for p in (out / "modules").iterdir()) == ["a.ko", "b.ko"]


def fill_dist(dist):
    """Replace the two stand-in drivers with one of every driver LineageOS's rules name."""
    folder, lists = dist[:2]
    for name in ("a.ko", "b.ko"):
        (folder / name).unlink()
    drivers = [n for n in DIST_FILES if n.endswith(".ko")]
    for i, name in enumerate(drivers):
        (folder / name).write_bytes(built_module(f"from_{i}", i))
    (folder / "system_dlkm.modules.load").write_text("kernel/net/can/can.ko\n")
    for place, source in {"vendor_dlkm": "vendor_dlkm.modules.load", "vendor_boot": "vendor_boot.modules.load",
                          "recovery": "vendor_boot.modules.load.recovery"}.items():
        stock = (KERNEL / "baseline" / source).read_text().split()
        (lists / f"modules.load.{place}").write_text("".join(f"{n}\n" for n in stock if n in drivers))
    return drivers


def test_collect_leaves_out_the_spare_video_driver_only(dist):
    (dist[0] / "msm_video.ko").write_bytes(built_module("msm_vidc_fw_dump", 5))
    (dist[0] / "video.ko").write_bytes(built_module("msm_vidc_fw_dump", 5))
    result = run_collect(dist)
    assert result.returncode == 0, result.stderr
    assert (run_record(dist) / "errors.txt").read_text() == ""
    assert not (dist[-1] / "modules/video.ko").exists() and (dist[-1] / "modules/msm_video.ko").exists()
    (dist[0] / "other.ko").write_bytes(built_module("msm_vidc_fw_dump", 5))
    assert "exported by msm_video.ko and other.ko" in run_collect(dist).stderr


def test_collect_stops_if_a_load_list_wants_a_left_out_driver(dist):
    (dist[0] / "video.ko").write_bytes(built_module("from_video", 5))
    (dist[1] / "modules.load.vendor_dlkm").write_text("video.ko\n")
    assert "wants video.ko" in run_collect(dist).stderr


def test_collect_a_full_size_build(dist):
    drivers = fill_dist(dist)
    result = run_collect(dist)
    assert result.returncode == 0, result.stderr
    assert result.stdout == f"6.12.81-4k: {len(drivers) - 1} drivers, {len(drivers)} symbols\n"
    assert len(drivers) == 640


def run_record(dist):
    out = dist[0].parent / "record"
    result = subprocess.run([sys.executable, str(KERNEL / "record.py"), str(dist[0]), str(out)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return out


def test_record_a_full_size_build(dist):
    fill_dist(dist)
    out = run_record(dist)
    assert (out / "errors.txt").read_text() == ""
    assert (out / "differences.txt").read_text() == ""
    rows = [line.split(" ", 2) for line in (out / "files.txt").read_text().splitlines()]
    assert {name for _, _, name in rows} == {*DIST_FILES, "vmlinux.symvers", "out_dir/.config"}
    size, digest, _ = next(r for r in rows if r[2] == "super.img")
    assert (int(size), digest) == (9, hashlib.sha256(b"super.img").hexdigest())
    assert len((out / "Module.symvers").read_text().splitlines()) == 640
    assert len((out / "vermagic.txt").read_text().splitlines()) == 640
    assert "usr/include/linux/msm_ipa.h" in (out / "headers.txt").read_text().split()


def test_record_never_copies_drivers_or_images(dist):
    out = run_record(dist)
    assert sorted(p.name for p in out.iterdir()) == [
        "Module.symvers", "differences.txt", "errors.txt", "files.txt", "headers.txt", "imports.txt", "modules.dep", "modules.load",
        "system_dlkm.modules.blocklist", "system_dlkm.modules.load", "vendor_boot.modules.load", "vendor_dlkm.modules.blocklist",
        "vendor_dlkm.modules.load", "vermagic.txt", "vmlinux.symvers"]


def test_record_lists_missing_and_unexpected_files(dist):
    lines = (run_record(dist) / "differences.txt").read_text().splitlines()
    assert "+a.ko" in lines and "-lkdtm.ko" not in lines and "-msm_drm.ko" in lines


@pytest.mark.parametrize("breakage, part", [
    (lambda d: (d / "vmlinux.symvers").unlink(), "symbols"),
    (lambda d: (d / "a.ko").write_bytes(b"broken"), "symbols"),
    (lambda d: (d / "b.ko").write_bytes(built_module("core", 2)), "symbols"),
    (lambda d: (d / "canoe_perf_kernel-uapi-headers.tar.gz").write_bytes(b"broken"), "headers"),
])
def test_record_keeps_everything_else_when_one_part_fails(dist, breakage, part):
    breakage(dist[0])
    out = run_record(dist)
    assert f"{part}: " in (out / "errors.txt").read_text()
    assert "super.img" in (out / "files.txt").read_text()
    assert (out / "system_dlkm.modules.load").read_text() == "kernel/drivers/a.ko\n"
    if part == "headers":
        assert "\tfrom_a\ta\t" in (out / "Module.symvers").read_text()


def test_record_reads_import_checksums(dist):
    entry = struct.pack("<Q56s", 0xABC, b"needed_symbol")
    data = built_module("from_a", 1, extra=[("__versions", 1, entry, 0)])
    (dist[0] / "a.ko").write_bytes(data)
    assert (run_record(dist) / "imports.txt").read_text() == "a.ko 0x00000abc needed_symbol\n"


DEVICE = pathlib.Path(os.environ.get("DEVICE_DIR", KERNEL.parent / "device"))


@pytest.mark.skipif(not (DEVICE / "apply.py").exists(), reason="device/ is on another branch; set DEVICE_DIR")
def test_device_apply_accepts_the_layout(dist, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(DEVICE))
    apply = importlib.import_module("apply")
    (dist[0] / "c.ko").write_bytes(built_module("from_c", 3))
    (dist[1] / "modules.load.vendor_dlkm").write_text("c.ko\n")
    for place in ("vendor_boot", "recovery"):
        (dist[1] / f"modules.load.{place}").write_text("b.ko\n")
    result = run_collect(dist)
    assert result.returncode == 0, result.stderr
    top = tmp_path / "top"
    for name in ("uapi/asm-arm64", "android/uapi"):
        (top / "bionic/libc/kernel" / name).mkdir(parents=True)
    apply.import_kernel(top, dist[-1])
    apply.import_headers(top, dist[-1] / "include")
    kernel = top / apply.KERNEL
    assert [p.name for p in kernel.glob("*/*.ko")].count("c.ko") == 1 and (kernel / "vendor_dlkm/c.ko").is_file()
    assert sorted(p.name for p in (kernel / "dtb").iterdir()) == [n for n in DIST_FILES if n.endswith(".dtb")]
    for name in apply.NEEDED_HEADERS:
        assert (top / apply.HEADERS / "include" / name).is_file()


@pytest.mark.parametrize("breakage", [
    lambda d, l: (d / "b.ko").unlink(),
    lambda d, l: (d / "b.ko").write_bytes(built_module("from_b", 2, release="6.12.69-other")),
    lambda d, l: (d / "b.ko").write_bytes(built_module("from_a", 2)),
    lambda d, l: (d / "b.ko").write_bytes(built_module("core", 2)),
    lambda d, l: (d / "b.ko").write_bytes(built_module("from_b", 2, crc=False)),
    lambda d, l: (d / "Image").write_bytes(b"no version"),
    lambda d, l: (d / "vmlinux.symvers").unlink(),
    lambda d, l: (d / "dtbo.img").unlink(),
    lambda d, l: (l / "modules.load.recovery").write_text(""),
    lambda d, l: (d / "system_dlkm.modules.load").unlink(),
    lambda d, l: (d / "system_dlkm.modules.blocklist").unlink(),
    lambda d, l: (d / "canoe.dtb").unlink(),
    lambda d, l: [p.unlink() for p in d.glob("*.dtb")],
    lambda d, l: (d / "canoe_perf_kernel-uapi-headers.tar.gz").unlink(),
    lambda d, l: pack_headers(d, [n for n in HEADERS if "audio" not in n]),
    lambda d, l: pack_headers(d, HEADERS, prefix="../"),
    lambda d, l: (l.parent / "audio/linux/msm_audio.h").unlink(),
])
def test_collect_fails_on_an_incomplete_build(dist, breakage):
    breakage(*dist[:2])
    assert run_collect(dist).returncode != 0


FAKE_BAZEL = """#!/usr/bin/env bash
set -e
for argument; do case $argument in --destdir=*) dist=${argument#*=} ;; --output_root=*) root=${argument#*=} ;; esac; done
echo built >> "$FAKE_LOG"
[ -z "$FAKE_CRASH" ] || exit 1
cp -R "$FAKE_DIST" "$dist"
rm "$dist/vmlinux.symvers"
[ -z "$FAKE_BROKEN" ] || rm "$dist/a.ko"
mkdir -p "$root/x/sandbox/bin/common/kernel_aarch64"
touch "$root/x/sandbox/bin/common/kernel_aarch64/vmlinux.symvers"
for config in $FAKE_CONFIGS; do
  mkdir -p "$root/x/$config/bin/common/kernel_aarch64"
  cp -f "$FAKE_DIST/vmlinux.symvers" "$root/x/$config/bin/common/kernel_aarch64/"
  [ "$config" != different ] || echo >> "$root/x/$config/bin/common/kernel_aarch64/vmlinux.symvers"
  chmod a-w "$root/x/$config/bin/common/kernel_aarch64/vmlinux.symvers"
done
"""
FAKE_FETCH = """import os, pathlib, shutil, sys
root, mode = pathlib.Path(sys.argv[1]), sys.argv[2]
if mode == "lists":
    shutil.copytree(os.environ["FAKE_LISTS"], root, dirs_exist_ok=True)
elif mode == "full":
    (root / "tools").mkdir(parents=True, exist_ok=True)
    (root / "tools/bazel").write_text(os.environ["FAKE_BAZEL"])
    (root / "tools/bazel").chmod(0o755)
    audio = root / "vendor/oneplus/sm8850-modules/qcom/opensource/audio-kernel/include/uapi/audio"
    shutil.copytree(os.environ["FAKE_AUDIO"], audio, dirs_exist_ok=True)
elif mode == "manifest":
    print("<manifest/>")
"""


@pytest.fixture
def full_build(dist, tmp_path):
    """Run a copy of build_full.sh with stand-ins for Bazel and the downloads."""
    scripts = tmp_path / "kernel"
    scripts.mkdir()
    for name in ("build_full.sh", "collect.py", "baseline.py", "record.py", "dist_files.txt"):
        shutil.copy(KERNEL / name, scripts)
    (scripts / "fetch.py").write_text(FAKE_FETCH)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/uname").write_text("#!/bin/sh\necho Linux x86_64\n")
    (tmp_path / "bin/uname").chmod(0o755)

    def run(*options, stage="A", configs="one", broken="", crash=""):
        env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "FAKE_BAZEL": FAKE_BAZEL, "FAKE_CONFIGS": configs,
               "FAKE_BROKEN": broken, "FAKE_CRASH": crash, "FAKE_LOG": str(tmp_path / "log"), "FAKE_DIST": str(dist[0]),
               "FAKE_LISTS": str(dist[1]), "FAKE_AUDIO": str(dist[2]), "TRIM": "0"}
        return subprocess.run([str(scripts / "build_full.sh"), stage, "work", "out", *options], cwd=tmp_path, env=env,
                              capture_output=True, text=True)
    return run


def test_collect_option_finishes_a_failed_collection_without_building(full_build, dist, tmp_path):
    assert full_build(broken="1").returncode != 0
    shutil.copy(dist[0] / "a.ko", tmp_path / "work/dist")
    for _ in range(2):
        result = full_build("--collect")
        assert result.returncode == 0, result.stderr
    assert (tmp_path / "out/kernel.release").read_text() == "6.12.81-4k\n"
    assert (tmp_path / "log").read_text() == "built\n"


def test_collect_option_refuses_without_a_finished_build_of_that_stage(full_build, tmp_path):
    assert "no finished stage A build" in full_build("--collect").stderr
    assert full_build().returncode == 0
    assert "no finished stage B build" in full_build("--collect", stage="B").stderr
    assert (tmp_path / "out/kernel.release").exists()
    assert full_build(crash="1").returncode != 0
    assert "no finished stage A build" in full_build("--collect").stderr


@pytest.mark.parametrize("configs, broken, error", [
    ("arm64-fastbuild", "", ""), ("one two", "", ""), ("", "", "made no vmlinux.symvers"),
    ("one different", "", "made different vmlinux.symvers"), ("one", "1", "wants a.ko, which was not built")])
def test_build_full_whole_script_with_a_stand_in_for_bazel(full_build, tmp_path, configs, broken, error):
    for _ in range(2):
        result = full_build(configs=configs, broken=broken)
        assert (result.returncode == 0) == (not error), result.stderr
        assert "super.img" in (tmp_path / "work/record/files.txt").read_text()
    if not error:
        assert (tmp_path / "out/kernel.release").read_text() == "6.12.81-4k\n"
        assert "\tcore\tvmlinux\t" in (tmp_path / "out/Module.symvers").read_text()
    else:
        assert error in result.stderr and not (tmp_path / "out/kernel.release").exists()


@pytest.mark.parametrize("arguments", [[], ["A"], ["D", "work", "out"], ["A", "work", "out", "--dryrun"]])
def test_build_full_rejects_bad_arguments(tmp_path, arguments):
    result = subprocess.run([str(KERNEL / "build_full.sh"), *arguments], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode != 0 and "build_full.sh:" in result.stderr
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform != "linux", reason="build_full.sh needs Linux")
def test_build_full_keeps_folders_it_did_not_make(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out/precious").write_text("x")
    result = subprocess.run([str(KERNEL / "build_full.sh"), "A", "work", "out"], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode != 0 and "did not make" in result.stderr
    assert (tmp_path / "out/precious").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="build_full.sh needs Linux")
def test_build_full_rejects_output_inside_the_work_folder(tmp_path):
    result = subprocess.run([str(KERNEL / "build_full.sh"), "A", "work", "work/out"], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode != 0 and "outside WORK_DIR" in result.stderr


def test_committed_baseline_holds_names_only():
    files = sorted((KERNEL / "baseline").iterdir())
    assert files and all(f.suffix == ".txt" or ".modules." in f.name for f in files)
    for path in files:
        if path.name != "vermagic.txt":
            assert re.fullmatch(r"(?:[\w.$-]+:?(?: [\w.-]+)*\n)+", path.read_text()), path.name


# Whole flow against the real kernel; set KERNEL_TREE to a clean checkout of the pinned commit.

@pytest.mark.skipif("KERNEL_TREE" not in os.environ, reason="KERNEL_TREE is not set")
def test_real_series_applies_and_rejects_a_changed_tree(tmp_path):
    # Beside the kernel tree, because it needs a case-sensitive disk.
    tree = pathlib.Path(os.environ["KERNEL_TREE"]).resolve().parent / f"test-{tmp_path.name}"
    git(os.environ["KERNEL_TREE"], "worktree", "add", "-q", "--detach", str(tree))
    try:
        run = [str(KERNEL / "apply.sh"), str(tree)]
        assert subprocess.run([*run, "01-flags", "02-va48"], capture_output=True).returncode == 0
        text = (tree / "security/selinux/selinuxfs.c").read_text()
        load = text[text.index("static ssize_t sel_write_load"):]
        load = load[:load.index("\n}\n")]
        steps = ["mutex_lock(", "security_load_policy(", "resolve_context_types(", "sel_make_policy_nodes(",
                 "selinux_state.types = types", "selinux_policy_commit(", "mutex_unlock(", "vfree("]
        assert [load.index(s) for s in steps] == sorted(load.index(s) for s in steps)
        git(tree, "reset", "-q", "--hard")
        assert subprocess.run([*run, "02-va48"], capture_output=True).returncode != 0
    finally:
        git(os.environ["KERNEL_TREE"], "worktree", "remove", "--force", str(tree))

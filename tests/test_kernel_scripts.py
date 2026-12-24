import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys

import pytest

KERNEL = pathlib.Path(__file__).parents[1] / "kernel"
sys.path.insert(0, str(KERNEL))
import baseline
import check_config
import check_flags
import check_patches
import check_symbols
import fetch

EXPECTED = {
    "01-flags": "ffb17b8b81 481a3f50ab dab8395f16 41fdf400ab ac12ea9d9e e47485ff2a "
                "416f64ea62 bd9d36365d f8b83eab8f 0eed82a0a5 e66723fb2e",
    "02-va48": "ef4d6fb8f3 758677a40c 40acc8b860 0c7ad4bd56 903b0b79c0 3d5cb74864",
}


# sources.json

def test_every_source_is_pinned_to_a_full_commit():
    sources = json.loads((KERNEL / "sources.json").read_text())
    pins = [sources["manifest"], sources["build_rules"], sources["patches"], *sources["projects"],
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

def test_workflow_is_locked_down():
    text = (KERNEL.parent / ".github/workflows/kernel.yml").read_text()
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", u) for u in uses)
    assert re.findall(r"permissions:\n((?:  .*\n)+)", text) == ["  contents: read\n"]
    assert not re.search(r"secrets\.|actions/cache|ccache|pull_request", text)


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
             "system_dlkm": {"g.ko": module(["not_vendor"], ["from_gki"])}}
    for part, files in parts.items():
        (tmp_path / part).mkdir()
        for name, data in files.items():
            (tmp_path / part / name).write_bytes(data)
        (tmp_path / part / "modules.load").write_text("".join(f"kernel/{n}\n" for n in files))
        (tmp_path / part / "modules.dep").write_text("".join(f"/lib/modules/{n}: /lib/modules/z.ko\n" for n in files))
    out = tmp_path / "out"
    script = [sys.executable, "-I", str(KERNEL / "baseline.py"), str(out)]
    subprocess.run([*script, *(f"{p}={tmp_path / p}" for p in parts)], check=True)
    assert (out / "core_symbols_needed.txt").read_text() == "core_a\ncore_b\nfrom_gki\n"
    assert (out / "vendor_boot.modules.load").read_text() == "v1.ko\n"
    assert (out / "vendor_dlkm.modules.dep").read_text() == "v2.ko: z.ko\n"
    assert "vendor_boot 1 6.12 test" in (out / "vermagic.txt").read_text()
    assert subprocess.run([*script, f"vendor_boot={tmp_path / 'vendor_boot'}"], capture_output=True).returncode != 0

    symvers = tmp_path / "Module.symvers"
    symvers.write_text("0x1\tcore_a\tvmlinux\tEXPORT_SYMBOL\t\n0x2\tfrom_gki\tg\tEXPORT_SYMBOL_GPL\t\n")
    report = [sys.executable, "-I", str(KERNEL / "check_symbols.py"), str(symvers), str(out / "core_symbols_needed.txt")]
    assert subprocess.run(report, check=True, capture_output=True, text=True).stdout == "core_b\n"
    symvers.write_text("")
    assert subprocess.run(report, capture_output=True).returncode != 0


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

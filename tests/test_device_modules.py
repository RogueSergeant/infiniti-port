import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lint_modules", ROOT / "device/lint_modules.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
A, B = "hardware/qcom-caf/a", "vendor/oneplus/b"


def tree(top, **folders):
    for name, text in folders.items():
        path = top / {"a": A, "b": B, "root": "system/x", "mk": "device/oneplus/c"}[name]
        path.mkdir(parents=True, exist_ok=True)
        (path / ("c.mk" if name == "mk" else "Android.bp")).write_text(text)
    return m.lint(top)


def lib(name, more=""):
    return f'cc_library {{\n    name: "{name}",\n{more}\n}}\n'


SPACE = "soong_namespace {\n}\n"
NEEDS = '    shared_libs: ["liby"],'


def test_module_out_of_sight_is_found(tmp_path):
    found = tree(tmp_path, a=SPACE + lib("libx", NEEDS), b=SPACE + lib("liby"))
    assert found == [f"{A}: libx needs liby, which is only in {B}"]


@pytest.mark.parametrize("folders", [
    dict(a=f'soong_namespace {{\n    imports: ["{B}"],\n}}\n' + lib("libx", NEEDS), b=SPACE + lib("liby")),
    dict(a=SPACE + lib("libx", NEEDS) + lib("liby"), b=SPACE + lib("liby")),
    dict(a=SPACE + lib("libx", NEEDS), root=lib("liby"), b=SPACE + lib("liby")),
    dict(a=SPACE + lib("libx", f'    shared_libs: ["//{B}:liby"],'), b=SPACE + lib("liby")),
    dict(a=SPACE + lib("libx", '    // shared_libs: ["liby"],'), b=SPACE + lib("liby")),
    dict(a=SPACE + lib("libx", '    srcs: ["liby"],'), b=SPACE + lib("liby")),
    dict(a=SPACE + lib("libx", NEEDS))])
def test_visible_qualified_and_unknown_modules_pass(tmp_path, folders):
    assert tree(tmp_path, **folders) == []


def test_wrong_qualified_name_is_found(tmp_path):
    assert "does not exist" in tree(tmp_path, a=SPACE + lib("libx", f'    shared_libs: ["//{B}:libz"],'), b=SPACE + lib("liby"))[0]


SELECT = '    shared_libs: ["libc"] + select(soong_config_variable("n", "flag"), {\n        "true": ["liby"],\n        default: [],\n    }),'


def test_select_counts_only_when_a_makefile_sets_it(tmp_path):
    folders = dict(a=SPACE + lib("libx", SELECT), b=SPACE + lib("liby"))
    assert tree(tmp_path, **folders) == []
    assert "needs liby" in tree(tmp_path, mk="$(call soong_config_set_bool,n,flag,true)\n", **folders)[0]


def test_lineage_only_property_is_found(tmp_path):
    assert "export_cflags" in tree(tmp_path, a=lib("libx", '    export_cflags: ["-DX"],'))[0]


def test_command_line(tmp_path):
    def run(*args):
        return subprocess.run([sys.executable, ROOT / "device/lint_modules.py", *args], capture_output=True, text=True)
    tree(tmp_path, a=SPACE + lib("libx", NEEDS), b=SPACE + lib("liby"))
    assert run(tmp_path).returncode == 1 and "needs liby" in run(tmp_path).stderr
    (tmp_path / B / "Android.bp").write_text("")
    assert run(tmp_path).returncode == 0 and run().returncode == 1


needs_tree = pytest.mark.skipif(not os.environ.get("PORT_TREE"), reason="PORT_TREE must point to a source tree after apply.py")


@needs_tree
def test_real_tree():
    top = Path(os.environ["PORT_TREE"])
    for name in ("vendor/oneplus/sm8850-common", "vendor/oneplus/infiniti", "hardware/qcom-caf/sm8850"):
        assert (top / name / "Android.bp").is_file(), "without this file the check misses most problems"
    assert m.lint(top) == []


@needs_tree
def test_audio_options_match_the_product():
    """These decide the layout of objects shared with OnePlus's audio libraries, so every user must see the same values."""
    top = Path(os.environ["PORT_TREE"])
    pal = top / "hardware/qcom-caf/sm8850/audio/pal"
    header = (pal / "inc/PalDefs.h").read_text()
    ours = {k: v or "true" for k, v in re.findall(r"(?m)^#define PAL_VENDOR_(\w+) ?(\w*)$", header)}
    product = (top / "device/oneplus/sm8850-common/common.mk").read_text()
    theirs = {k.upper(): v for k, v in re.findall(r"soong_config_set(?:_bool)?,qtiaudio,(\w+),(\w+)\)", product)}
    assert ours == theirs and len(ours) == 8
    used = [p for p in pal.rglob("*") if p.suffix in (".h", ".cpp", ".c") and p.name != "PalDefs.h" and "PAL_VENDOR_" in p.read_text(errors="replace")]
    assert len(used) == 4
    for path in used:
        before = path.read_text().split("PAL_VENDOR_")[0]
        assert '#include "PalDefs.h"' in before or '#include "Device.h"' in before, path
    assert '#include "PalDefs.h"' in (pal / "device/inc/Device.h").read_text().split("PAL_VENDOR_")[0]

import importlib.util
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location("device_" + name, ROOT / f"device/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


p, v = load("lint_policy"), load("lint_vintf")
CONF = "type good, domain;\ntype hal_x_exec, exec_type;\n"


def test_permissive_domains_are_found():
    assert p.permissive("allow a b:file read;\n  permissive bad-app;\n# permissive note;\n") == ["bad-app"]


def test_undeclared_labels(tmp_path):
    contexts = tmp_path / "file_contexts"
    contexts.write_text("/a u:object_r:hal_x_exec:s0\n# /b u:object_r:comment:s0\n/c u:object_r:nope:s0\n")
    apps = tmp_path / "seapp_contexts"
    apps.write_text("user=_app domain=good type=missing_file\n")
    assert [x.split(": ")[1] for x in p.undeclared(CONF, [contexts, apps])] == ["nope", "missing_file"]


def test_conflicting_labels(tmp_path):
    f = tmp_path / "property_contexts"
    f.write_text("a.b u:object_r:one:s0 exact string\na.b u:object_r:one:s0\n")
    assert p.duplicates([f]) == []
    f.write_text("a.b u:object_r:one:s0\na.b u:object_r:two:s0\n")
    assert len(p.duplicates([f])) == 1


def test_policy_files_are_ordered(tmp_path):
    for name in ("z.te", "genfs_contexts", "attributes", "te_macros", "README", "security_classes"):
        (tmp_path / name).write_text("")
    assert [f.name for f in p.sources(tmp_path, ["."])] == ["security_classes", "te_macros", "attributes", "z.te", "genfs_contexts"]


def test_our_policy_has_no_broad_rules():
    patch = (ROOT / "device/patches/device/oneplus/sm8850-common/0001-graphene-base.patch").read_text()
    policy = [x[1:] for part in patch.split("diff --git ")[1:] if "/sepolicy/" in part.splitlines()[0]
              for x in part.splitlines() if x.startswith("+") and not x.startswith("+++")]
    assert policy and not [x for x in policy if "permissive" in x or "untrusted_app" in x or "self:capability" in x]


def hal(name, interface, instance, kind="aidl", version="1", tag="instance"):
    return (f'<hal format="{kind}"><name>{name}</name><version>{version}</version><interface><name>{interface}</name>'
            f"<{tag}>{instance}</{tag}></interface></hal>")


def check(tmp_path, rules, *offers):
    matrix = tmp_path / "matrix.xml"
    matrix.write_text(f"<compatibility-matrix>{rules}</compatibility-matrix>")
    files = []
    for i, offer in enumerate(offers):
        files.append(tmp_path / f"{i}.xml")
        files[-1].write_text(f'<manifest version="1.0" type="device">{offer}</manifest>')
    return v.lint(v.hal_names(matrix), files)


def test_known_and_unknown_hals(tmp_path):
    rule = hal("a.b", "IFoo", "default")
    assert check(tmp_path, rule, hal("a.b", "IFoo", "default", version="3")) == []
    assert check(tmp_path, rule, '<hal format="aidl"><name>a.b</name><fqname>IFoo/default</fqname></hal>') == []
    for bad in (hal("a.b", "IFoo", "other"), hal("a.b", "IBar", "default"), hal("a.c", "IFoo", "default"),
                hal("a.b", "IFoo", "default", kind="hidl", version="1.0")):
        assert "not in any" in check(tmp_path, rule, bad)[0]


def test_patterns_and_hidl_versions(tmp_path):
    assert check(tmp_path, hal("a", "I", "slot[0-9]", tag="regex-instance"), hal("a", "I", "slot2")) == []
    assert check(tmp_path, hal("a", "I", "slot[0-9]", tag="regex-instance"), hal("a", "I", "slotx"))
    rule = hal("a", "I", "d", kind="hidl", version="2.0-1")
    assert check(tmp_path, rule, hal("a", "I", "d", kind="hidl", version="2.1")) == []
    assert check(tmp_path, rule, hal("a", "I", "d", kind="hidl", version="1.0"))


def test_hal_offered_twice(tmp_path):
    offer = hal("a", "I", "d")
    assert "offered by" in check(tmp_path, offer, offer, offer)[0]


needs_tree = pytest.mark.skipif(not (os.environ.get("PORT_TREE") and os.environ.get("CHECKPOLICY")),
                                reason="set PORT_TREE and CHECKPOLICY to compile the real policy")


@needs_tree
@pytest.mark.parametrize("variant", ["user", "userdebug"])
def test_real_policy_compiles(variant):
    assert p.lint(Path(os.environ["PORT_TREE"]).resolve(), os.environ["CHECKPOLICY"], variant) == []


@needs_tree
@pytest.mark.parametrize("rule,message", [
    ("allow hal_nfc_default no_such_type:file read;", "unknown type"),
    ("allow hal_nfc_default system_data_file:file write;", "neverallow"),
    ("permissive hal_nfc_default;", "permissive: hal_nfc_default"),
    # Forbidding what the anti-rollback check needs must clash, which proves that the rules allow it.
    ("neverallow postinstall vendor_custom_ab_block_device:blk_file open;", "neverallow"),
    ("neverallow postinstall vendor_custom_ab_block_device:blk_file read;", "neverallow"),
    ("neverallow postinstall block_device:dir search;", "neverallow"),
    ("neverallow postinstall block_device:lnk_file read;", "neverallow"),
    # Updates installed from recovery must be able to start the check too.
    ("neverallow recovery postinstall:process transition;", "neverallow"),
    ("neverallow recovery postinstall_file:file execute;", "neverallow"),
    ("neverallow postinstall recovery:fifo_file write;", "neverallow")])
def test_real_policy_lint_catches_bad_rules(rule, message, monkeypatch, tmp_path):
    bad = tmp_path / "zz.te"
    bad.write_text(rule + "\n")
    original = p.sources

    def with_bad(root, dirs):
        files = original(root, dirs)
        files.insert(max(i for i, f in enumerate(files) if f.name.endswith(".te")) + 1, bad)
        return files
    monkeypatch.setattr(p, "sources", with_bad)
    assert message in "\n".join(p.lint(Path(os.environ["PORT_TREE"]).resolve(), os.environ["CHECKPOLICY"]))


@needs_tree
def test_anti_rollback_partition_has_the_label_the_rule_names():
    text = (Path(os.environ["PORT_TREE"]) / "device/qcom/sepolicy_vndr/sm8850/generic/vendor/canoe/file_contexts").read_text()
    rules = [x.split() for x in text.splitlines() if "/dev/block/platform/soc/1d84000.ufshc/by-name/" in x]
    for slot in "ab":
        name = f"/dev/block/platform/soc/1d84000.ufshc/by-name/xbl_config_{slot}"
        assert [r[-1] for r in rules if re.fullmatch(r[0], name)] == ["u:object_r:vendor_custom_ab_block_device:s0"]

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOSTS = Path(__file__).resolve().parents[1] / "hosts"
spec = importlib.util.spec_from_file_location("hosts_generate", HOSTS / "generate.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

ALLOW = g.allow_list((HOSTS / "allow.txt").read_text())
SOURCES = json.loads((HOSTS / "sources.json").read_text())
MUST_WORK = """api.starlingbank.com app.starlingbank.com uk.virginmoney.com online.virginmoney.com h.online-metrix.net
epdg.epc.mnc030.mcc234.pub.3gppnetwork.org ee.co.uk api.o2.co.uk mplusps.ims.vodafone.com www.three.co.uk giffgaff.com
releases.grapheneos.org connectivitycheck.grapheneos.network remoteprovisioning.grapheneos.org time.grapheneos.org
www.google.com connectivitycheck.gstatic.com connectivitycheck.android.com clients3.google.com
mtalk.google.com alt1-mtalk.google.com fcm.googleapis.com push.services.mozilla.com
play.google.com play.googleapis.com play-fe.googleapis.com r1.gvt1.com android.clients.google.com f-droid.org
apps.grapheneos.org""".split()


FRAUD_CHECKS = """bcdn-god.we-stats.com cfr.us.v2.we-stats.com log-dbff2e04.us.v2.we-stats.com api3.siftscience.com
cdn.siftscience.com cdn-gcp.siftscience.com hexagon-analytics.com 9e97cf8b099a.cdn4.forter.com
e44177b6b805.cdn4.forter.com fdfe4ed62699.cdn4.forter.com beacon.riskified.com c.riskified.com img.riskified.com
api-sdk.datadome.co collector-px8fcgygk4.px-cloud.net api.fpjs.io fpjscdn.net static.securedtouch.com
hub.securedtouch.com b.stats.paypal.com h.online-metrix.net nv-sdk.jumio.com""".split()
MARKETING = """braze.com sdk.fra-01.braze.eu sdk.iad-01.braze.com appboy.com appsflyer.com prod.sift.co ads.bluecava.com
perimeterx.widget.insent.ai client-analytics.braintreegateway.com""".split()


def make_text(names):
    return "".join(f"0.0.0.0 {n}\n" for n in names)


def test_domains_accepts_names_and_rejects_everything_else():
    text = ("0.0.0.0 Ads.Example.com # note\n127.0.0.1 tracker.example.net two.example.net\n::1 six.example.com\n"
            "# 0.0.0.0 comment.example.com\n0.0.0.0 localhost\n0.0.0.0 0.0.0.0\n0.0.0.0 1.2.3.4\n0.0.0.0 -bad.com\n"
            "0.0.0.0 a..com\n0.0.0.0 bad;name.com\n0.0.0.0 " + "a" * 64 + ".com\n8.8.8.8 redirect.example.com\n")
    assert g.domains(text) == {"ads.example.com", "tracker.example.net", "two.example.net"}


@pytest.mark.parametrize("name,expected", [("bank.com", True), ("api.bank.com", True), ("notbank.com", False),
                                           ("bank.com.evil.net", False), ("com", False)])
def test_allowed_matches_whole_labels(name, expected):
    assert g.allowed(name, {"bank.com"}) is expected


def test_allow_list_rejects_mistyped_lines():
    with pytest.raises(g.HostsError):
        g.allow_list("good.com\nhttps://bad.com/\n")


def test_essential_services_survive_a_list_that_blocks_them():
    listed = [n for n in MUST_WORK if n != "alt1-mtalk.google.com"]
    ads = [f"ad{i}.example.com" for i in range(5)]
    text = g.build(g.ORIGINAL, [make_text(listed + ads)], ALLOW, SOURCES, limits=(1, 10))
    assert g.domains(text) == set(ads)


def test_fraud_checks_are_allowed_and_marketing_is_not():
    text = g.build(g.ORIGINAL, [make_text(FRAUD_CHECKS + MARKETING)], ALLOW, SOURCES, limits=(1, 20))
    assert g.domains(text) == set(MARKETING)


def test_each_fraud_check_has_a_reason_and_is_needed():
    section = (HOSTS / "allow.txt").read_text().split("# Fraud and device checks", 1)[1].split("\n\n")[0]
    entries = [line.partition("#") for line in section.splitlines()[1:]]
    assert len(entries) == 13 and all(len(reason.split()) > 3 for _, _, reason in entries)
    names = {name.strip() for name, _, _ in entries}
    unused = {n for n in names if not any(g.allowed(x, {n}) for x in FRAUD_CHECKS)}
    assert unused == {"biocatch.com", "sift.com"}, "only the companies' own sites are allowed without being on a list"


def test_output_format():
    text = g.build(g.ORIGINAL, ["0.0.0.0 b.example.com\n0.0.0.0 a.example.com\n", "127.0.0.1 a.example.com\n"], set(),
                   SOURCES, limits=(1, 10))
    assert text.startswith(g.ORIGINAL)
    rules = [x for x in text[len(g.ORIGINAL):].splitlines() if x and x[0] != "#"]
    assert rules == ["0.0.0.0 a.example.com", ":: a.example.com", "0.0.0.0 b.example.com", ":: b.example.com"]
    assert SOURCES["commit"] in text and "MIT" in text and "CC BY 3.0" in text


def test_order_of_input_does_not_matter():
    names = [f"x{i}.example.com" for i in range(50)]
    first = g.build(g.ORIGINAL, [make_text(names)], set(), SOURCES, limits=(1, 100))
    assert first == g.build(g.ORIGINAL, [make_text(reversed(names))], set(), SOURCES, limits=(1, 100))


def test_wrong_original_and_wrong_size_are_refused():
    with pytest.raises(g.HostsError, match="original"):
        g.build("127.0.0.1 localhost\n", ["0.0.0.0 a.com\n"], set(), SOURCES, limits=(1, 10))
    with pytest.raises(g.HostsError, match="domains, expected"):
        g.build(g.ORIGINAL, ["0.0.0.0 a.com\n"], set(), SOURCES)


def test_load_checks_downloads_and_saved_files(tmp_path):
    data = b"0.0.0.0 a.com\n"
    sources = {"repository": "o/r", "commit": "c", "lists": [{"path": "d/h", "sha256": hashlib.sha256(data).hexdigest()}]}
    urls = []
    assert g.load(tmp_path, sources, lambda u: urls.append(u) or data) == [data.decode()]
    assert urls == ["https://raw.githubusercontent.com/o/r/c/d/h"]
    assert g.load(tmp_path, sources, lambda u: pytest.fail("downloaded again")) == [data.decode()]
    (tmp_path / "d_h").write_bytes(data + b"x")
    with pytest.raises(g.HostsError, match="SHA-256"):
        g.load(tmp_path, sources)
    with pytest.raises(g.HostsError, match="SHA-256"):
        g.load(tmp_path / "new", sources, lambda u: b"tampered")
    assert not (tmp_path / "new").exists()


def test_sources_are_pinned():
    assert len(SOURCES["commit"]) == 40
    assert all(len(x["sha256"]) == 64 for x in SOURCES["lists"])


@pytest.mark.skipif(not os.environ.get("PORT_NETWORK"), reason="set PORT_NETWORK=1 to download the lists")
def test_real_lists_end_to_end(tmp_path):
    outputs = []
    for name in ("one", "two"):
        (tmp_path / name).write_text(g.ORIGINAL)
        run = subprocess.run([sys.executable, "-I", HOSTS / "generate.py", tmp_path / name, tmp_path / "lists"],
                             capture_output=True, text=True)
        assert run.returncode == 0, run.stderr
        outputs.append((tmp_path / name).read_bytes())
    assert outputs[0] == outputs[1]
    lines = outputs[0].decode().splitlines()
    rules = [x for x in lines[2:] if x and x[0] != "#"]
    assert len(rules) == len(set(rules)) and max(map(len, lines)) < 8191
    blocked = g.domains(outputs[0].decode())
    assert not blocked & set(MUST_WORK + FRAUD_CHECKS) and set(MARKETING) <= blocked
    listed = set().union(*(g.domains(x.read_text()) for x in (tmp_path / "lists").iterdir()))
    assert set(FRAUD_CHECKS) <= listed, "the lists no longer block some of these"
    assert {x.split()[1] for x in rules if x.startswith(":: ")} == {x.split()[1] for x in rules if x.startswith("0.0.0.0 ")}

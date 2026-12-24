"""Add an ad and tracker blocklist to a hosts file.

generate.py HOSTS_FILE SOURCES_DIR

HOSTS_FILE must be GrapheneOS's original. SOURCES_DIR is where the pinned lists are kept; missing ones are downloaded.
Every list must match its recorded SHA-256. The same inputs always give the same file.
"""
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORIGINAL = "127.0.0.1       localhost\n::1             ip6-localhost\n"
LABEL = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
DOMAIN = re.compile(rf"(?:{LABEL}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])")
SINKS = {"0.0.0.0", "127.0.0.1"}
LIMITS = (5000, 15000)


class HostsError(Exception):
    pass


def download(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def load(folder, sources, fetch=download):
    texts = []
    for item in sources["lists"]:
        path = folder / item["path"].replace("/", "_")
        saved = path.is_file()
        data = path.read_bytes() if saved else fetch(
            f"https://raw.githubusercontent.com/{sources['repository']}/{sources['commit']}/{item['path']}")
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise HostsError(f"{path if saved else item['path']}: does not match its recorded SHA-256")
        if not saved:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        texts.append(data.decode())
    return texts


def domains(text):
    """Blocked names in a hosts file. Anything that is not a proper domain name is left out."""
    found = set()
    for line in text.splitlines():
        words = line.split("#")[0].lower().split()
        if words and words[0] in SINKS:
            found |= {w for w in words[1:] if len(w) <= 253 and DOMAIN.fullmatch(w)}
    return found


def allow_list(text):
    names = {line.split("#")[0].strip() for line in text.splitlines()} - {""}
    bad = sorted(n for n in names if not DOMAIN.fullmatch(n))
    if bad:
        raise HostsError(f"allow.txt: not domain names: {bad}")
    return names


def allowed(name, allow):
    parts = name.split(".")
    return any(".".join(parts[i:]) in allow for i in range(len(parts)))


def render(names, sources):
    head = [f"# Blocklist made from {sources['repository']} at {sources['commit']}"]
    head += [f"#   {item['path']}: {item['credit']}" for item in sources["lists"]]
    head += ["# Changed: merged, sorted and filtered by the infiniti port. No warranty from the list authors."]
    lines = [f"{address} {name}" for name in sorted(names) for address in ("0.0.0.0", "::")]
    return ORIGINAL + "\n" + "\n".join(head + lines) + "\n"


def build(original, texts, allow, sources, limits=LIMITS):
    if original != ORIGINAL:
        raise HostsError("the hosts file is not GrapheneOS's original")
    names = {n for text in texts for n in domains(text) if not allowed(n, allow)}
    if not limits[0] <= len(names) <= limits[1]:
        raise HostsError(f"{len(names)} domains, expected between {limits[0]} and {limits[1]}")
    return render(names, sources)


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    target, folder = map(Path, argv)
    sources = json.loads((HERE / "sources.json").read_text())
    try:
        text = build(target.read_text(), load(folder, sources), allow_list((HERE / "allow.txt").read_text()), sources)
    except (HostsError, OSError, UnicodeDecodeError) as error:
        sys.exit(str(error))
    target.write_text(text)
    print(f"{text.count(chr(10) + '0.0.0.0 ')} domains blocked")


if __name__ == "__main__":
    main(sys.argv[1:])

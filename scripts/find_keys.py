"""Look for our unlocked private keys inside files. Any hit means a key has reached a place it must not be.

find_keys.py UNLOCKED_KEYS_DIR NOTE FOLDER...

The name of each key it finds is added to the file NOTE at once, so that it is known even if the search is then stopped.

Exit codes: 0 nothing found, 10 a key was found, anything else means the search could not finish.

Android's tools include public test keys, so this looks for our own keys, not for keys in general.
It cannot see files that were already deleted. openssl_guard.sh stops those from being written.
"""
import base64
import os
import pathlib
import re
import sys
import zipfile

CHUNK = 1 << 24
FOUND = 10
OVERLAP = 1 << 15
SMALL = 1 << 20
PEM = re.compile(rb"-----BEGIN (?:RSA )?PRIVATE " rb"KEY-----([A-Za-z0-9+/=\s]+)")


def items(data):
    """The values of one DER list."""
    found, i = [], 0
    while i < len(data):
        size, i = data[i + 1], i + 2
        if size & 128:
            count = size & 127
            size, i = int.from_bytes(data[i:i + count], "big"), i + count
        found.append(data[i:i + size])
        i += size
    return found


def primes(der):
    """The two secret primes of an RSA key. Every unencrypted form of the key contains them."""
    parts = items(items(der)[0])
    if len(parts) < 9:
        parts = items(items(parts[2])[0])
    found = [parts[i].lstrip(b"\0") for i in (4, 5)]
    if min(map(len, found)) < 100:
        raise ValueError("unexpected kind of key")
    return found


def load(folder):
    folder = pathlib.Path(folder)
    keys = {}
    for path in sorted([*folder.glob("*.pk8"), *folder.glob("*.pem")]):
        data = path.read_bytes()
        if path.name.endswith(".x509.pem"):
            continue
        block = PEM.search(data)
        for prime in primes(base64.b64decode(block[1]) if block else data):
            keys[prime] = path.name
    if not keys:
        raise ValueError("no unlocked keys to look for")
    return keys


def search(data, keys):
    texts = [data]
    for block in PEM.finditer(data):
        try:
            texts.append(base64.b64decode(b"".join(block[1].split())))
        except ValueError:
            pass
    return {name for text in texts for prime, name in keys.items() if prime in text}


def scan_file(path, keys):
    found, tail = set(), b""
    with path.open("rb") as f:
        while data := f.read(CHUNK):
            found |= search(tail + data, keys)
            tail = data[-OVERLAP:]
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for item in z.infolist():
                if item.file_size <= SMALL:
                    found |= search(z.read(item), keys)
    return found


def scan(folders, keys, unread=None, found=lambda path, name: None):
    """Keys found, also passed to found() straight away. Adds what could not be searched to unread, or stops there if that is not given."""
    problems = []

    def skip(error):
        if unread is None:
            raise error
        unread.append(f"could not search {getattr(error, 'filename', None) or path}: {error!r}")

    for path in folders:
        for folder, _, names in os.walk(path, onerror=skip):
            for path in sorted(pathlib.Path(folder, n) for n in names):
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    for name in sorted(scan_file(path, keys)):
                        found(path, name)
                        problems.append(f"{path} contains the unlocked key {name}")
                except FileNotFoundError:
                    pass  # a tool deleted its own temporary file
                except Exception as error:  # damaged zips fail in many ways, and the rest must still be searched
                    skip(error)
    return problems


if __name__ == "__main__":
    keys, note, unread = load(sys.argv[1]), sys.argv[2], []

    def tell(path, name):
        print(f"{path} contains the unlocked key {name}", file=sys.stderr, flush=True)
        try:
            with open(note, "a") as f:
                f.write(name.rsplit(".", 1)[0] + "\n")
        except OSError as error:  # the key was still found
            print(f"could not note this: {error}", file=sys.stderr, flush=True)

    found = scan(sys.argv[3:], keys, unread, tell)
    for line in unread:
        print(line, file=sys.stderr)
    sys.exit(FOUND if found else 1 if unread else 0)

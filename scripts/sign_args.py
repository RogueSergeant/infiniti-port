"""Print the key options for sign_target_files_apks, one per line.

sign_args.py TARGET_FILES.zip KEYS_DIR

GrapheneOS lists every module by hand for Pixels. Reading the build's own lists gives the same result
and includes this phone's extra modules. Signing stops if anything has no key.
"""
import re
import sys
import zipfile

# Certificates that sign_target_files_apks -d already maps to our keys.
STANDARD = {"testkey", "devkey", "media", "shared", "platform", "networkstack", "sdk_sandbox", "bluetooth",
            "gmscompat_lib", "nfc"}
SECURITY = "build/make/target/product/security"
AVB_PARTITIONS = ("vbmeta", "boot", "dtbo", "recovery", "vbmeta_system", "vbmeta_vendor")
SPECIAL = ("PRESIGNED", "EXTERNAL")


def entries(text):
    return [dict(re.findall(r'(\w+)="([^"]*)"', line)) for line in text.splitlines() if line.strip()]


def is_standard(certificate):
    folder, _, name = certificate.rpartition("/")
    return folder == SECURITY and name.removesuffix(".x509.pem") in STANDARD


def arguments(apkcerts, apexkeys, keys):
    release, avb = f"{keys}/releasekey", f"{keys}/avb.pem"
    args = ["-o", "-d", keys]
    for name in AVB_PARTITIONS:
        args += [f"--avb_{name}_key", avb, f"--avb_{name}_algorithm", "SHA256_RSA4096"]
    for item in entries(apkcerts):
        if item["certificate"] not in SPECIAL and not is_standard(item["certificate"]):
            args += ["--extra_apks", f"{item['name']}={release}"]
    for item in entries(apexkeys):
        if item["container_certificate"] not in SPECIAL:
            args += ["--extra_apks", f"{item['name']}={release}", "--extra_apex_payload_key", f"{item['name']}={avb}"]
    return args


if __name__ == "__main__":
    with zipfile.ZipFile(sys.argv[1]) as z:
        print("\n".join(arguments(z.read("META/apkcerts.txt").decode(), z.read("META/apexkeys.txt").decode(), sys.argv[2])))

# Signing keys

The phone only accepts updates signed with our keys. **If you lose the keys or the passphrase, the only way to install another update is to wipe the phone.** Anyone who has both could make an update your phone accepts.

There are nine app and update keys and one key (`avb.pem`) for the system images. All are 4096-bit RSA, encrypted with your passphrase.

## Create them (once, on the PC)

Choose where the keys will live. The guides call this folder `KEYS_DIR`. Give its full path, such as `/var/home/YOUR_NAME/infiniti-keys`. It must be outside `WORK_DIR` and outside this project.

**Do not use `~`.** Inside the build container, `~` means `WORK_DIR/home`, so the keys would end up among the build files. The scripts refuse that, including through links.

Inside the build container, after the `sources` stage:

```
bash scripts/make_keys.sh KEYS_DIR WORK_DIR
```

- Choose a passphrase of at least 16 characters. Five or six random words is good.
- The script never overwrites existing keys. It unlocks them only in memory.
- If any step fails, it says which one and keeps nothing. Run it again. It opens and checks every new key before keeping them.
- It refuses to make keys if the protection described under "How signing works" is missing.

## Back them up straight away

1. Copy the whole folder to two USB sticks and keep them in different places.
2. Write the passphrase on paper, or keep it in a password manager that does not depend on this phone. Do not store it with the sticks.
3. Test **each** stick: `bash scripts/check_keys.sh /path/to/stick/infiniti-keys`. It must say `Keys OK`.

`check_keys.sh` checks that nothing is missing or damaged, that every key is encrypted, that your passphrase opens it, and that it matches its certificate.

## Restore them

1. Copy the folder from a stick to `KEYS_DIR`.
2. Run `chmod 700 KEYS_DIR`, then `check_keys.sh` on it.
3. Sign as usual. Do not run `make_keys.sh`: new keys would mean a wipe.

## How signing works

`build.sh` runs `sign.sh`, which starts a separate container with no network. The keys are unlocked only in that container's memory and disappear when it ends. If the container can see a network, it stops before unlocking anything. Any app or module without a known key also stops signing.

**Keeping unlocked keys off the drive.** An earlier version of these scripts got this wrong. Android's update tool writes the unlocked release key to a temporary file unless it is told how to sign, and that file was on the drive. No real keys had been made. Now:

1. The update tool signs with the key that is already in memory.
2. While the keys are unlocked, a guard refuses any `openssl` command that would write a private key anywhere but memory.
3. At the end, even after a failure, everything the tools left on the drive is searched for our keys. See the table below.
4. The container keeps no log. Making, checking and using keys all turn crash dumps off, and refuse to run while unencrypted swap on the drive is on.

| Signing says | What it means | What to do |
|---|---|---|
| `Do not use these keys again` | A key was found on the drive. Signing keeps refusing these keys, from public fingerprints saved in `WORK_DIR/leaked-keys.txt` | Delete the keys and make new ones. If the phone already uses them, that means a wipe |
| `The search for leaked keys could not finish` | A file could not be read. **The keys may be fine** | **Keep the keys.** Run signing again: it searches what was left behind first. If it says this twice, stop and ask |
| `Signing was interrupted` | It was stopped before the search, for example because memory ran out | The same. Do not delete the `.unfinished` folder it names, because the next run searches it |

The search cannot see a file that a tool wrote and deleted without using `openssl`. We read the signing tools' source at this version and found no other place that writes a private key.

The keys do not make the phone's startup secure. The bootloader stays unlocked, so it does not enforce them.

**Tested, all with throwaway keys:** creating, damaging, copying and checking keys, the no-network container, and deliberate leaks. Android's real update-signing code (`payload_signer.py`) ran too. With the old command, the search found the leaked key. With the new one, it found nothing. **Not tested yet:** the other real signing tools, which need a finished build.

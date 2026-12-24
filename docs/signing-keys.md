# Signing keys

The phone only accepts updates signed with our keys. **If you lose the keys or the passphrase, the only way to install another update is to wipe the phone.** Anyone who has both could make an update your phone accepts.

There are nine app and update keys and one key (`avb.pem`) for the system images. All are 4096-bit RSA, encrypted with your passphrase.

## Create them (once, on the PC)

Inside the build container, after the `sources` stage:

```
bash scripts/make_keys.sh ~/infiniti-keys WORK_DIR/grapheneos/external/avb/avbtool.py
```

- Choose a passphrase of at least 16 characters. Five or six random words is good.
- The script never overwrites existing keys and never writes an unencrypted private key to disk.
- Keep the folder outside this project and outside the build folder. `sign.sh` refuses otherwise.

## Back them up straight away

1. Copy the whole folder to two USB sticks and keep them in different places.
2. Write the passphrase on paper, or keep it in a password manager that does not depend on this phone. Do not store it with the sticks.
3. Test **each** stick: `bash scripts/check_keys.sh /path/to/stick/infiniti-keys`. It must say `Keys OK`.

`check_keys.sh` checks that nothing is missing or damaged, that every key is encrypted, that your passphrase opens it, and that it matches its certificate.

## Restore them

1. Copy the folder from a stick to `~/infiniti-keys`.
2. Run `chmod 700 ~/infiniti-keys`, then `check_keys.sh` on it.
3. Sign as usual. Do not run `make_keys.sh`: new keys would mean a wipe.

## How signing works

`build.sh` runs `sign.sh`, which starts a separate container with no network. The keys are unlocked only in that container's memory and disappear when it ends. If the container can see a network, it stops before unlocking anything. Any app or module without a known key also stops signing.

The keys do not make the phone's startup secure. The bootloader stays unlocked, so it does not enforce them.

**Tested:** creating, damaging, copying and checking keys, and the no-network container, all with throwaway keys. **Not tested yet:** the real Android signing tools, which need a finished build.

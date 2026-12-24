# What our kernel lacks compared with GrapheneOS

Our kernel is Google's `android16-6.12-2026-06` branch (6.12.81) with 17 GrapheneOS patches and one of our own. That is enough for GrapheneOS's app restrictions and larger address space. **It is not GrapheneOS's hardened kernel.** Most of GrapheneOS's kernel protections are missing, and so are months of upstream fixes.

Checked on 24 December 2026 against GrapheneOS `kernel_common-6.12` at `e66723fb2e` (6.12.119) and its 2026121600 release. Nothing here has been tested on a phone.

## What we have

- **Stage B:** per-app controls for native debugging and for running code from memory or storage, and the flag for turning off the hardened memory allocator.
- **Stage C:** 48-bit address space, which makes memory locations harder to guess.
- **From Google's kernel:** new memory is zeroed when handed out, and control-flow checks (CFI), a shadow call stack, hardened copying between apps and kernel, and shuffled free lists are on.

## What is missing

| Missing protection | What it guards against |
|---|---|
| Zeroing memory when it is freed | Old secrets staying in memory, and bugs that use memory after it was freed |
| Checking that zeroed pages are still zero | Something writing to memory after it was freed |
| Slab canaries | Small overflows and double frees in kernel memory |
| Stopping on a wrong-cache free | Carrying on after kernel memory is already corrupt. Ours only warns |
| Random kmalloc caches | An attacker placing chosen data next to a target |
| Random kernel stack offset | Predictable stack positions on each system call |
| Random low bits for program heap and arguments, and a guaranteed heap gap | Guessing where a program's data sits |
| Read-only kernel settings and allocator data | An attacker changing them after start-up |
| Branch target checks in the kernel (BTI) | Jumping into the middle of kernel code |
| BPF compiler hardening | Attacker-chosen constants ending up in generated kernel code |
| Blocking new USB devices and gadget connections | Attacks through a cable on a locked phone |
| Socket check for the network group | A second barrier for apps denied network access |
| Lockdown in confidentiality mode | Root reading or changing the running kernel |
| Forced module signing | Loading a driver the build did not sign. Ours accepts unsigned drivers, with some limits |
| SHA-256 for module signatures | Ours uses SHA-1, which is weak |
| Early memory zeroing and the UEFI reset protection | Data left in memory across a restart |
| Removing unused features: TIPC, hibernation, memory hotplug, `binfmt_misc`, `cachestat`, old terminal input, automatic line disciplines, most SysRq | Bugs in code the phone does not need |
| Fix for a double free in USB networking (`8e2719651b`) | A known bug, not a hardening feature |

GrapheneOS's randomised structure layout is not in this list, because GrapheneOS has turned it off again.

## Settings that do nothing or could mislead

| Setting | On this port |
|---|---|
| **USB-C port** | **Missing.** GrapheneOS hides it unless a device declares support, and ours does not. The phone does not get "Charging-only when locked", GrapheneOS's default. USB data is not blocked on the lock screen |
| Network permission | Android's own check still applies when an app opens a socket. GrapheneOS's extra kernel check is absent |
| Extended address space | Works only with stage C. Stages A and B have a 39-bit kernel |
| Native debugging, dynamic code loading | Should work from stage B. Stage A does not support them |
| Memory tagging | The kernel support is built in. Whether this phone's firmware enables it is unknown, so do not rely on it |
| Auto reboot, Wi-Fi, Bluetooth and NFC timeouts | We found no GrapheneOS kernel patch they need |

**Do not turn on the USB setting just by declaring support** (`config_usbPortSecuritySupported`). The menu would appear, but Android would write to a kernel switch that does not exist and ask a USB driver service that does not listen. The user would see "Charging-only" while data still worked. It needs all of:

1. both kernel patches (`0c461b4d79`, `024d805888`)
2. a USB service for this phone that acts on `sys.port_security_mode`
3. a test with a real cable, locked and unlocked

Kernel patches alone would block new USB devices, but would not cut the data lines or alternate modes such as video output. "Off" would also be untrue without step 2. GrapheneOS's `tcpm` patch for alternate modes would probably not help, because Qualcomm's `ucsi_qti_glink` and `altmode-glink` drivers handle the port here.

## Security fixes

| Version | Date | Upstream changes after 6.12.81 |
|---|---|---|
| 6.12.81, our base | 11 April 2026 | |
| 6.12.92, Google's 2026-09 branch | 1 June 2026 | 1,772 |
| 6.12.97, Google's 2026-12 branch | 24 July 2026 | 4,114 |
| 6.12.119, GrapheneOS | 23 November 2026 | at least 10,000 (GitHub stops counting) |
| 6.12.123, newest | 19 December 2026 | at least 10,000 |

So we are 38 releases behind GrapheneOS and 42 behind upstream. That overstates the gap: Google still adds selected fixes to the 2026-06 branch, and our commit is dated 23 December 2026. We have not checked which fixes it lacks. Many of the changes are for hardware this phone does not have.

### Moving to a newer Google branch

| | 2026-09 | 2026-12 |
|---|---|---|
| Driver interface generation (ours is 6) | 6 | **7** |
| Listed symbols removed | 18 | 16 |
| Listed symbols with a changed checksum | 2 | **6,861** |
| Symbols stock drivers need that are missing | none | none |
| Symbols stock drivers need with a changed checksum | none | **2,257** |
| Has the scheduler hook we lack | yes | yes |
| Our 18 patches | first failure is `481a3f50ab`. 8 of the 12 flag patches fail, some only because an earlier one did. All 6 address space patches apply, 3 with moved lines | 10 of the 12 flag patches and 2 of the 6 address space patches fail |

These figures come from Google's published interface lists (`abi.stg`), not a build.

- **2026-09 is the sensible next base.** LineageOS's `sm8850` and `sm8850-modules` sources do not use any of the 20 removed or changed symbols. The likely work is redoing the SELinux merges and re-reviewing them. It also moves us away from the kernel LineageOS uses with these drivers, so behaviour could still change.
- **2026-12 is not worth trying yet.** It is a different driver interface. LineageOS's drivers would need rebuilding and probably source changes. Wait for LineageOS to move.
- **When:** after stage C starts and works on the phone, as a separate change before any hardening. Until then, a new base would make a failure harder to explain. Do not use this port for anything important before that update.
- **Meanwhile:** keep taking new commits from the 2026-06 branch. That is low risk and should happen before each release.

"Stock interface" matters only for comparison. Stage C already changes 10,158 checksums, so every driver must be rebuilt whatever the base.

## Order for stage D

Nothing below has been added. Each patch was tried in order on top of stage C, leaving out x86, microdroid and symbol list files. "Applies" means it did so without a manual merge, though lines may have moved. None of it has been compiled.

| Rank | Protection | Value | Risk | Applies |
|---|---|---|---|---|
| 1 | USB networking double-free fix | Medium | Low | Yes |
| 2 | Zero memory on free, with page checking | High | Low to medium. Costs speed, and can expose driver bugs as crashes | Yes |
| 3 | Random stack offset, random kmalloc caches, BPF hardening, SYN cookies | Medium | Low. Kmalloc caches need every driver rebuilt | Yes |
| 4 | Heap and argument randomisation, read-only data, stop on wrong-cache free | Medium | Low | Yes |
| 5 | Remove TIPC, `binfmt_misc`, `cachestat`, old terminal input, line discipline loading, SysRq | Medium | Low. Something in the vendor files may use one | Yes |
| 6 | Slab canaries, with their two later fixes | High | Medium. Uses memory, and turns hidden driver bugs into crashes | Yes |
| 7 | Block new USB devices | High on a locked phone | Medium. Useful only with the USB service above | Needs a merge |
| 8 | Socket check | Medium | Medium. Vendor services outside the network group could lose mobile data or calls | Yes |
| 9 | Kernel BTI | Medium | Medium to high. Every driver must be built for it | Yes |
| 10 | SHA-256 and forced module signing | Low while the bootloader is unlocked | High. Every vendor driver must be signed or the phone will not start | Needs a merge |
| 11 | Lockdown | Low while the bootloader is unlocked | High. It also requires signed drivers and blocks debugging we will need | Yes |
| 12 | Remove memory hotplug and hibernation | Low | High. Qualcomm drivers may need them | Hibernation needs a merge |

**Could be prepared and compiled on GitHub now:** ranks 1 to 6 and 8, plus the kernel half of rank 7. A pass there would show only that the core kernel compiles. Ranks 9 to 12 depend on the vendor drivers, so they need the full build first.

On the phone, add one rank at a time after stage C is stable. Ranks 2 and 6 matter most, and are the likeliest to show up faults in vendor drivers.

# Ad and tracker blocklist

`generate.py` adds about 10,300 domains to GrapheneOS's hosts file and keeps its two localhost lines. `device/apply.py` runs it. The list itself is not stored here.

- **Source:** two lists from [StevenBlack/hosts](https://github.com/StevenBlack/hosts), pinned by commit and SHA-256 in `sources.json`: Steven Black's own (MIT, see `LICENSE.StevenBlack`) and AdAway's (CC BY 3.0), which targets Android apps.
- **Size:** Android reads the whole hosts file for each lookup it makes. The full merged list has about 92,000 domains, or 5 MB with IPv6 entries. Ours is 0.6 MB. The full list also includes sources that do not allow commercial use. The generator refuses fewer than 5,000 or more than 15,000 domains.
- **IPv6:** every domain has a `0.0.0.0` and a `::` entry. With only the first, an IPv6 lookup would still reach the server.
- **Never blocked:** everything in `allow.txt`, including names below each entry. It covers Starling, Virgin Money, card and fraud checks, UK networks, GrapheneOS, connectivity checks, push and app stores. The filter removes 30 names, among them ThreatMetrix, BioCatch, Sift, Forter, Jumio and Vodafone calling servers. Each fraud check in `allow.txt` has its reason beside it.
- **Still blocked:** Braze, AppsFlyer and similar marketing services. See "Blocklist and bank apps" in `device/NOTES.md`.

A hosts file blocks exact names only. Apps with their own encrypted DNS, and some VPNs, bypass it.

To update, change the commit and hashes in `sources.json`, then run the tests with `PORT_NETWORK=1`.

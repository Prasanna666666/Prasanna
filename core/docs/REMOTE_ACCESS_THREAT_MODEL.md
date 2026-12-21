# Atlas remote access: trust boundaries and release evidence

> **Status (20 Dec 2026, owner direction):** the Mac app is dropped. The product is the finalized feature set in `docs/REQUIREMENTS.md`, not the Mac app; `core/tools/atlas_web.py` is one local surface (127.0.0.1 only). Mac app, Mac build, signing, notarisation and Mac UI items in this document are superseded and no longer gate the product. They remain here as a record.

## Scope and deployment choice

Atlas Core continues to listen only on its owner-only Unix socket. Remote access
is optional. The relay starts only on an explicitly configured numeric private
address. For access outside this device, use a private protected network under the
owner's control. Choose either an independently encrypted overlay or the relay's
optional HTTPS mode on a private routed network. HTTP on an ordinary private
LAN is not encryption. The Core cannot attest a VPN or a router's firewall and must not
advertise a local bind as proof of end-to-end confidentiality.

The iPhone keeps the exact pairing origin. HTTPS uses system server-trust
validation in addition to Atlas's pairing identity checks. The initial
pairing code and fingerprint must come from the owner's own Mac screen. No
public database or model port, cloud inference, or third-party plaintext storage
is introduced. Off is the default; choosing a protected topology is an explicit
owner decision and does not block local Mac use.

## Optional HTTPS for the private relay

In Mac Settings → Pair a phone, choose a literal private or overlay IPv4 bind
and port, enable **Require HTTPS**, and show the HTTPS setup folder. Supply
`certificate.pem` (certificate with its chain) and `key.pem` (unencrypted PEM,
owner-only permissions). The certificate must already be trusted by the phone
and match the exact HTTPS address used in the pairing invite. Atlas does not
create a certificate, enroll a certificate authority, or open a public port.
Save and restart Atlas before requesting a fresh pairing code.

The relay requires TLS 1.2 or newer in this mode. If the certificate or key is
missing, misconfigured, linked, or not protected, the relay stays off while the
Mac app remains usable. A saved HTTPS setting is not a reachability check. For
managed CLI deployments the equivalent options are `--relay-tls-certificate`
and `--relay-tls-key` in addition to the existing private bind argument;
provide both or neither. Paths are not sent to the phone.

## Threats and required controls

| Area | Control | Remaining evidence |
|---|---|---|
| Impostor pairing or lost invite | Owner-only single-use short-lived invite, guess limit, signed Core identity and device key binding, display only on the owner's Mac | Native scan/invalid invite and real out-of-home onboarding |
| Unintended destination or third-party proxy | Exact remote scheme/host/port for every signed route, no redirects, no ambient proxy, cookies or credential storage. Plain HTTP needs a numeric private IPv4 target and an independently protected channel. | Endpoint identity and iPhone privacy permission behavior on target network |
| Excess or malformed input | Local-only enrolment never traverses relay; unique bounded headers, one declared-size request, capped responses and connection budget | Hosted relay load and native network failures |
| Stolen or revoked device | Device signatures, durable revocation, scoped grants and a time-limited local cache that excludes Finance and Health. No approval-gated work is queued on a paired phone. | Real device revocation, cache expiry, stale response and Keychain clean-up |
| Availability after restart | No headless recovery keys, auto-login or FileVault changes; owner login is required when FileVault or the login Keychain blocks access | Owner Mac reboot, FileVault, sleep and update recovery |
| NAT, region and reachability | Private overlay or owner-run private entrance; no automatic port forwarding or public listener; provider metadata may include endpoint, size and timing | Regional/network availability, captive portals, roaming and traffic isolation |

Portable tests exercise the protocol, a real encrypted handshake in memory, no plaintext fallback after invalid credentials, and worker capacity before dispatch. The handshake uses a synthetic certificate; it is not evidence that the actual Mac or phone was reachable. A real phone, a
protected link, and an owner Mac still need independent acceptance before
production remote access can be claimed. Do not publish a regional availability
or uptime guarantee based on the synthetic tests.

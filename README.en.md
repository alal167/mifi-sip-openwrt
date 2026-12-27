# OpenWrt Cellular SIP Gateway

[简体中文](README.md) · **English**

Bridge cellular voice and SMS to SIP clients on OpenWrt and manage the gateway in LuCI. The plugin is under development and is intended for a trusted IPv4 LAN. Call support depends on the target firmware and a validated media configuration.

> [!WARNING]
> **Responsible use and disclaimer**
>
> Do not use this project for unlawful purposes, including fraud, harassment, spam SMS, unlawful outbound calling, identity or phone-number impersonation, unauthorized access to communications systems, or unlawful interception, monitoring, recording, or disclosure of communications.
>
> Before deployment, make sure you are authorized to operate the relevant devices, accounts, and phone lines. Obtain any authorization or consent required by applicable law before enabling call recording or voicemail, or processing SMS. Protect communications and personal information. You are responsible for your deployment and use of this project and for complying with applicable laws and regulations.

**Firmware requirements.** The plugin supports OpenWrt firmware built from the following three repositories. Use the package that matches your firmware and kernel build.

- [E5 · sprd-linux-devs/e5-linux](https://github.com/sprd-linux-devs/e5-linux)
- [MU300 · kanoqwq/mu300-linux](https://github.com/kanoqwq/mu300-linux)
- [Pro · kanoqwq/u30pro_openwrt](https://github.com/kanoqwq/u30pro_openwrt)

## Features

| Feature | Usage |
| --- | --- |
| SIP clients | Register Linphone or another compatible client over UDP or TCP. The gateway supports inbound and outbound cellular calls, PCMU audio, DTMF, and internal calls between registered SIP accounts. |
| SMS | Send and receive SMS through SIP MESSAGE. The gateway queues messages for offline clients for up to 72 hours. Successful submission confirms acceptance by the gateway. Carrier delivery status must be checked separately. |
| Web phone | Make, answer, and end calls in LuCI over HTTPS and WebRTC. The web phone includes contacts, call history, and redial. |
| Voicemail and recordings | Configure auto-answer conditions and greetings by slot. Play or download messages and recordings in LuCI. Voicemail and automatic recording are disabled by default. |
| Open API | Optionally enable the HTTPS API and resumable SSE events. Set permissions, slots, and expiry for application keys. |

The LuCI interface is available in Simplified Chinese, English, and Turkish.

## Quick start

1. Download the APK that matches your target firmware from the [OpenWrt ARM64 Release](https://github.com/kanoqwq/mifi-sip-openwrt/releases/tag/continuous). On MU300, run `uname -r` and use the [kernel table below](#build-and-offline-verification). On OpenWrt 25.12, run `apk add --allow-untrusted ./<package>.apk`. In LuCI, open **Services → SIP gateway**, configure the LAN listening address, and enable the gateway. The service is disabled after a fresh installation.
2. Create an account and select **Slot 0 (IMEI1)** or **Slot 1 (IMEI2)**. The configuration values `sim: 0/1` map to these slots. The selected slot stays fixed throughout the call.
3. Add a third-party SIP account in Linphone. Enter the username, password, listening IP address, and port. Select UDP or TCP and enable PCMU. You can also generate a five-minute pairing QR code in LuCI and scan it with the intended client. [Linphone setup guide (Chinese)](docs/LINPHONE-BINDING.zh-CN.md)
4. For the web phone, open LuCI over HTTPS, grant microphone access, and wait for the audio connection. [Web phone and voicemail (Chinese)](docs/WEB-PHONE-VOICEMAIL.zh-CN.md)

## Calls and compatibility

The gateway uses the firmware's existing call and SMS services and reads voice state from published snapshots or events. It bridges up to one cellular call at a time. Dialing, answering, and voicemail require a ready media backend. Verify two-way audio for your target firmware and test the web phone, recording, and incoming calls as needed. [Media verification guide (Chinese)](docs/HARDWARE-VALIDATION.zh-CN.md)

SIP clients use UDP or TCP and RTP. Limit the listening address to a trusted LAN. The web phone uses HTTPS and WebRTC. The management HTTP endpoint binds to loopback, and LuCI/rpcd authenticate access to the installed control panel.

## Build and offline verification

On Linux or WSL, install Python 3, Node.js, Docker, and the Go toolchain specified in `go.mod`. Go dependencies are vendored. The build reuses `/home/kano/openwrt-build` when present and otherwise uses `out/build-workspace/`. Set `OPENWRT_BUILD_WORKSPACE` to override the workspace path.

| MU300 kernel | Release filename marker | Build command |
| --- | --- | --- |
| 6.18.54 | `mu300-6.18.54` | `python3 tools/build.py --apk --mu300-module-profile 6.18` |
| 7.2.8 | `mu300-7.2.8` | `python3 tools/build.py --apk --mu300-module-profile 7.2` |

**Choose the APK for your firmware's exact kernel ABI.** Other patch versions and custom kernels require modules built for that kernel. E5 and Pro content is identical in both variants. The Pro audio modules match the supported Pro 6.12.94 firmware build. Running `python3 tools/build.py --apk` defaults to the MU300 7.2 profile.

The public build downloads and verifies pinned Pro modules, MU300 modules, and `agdsp.bin`, then uses a pinned public apk-tools container to package them. The build requires no manually supplied kernel, SDK, DSP image, or private repository credentials. Packages are written to `out/releases/` and logs to `out/build-logs/` in the checkout. Upgrades preserve device accounts, settings, and recordings.

Run `python3 tools/build.py --test-only` for offline checks. Use `--arm-smoke <archive>` or `--apk-smoke <package>` to test a build in an existing network-disabled ARM64 container. Offline tests use fixtures. Validate audio and live calls separately for the target firmware.

When `main` changes, GitHub Actions builds and verifies both APKs, then publishes the packages, archives, and SHA-256 checksums to the [OpenWrt ARM64 Release](https://github.com/kanoqwq/mifi-sip-openwrt/releases/tag/continuous).

The Pro 6.12.94, MU300 6.18.54, and MU300 7.2.8 modules and the MU300 DSP image are available from the [audio assets release](https://github.com/kanoqwq/mifi-sip-audio-assets/releases/tag/audio-r26). On MU300 devices without an existing audio stack, the target firmware must reserve audio memory at boot before the DSP can be loaded.

To maintain modules for another kernel, run `--apk-local` in a registered workspace and specify `--mu300-module-profile` or `--mu300-dsp` as needed.

## Documentation and license

- [Architecture and test scope (Chinese)](docs/ARCHITECTURE.zh-CN.md)
- [Call recording, voicemail, and internal calls (Chinese)](docs/RECORDING-AND-INTERNAL-CALLS.zh-CN.md)
- Open API documentation · [简体中文](docs/OPEN-API.zh-CN.md) · [English](docs/OPEN-API.en.md) · [Türkçe](docs/OPEN-API.tr.md)

This project is licensed under the [GNU GPLv3](LICENSE). See `ORIGIN.json` for source and porting records. Bundled dependencies retain their own licenses.

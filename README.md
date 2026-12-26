# ASUS AiO A3402WVA silent speakers on Linux — fix

Internal speakers completely silent on Linux, even though the codec is
detected, PipeWire/ALSA route audio to the speaker pin, and nothing is
muted. Microphone works. Headphones work.

**Machine:** ASUS AiO A3 A3402WVA · Realtek ALC256 (`10ec:0256`) ·
subsystem `1043:21a4` · Intel Raptor Lake cAVS (`8086:51ca`) ·
Omarchy (Arch), kernel 7.3.6-17-omarchy, PipeWire 1.6.12.

## Root cause

The external speaker amplifier is enabled by codec **GPIO2, active-low**,
and nothing drives it. The kernel model `alc256-asus-aio` drives GPIO2
*high* — correct for the ASUS ZN270IE it was written for, wrong for this
machine — so the usual advice keeps the amp muted. No quirk in the
kernel table matches SSID `1043:21a4`, so the generic pin fixup is used
and GPIO stays `enable=0, dir=0, data=0`.

This is the same pattern as the ASUS ExpertCenter AIO E5402WHA
(SSID `1043:3500`), for which a GPIO2-low kernel quirk was proposed in
October 2026 (links below). This machine needs the same treatment.

## Proof (measured, not guessed)

880 Hz tone played to the speaker, recorded with the internal
microphone, magnitude at 880 Hz:

| Setting | Magnitude | Result |
| --- | ---: | --- |
| baseline | 13.5 | silent |
| GPIO2 high (`alc256-asus-aio`) | 10.2 | silent |
| **GPIO2 low** | **27126** | **loud** |
| GPIO1 high | 58.1 | silent |
| GPIO0 high | 30.8 | silent |

After the fix, YouTube/Discord audio plays through the internal
speakers and the internal microphone works in Discord. A PipeWire
filter-chain EQ was also added locally because the stock tuning sounds
muffled; that part is taste, not part of this fix.

## Usage

```bash
./fix-asus-aio-alc256.py check          # is your codec the target?
sudo ./fix-asus-aio-alc256.py apply     # fix now (lost on reboot)
sudo ./fix-asus-aio-alc256.py install   # systemd service + resume hook
sudo ./fix-asus-aio-alc256.py uninstall
```

The script refuses to run on anything that is not ALC256 SSID
`1043:21a4` unless you pass `--force`. Only use `--force` if you have
verified your amp is GPIO2 active-low (measure it like the table above:
play a tone, record with the internal mic, compare).

Boot race (found on the first real reboot test, 2026-12-26): a service
with only `After=sound.target` can run before `snd_hda_intel` probes the
codec, fail with `/dev/snd/hwC0D0: No such file or directory`, and the
speaker stays silent, so `apply` waits up to 60 s for the codec to
appear. Do *not* add `Wants=dev-snd-hwC0D0.device` to the service
(second reboot test, 2026-12-26): that device unit is never tagged by
udev, so systemd waits the full 90 s device timeout before starting
the service and the speaker stays silent for the first ~90 s after
boot even though `/dev/snd/hwC0D0` exists. The wait loop in `apply`
is the only synchronization needed. If your speaker is silent after
reboot but the fix works when run by hand, check `systemctl status`
on the service first.

Also check the boring stuff first: on this machine Master/Speaker/
Capture and the PipeWire sink/source were *all muted* on top of the
GPIO problem, and mic gain was 60 dB (Mic Boost 30 + Capture 30),
which clips into garbage. Unmute everything; keep mic boost at 0.

## Proper fix

The real fix is a kernel quirk mapping SSID `1043:21a4` to a GPIO2-low
fixup, like the E5402WHA patch. Until that lands in your kernel, this
userspace service is the workaround. If your kernel already has a
GPIO2-low model, prefer `options snd_hda_intel model=<that>` and skip
this script.

## Similar issues

- Kernel patch, GPIO2-low quirk for ASUS ExpertCenter AIO E5402WHA
  (ALC256, `1043:3500`): https://lore.kernel.org/lkml/87cxteozf5.wl-tiwai@suse.de/T/
  (closes https://bugzilla.kernel.org/show_bug.cgi?id=221938)
- ASUS ExpertBook BM3606CHA (ALC256, `1043:3551`) no speaker output,
  no quirk matches: https://lore.kernel.org/alsa-devel/-RsCOhCGVU0hO-gh4NKTCRnqzDhSOdp7_bai6idR4C1ss_r650q72wl_jGIpEuMI-v4KS7J8DhXE6KIl3NQIpYAsWSToYy38UOLaJm6ZtNY=@proton.me/T/
- ASUS ExpertBook PM3406CHA (ALC256, `1043:1664`) silent speakers,
  coefficient fix: https://bugs.launchpad.net/ubuntu/+source/alsa-driver/+bug/2162718
- ASUS ExpertBook PX4466CHA (ALC256, `1043:3541`) silent speakers on
  Omarchy: https://github.com/omacom/omarchy/issues/11660
- ASUS TUF A15 FA507NU (ALC256, `1043:14b3`) silent speakers:
  https://github.com/nullmoth/1401/issues/234
- Zen AIO 27 Z272SD: `alc256-asus-aio` does not work:
  https://lore.kernel.org/alsa-devel/6FAB7C47BCF00940BB0999A99BE3547A18DBB13A@RTITMBSVM07.realtek.com.tw/T/

Note the family resemblance: same codec, different SSID, different
missing quirk — sometimes GPIO, sometimes coefficients. Do not copy a
fix from another SSID blindly; measure first.

## License

MIT

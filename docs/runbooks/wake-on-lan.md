# Wake-on-LAN (hosts back after a power cut)

After a power cut, the control node (the Pi) boots when the power returns. Its boot sends a Wake-on-LAN magic packet to each host that does not answer a ping, every minute, for 15 minutes. Why and the risks: [ADR 018](../adr/018-wake-on-lan-from-control-node.md).

**Hardware (once, with someone at home):**

1. **Addresses:** the control node pings each host's LAN address, so it must not change. Open the router's DHCP server page, note its range, and pick two free addresses **outside** it.
   - **Laptop:** in `local.yaml`, under `notebook`, set `host_network_static_address: "<ip>/24"` and `host_network_static_gateway: <router-ip>`, with the same `<ip>` in `wol_sender_address`. The `host_network` role applies it, with the rollback.
   - **NAS:** in the OMV UI, *Network* → *Interfaces* → edit the wired interface → IPv4 method **Static IP**, with the address, the netmask and the router as gateway. Ansible does not touch the NAS network. Do it with someone at home: a typo costs the NAS its LAN.
2. **NAS (ThinkPad T400):** BIOS (F1 at boot) → *Config* → *Network* → **Wake On LAN** (`AC Only` is enough). Then in the OMV UI: *Network* → *Interfaces* → edit the wired interface → tick **Wake on LAN**. Check on the NAS: `ethtool <interface> | grep Wake-on` shows `g`.
3. **Laptop (Acer A515-51G):** BIOS (F2) → *Main* → **Wake on LAN** = *Enabled* (keep *Lid Open Resume*). The Linux side is set by Ansible (`host_network`, `wakeonlan: true`); check it with `sudo ethtool enp2s0f1 | grep Wake-on` (it shows `g`). The cable must be connected: Wi-Fi does not wake from power off.
4. Note each wired MAC (`ip -br link`) and LAN address (`ip -br addr`).
5. **Control node power:** the Pi's boot is the signal that the power is back, so it must lose power with the house. Plug it into its own wall adapter (5 V, 2.5 A), **not** into a UPS and not into the USB port of a modem that has one. The modem's USB port also leaves it undervoltage (`vcgencmd get_throttled` should show `0x0`).

**Inventory** (`ansible/inventory/local.yaml`, not versioned):

- under the `notebook` and `nas` hosts: `wol_sender_mac: <mac>` and `wol_sender_address: <lan-ip>`;
- under the `control` host: `wol_sender_enabled: true`.

Then run `make control-node` on the Pi from `main` (`make` applies the checked-out branch). It enables the boot unit `homelab-wol.service`; it never starts it, so a playbook run sends nothing. Check with `journalctl -t homelab-wol` on the Pi.

**Tests** (all passed on 2026-11-23, see [ADR 018](../adr/018-wake-on-lan-from-control-node.md); repeat them after changing a host, its BIOS or the network):

1. Cold start, one host at a time: switch it off **through the operating system** (`sudo systemctl poweroff`; never from the BIOS setup or by holding the power button, which leaves the network card unarmed), then on the Pi run `/usr/local/sbin/homelab-wol` (the same script as at boot). The NAS came back within 2 to 6 minutes, and the laptop's node was `Ready` in about 3, with all pods ready about 9 minutes after its boot.
2. Full power cut: switch both hosts off through the operating system (the laptop first, because it mounts the NAS over NFS), remove the NAS battery so it is a real no-power case, shut the Pi down cleanly, cut the mains for about 3 minutes and bring it back. The Pi boots, `homelab-wol` starts, and both hosts return with nobody touching them (`journalctl -t homelab-wol` on the Pi shows the packets). Put the NAS battery back afterwards. This does not cover an abrupt power loss: a NAS that loses power while running does not wake, so keep its battery connected.

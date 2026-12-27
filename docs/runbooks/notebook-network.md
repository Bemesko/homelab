# Notebook network (wired first)

The cluster laptop uses its Ethernet port when the cable is connected, and Wi-Fi stays as the standby. The `host_network` role does this on the Ansible side ([ADR 017](../adr/017-notebook-wired-network.md)):

- **DHCP on the wired port,** through `/etc/netplan/60-homelab-ethernet.yaml`. The change is validated, applied and then checked: the default route, a ping to the router through the cable, and Tailscale. A failed check restores the previous profile at once. A transient timer does the same if Ansible loses its connection.
- **Wi-Fi power saving off,** in `/etc/NetworkManager/conf.d/homelab-wifi-powersave.conf`.
- **k3s node IP is the laptop's tailnet address,** so it does not change when the default route moves. The k3s unit starts after the Tailscale daemon.

Enable it in `ansible/inventory/local.yaml`, under the `notebook` host, with `host_network_enabled: true`. Then, with someone at home, run it from `main` (`make` applies the checked-out branch to the real hosts):

```bash
make plan    # review: netplan, NetworkManager, k3s config and the k3s unit drop-in
make apply   # k3s restarts once
```

**Failover test** (repeat it after changing the cable, the router or the role):

1. The default route goes through the cable: `ip -4 route show default` lists `dev enp2s0f1` first. `NetworkManager --print-config | grep -i powersave` shows `2`. `kubectl get node -o wide` shows the tailnet address as INTERNAL-IP.
2. With the cable connected, turn the Wi-Fi radio off: `sudo nmcli radio wifi off` (without `sudo` it answers "Not authorized"). From another device on the tailnet, check `ssh` to the laptop and `kubectl get nodes`. If the SSH session drops, the tailnet should still work through the cable; reconnect and check.
3. Turn the radio back on: `sudo nmcli radio wifi on`.

**To undo by hand** (disabling the role does not remove these files):

```bash
sudo rm /etc/netplan/60-homelab-ethernet.yaml /etc/NetworkManager/conf.d/homelab-wifi-powersave.conf
sudo netplan apply
sudo nmcli general reload conf
```

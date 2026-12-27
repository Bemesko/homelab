# Syncthing on the NAS

The vault reaches the phone through the NAS's Syncthing. OMV does not manage it through its UI, so Ansible does ([ADR 011](../adr/011-syncthing-nas-ansible.md)). Ansible also sets the power management of the NAS (`nas_power_enabled`, [ADR 012](../adr/012-power-management.md)), the size limit of its logs ([ADR 039](../adr/039-size-limits-on-disk.md)) and `homelab-ops` ([ADR 040](../adr/040-claude-operates-the-homelab.md)). It never writes what OMV owns ([ADR 038](../adr/038-second-way-in-and-nas.md)).

- **Inventory:** fill in the `nas` group from `inventory.example.yaml`. It takes `ansible_user: root`, `nas_syncthing_home` (a directory on the data disk, off the system USB stick), `nas_syncthing_devices` and `nas_syncthing_folders`.
  - `nas_syncthing_devices` is the **complete** list: a device that is not in it is removed.
  - A folder outside `nas_syncthing_folders` is not deleted; it only produces a warning.
- **SSH:** the control node's key must be in the NAS's `/root/.ssh/authorized_keys` (`make control-access` adds it), and the NAS host key in the control node's `known_hosts` (the `control_node_keys` role scans it). `host_key_checking` stays on.
- **Apply:** `make plan` and `make apply`. The second play (`hosts: nas`) installs the `.deb` pinned in `group_vars/all` and enables `syncthing@<user>` at boot. Then it applies options, devices and folders through the REST API. Any change made through the GUI to those items reverts to the inventory on the next apply.
- **Pair a new device:** add its ID to `nas_syncthing_devices` (and to the folder's `devices`), run `make apply` and accept on the other side.
- **GUI:** listens only on `127.0.0.1:8384`. To open it in the browser:
  ```bash
  ssh -L 8384:127.0.0.1:8384 root@<nas>
  ```
  Then open `http://localhost:8384`.

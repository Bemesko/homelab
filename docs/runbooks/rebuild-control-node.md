# Rebuild the control node

It needs this repository and the password manager (`local.yaml`, the recovery key, 2FA codes).

> **Not executed end to end yet** ([ADR 016](../adr/016-control-node-raspberry-pi.md)). Fix it where reality differs.

1. Flash Raspberry Pi OS Lite 64-bit (Debian 13) with Raspberry Pi Imager: hostname, user, and SSH with the public key of
   the machine that runs step 3. Connect the cable.
2. In the Tailscale console, delete the old machine and create a pre-authorized key with the tag `tag:control-node`.
3. On another machine, with this repository, `ansible/inventory/local.yaml` and the recovery key in a file:
   ```bash
   make deps
   export SOPS_AGE_KEY_FILE=<file with the recovery key>
   sops ansible/secrets/secrets.sops.yaml   # tailscale_auth_key: the key of step 2
   make control-node                        # prints the age public key of the new Pi
   ```
4. The new Pi has a new age key. Put it in `.sops.yaml` in place of the old one, and encrypt again, still with the
   recovery key. Commit the result through a pull request.
   ```bash
   git ls-files '*.sops.yaml' | xargs -n1 sops updatekeys --yes
   ```
5. `make control-access` lets the SSH key of the new Pi into the hosts. Ansible never removes a key: take the old one out of
   `authorized_keys` on each host by hand.
6. On the new Pi, after the merge: `make kubeconfig`, then `make plan`.
7. Delete the file with the recovery key.

"""Filter of the claude_code role: the IPAddressAllow list of the user slice (docs/adr/026)."""

import ipaddress

# Not the public internet: everything the user slice must reach only when it is listed on purpose.
NOT_PUBLIC_V4 = [
    "0.0.0.0/8",  # "this" network
    "10.0.0.0/8",  # private (includes the k3s pod and service networks)
    "100.64.0.0/10",  # CGNAT (the tailnet)
    "127.0.0.0/8",  # loopback (allowed separately)
    "169.254.0.0/16",  # link-local
    "172.16.0.0/12",  # private
    "192.0.0.0/24",  # IETF protocol assignments
    "192.168.0.0/16",  # private (the home network)
    "198.18.0.0/15",  # benchmarking
    "224.0.0.0/3",  # multicast, reserved and broadcast
]
LOOPBACK = ["127.0.0.0/8", "::1/128"]
# Global unicast IPv6: unique-local (the tailnet's fd7a:...) and link-local are outside it.
PUBLIC_V6 = ["2000::/3"]


def _subtract(networks, excluded):
    """Every network of `networks` minus the excluded ones, collapsed."""
    result = list(networks)
    for ex in excluded:
        remaining = []
        for net in result:
            if net.version != ex.version or not net.overlaps(ex):
                remaining.append(net)
            elif ex.supernet_of(net):
                continue  # the whole network is carved out
            else:
                remaining.extend(net.address_exclude(ex))
        result = remaining
    return list(ipaddress.collapse_addresses([n for n in result if n.version == 4])) + list(
        ipaddress.collapse_addresses([n for n in result if n.version == 6])
    )


def claude_code_ip_allow(allowed, carve_outs):
    """Loopback + the public internet + `allowed`, minus `carve_outs` (which always win).

    Everything else is denied by IPAddressDeny=any: a network nobody listed fails closed.
    """
    public_v4 = _subtract([ipaddress.ip_network("0.0.0.0/0")], [ipaddress.ip_network(n) for n in NOT_PUBLIC_V4])
    base = public_v4 + [ipaddress.ip_network(n) for n in PUBLIC_V6]
    base += [ipaddress.ip_network(n, strict=False) for n in allowed]
    carved = [ipaddress.ip_network(n, strict=False) for n in carve_outs]
    kept = _subtract(base, carved)
    loopback = [ipaddress.ip_network(n) for n in LOOPBACK]
    return [str(n) for n in ipaddress.collapse_addresses([n for n in kept + loopback if n.version == 4])] + [
        str(n) for n in ipaddress.collapse_addresses([n for n in kept + loopback if n.version == 6])
    ]


def claude_code_unreachable(addresses, allowed):
    """The `addresses` that no network of the `allowed` list (the result of claude_code_ip_allow) covers."""
    nets = [ipaddress.ip_network(n, strict=False) for n in allowed]

    def covered(address):
        ip = ipaddress.ip_address(address)
        return any(ip in net for net in nets if net.version == ip.version)

    return [a for a in addresses if not covered(a)]


class FilterModule:
    def filters(self):
        return {"claude_code_ip_allow": claude_code_ip_allow, "claude_code_unreachable": claude_code_unreachable}

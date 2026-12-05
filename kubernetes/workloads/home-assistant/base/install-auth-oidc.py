"""Installs the hass-oidc-auth custom component into /config/custom_components/auth_oidc (docs/adr/031).

The version and the sha256 of the release zip come from the environment (base/auth-oidc.env). Home Assistant must
start even when GitHub is unreachable, so a failed download only warns and keeps what is installed. A zip whose
sha256 differs from the pin is never installed, and stops the start.
"""

import hashlib
import io
import os
import shutil
import sys
import urllib.request
import zipfile

VERSION = os.environ["HASS_OIDC_VERSION"]
SHA256 = os.environ["HASS_OIDC_SHA256"]
TARGET = "/config/custom_components/auth_oidc"
MARKER = os.path.join(TARGET, ".pinned")
URL = f"https://github.com/christiaangoossens/hass-oidc-auth/releases/download/{VERSION}/hass-oidc-auth.zip"
PIN = f"{VERSION} {SHA256}"


def installed() -> bool:
    try:
        with open(MARKER, encoding="utf-8") as marker:
            return marker.read().strip() == PIN
    except OSError:
        return False


def main() -> int:
    if installed():
        print(f"auth_oidc {VERSION} is already installed")
        return 0
    try:
        with urllib.request.urlopen(URL, timeout=60) as response:  # noqa: S310 (fixed https URL)
            data = response.read()
    except OSError as error:
        print(f"WARNING: could not download {URL}: {error}; keeping what is installed", file=sys.stderr)
        return 0
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        print(f"ERROR: {URL} has sha256 {digest}, the pin is {SHA256}", file=sys.stderr)
        return 1
    shutil.rmtree(TARGET, ignore_errors=True)
    os.makedirs(TARGET)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            # The zip is checked by its hash, but never let an entry leave the target directory.
            destination = os.path.realpath(os.path.join(TARGET, name))
            if not destination.startswith(TARGET + os.sep):
                print(f"ERROR: unexpected path in the zip: {name}", file=sys.stderr)
                return 1
        archive.extractall(TARGET)
    with open(MARKER, "w", encoding="utf-8") as marker:
        marker.write(PIN + "\n")
    print(f"auth_oidc {VERSION} installed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

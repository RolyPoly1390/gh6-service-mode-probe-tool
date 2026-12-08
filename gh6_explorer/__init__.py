"""gh6-explorer: read-only-first service-mode USB toolkit for the Panasonic Lumix DC-GH6.

This package does NOT contain any verified feature-unlock patches (unlike
gh7-unlocker, which targets a specific, previously-analyzed GH7 firmware
build). It is a research toolkit for exploring the GH6's own firmware over
its service-mode USB interface, built from scratch by reimplementing the
same low-level wire protocol gh7-unlocker uses.

Everything defaults to read-only (OP 0x75). Writing (OP 0x76) touches only
volatile DRAM -- a power cycle reloads firmware fresh from flash -- but is
still gated behind an explicit --expect safety check in the CLI.
"""

__version__ = "0.1.0"

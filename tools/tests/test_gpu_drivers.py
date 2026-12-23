"""Tests for gpu_driver_packages in payload/common/lib/common.sh, which picks graphics drivers
for the GPUs it finds, and for the editions no longer listing their own.

    python3 -I tools/tests/test_gpu_drivers.py -v
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMMON = REPO / "payload/common/lib/common.sh"
EDITIONS = ["desktop", "server", "node", "ulw"]
DRIVERS = {"vulkan-radeon", "lib32-vulkan-radeon", "xf86-video-amdgpu", "vulkan-intel",
           "lib32-vulkan-intel", "intel-media-driver", "vulkan-nouveau", "lib32-vulkan-nouveau"}

DISPLAY, VGA_3D, HOST_BRIDGE, AUDIO = "0x030000", "0x030200", "0x060000", "0x040300"
AMD, INTEL, NVIDIA, QEMU = "0x1002", "0x8086", "0x10de", "0x1234"


def bash(script, env=None):
    result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True,
                            env={"PATH": "/usr/bin:/bin", **(env or {})})
    if result.returncode:
        raise AssertionError(result.stderr)
    return result


class GpuDriverPackages(unittest.TestCase):
    def packages(self, devices, with_32bit="false"):
        """devices: (class, vendor) pairs, laid out like /sys/bus/pci/devices."""
        with tempfile.TemporaryDirectory() as pci:
            for i, (pci_class, vendor) in enumerate(devices):
                dev = Path(pci) / f"0000:00:{i:02x}.0"
                dev.mkdir()
                (dev / "class").write_text(pci_class + "\n")
                (dev / "vendor").write_text(vendor + "\n")
            result = bash(f'set -euo pipefail; source "{COMMON}"; gpu_driver_packages {with_32bit}',
                          {"KHIONE_PCI_DIR": pci})
        self.stderr = result.stderr
        return result.stdout.split()

    def test_amd(self):
        self.assertEqual(self.packages([(DISPLAY, AMD)]), ["vulkan-radeon", "xf86-video-amdgpu"])

    def test_intel(self):
        self.assertEqual(self.packages([(DISPLAY, INTEL)]), ["vulkan-intel", "intel-media-driver"])

    def test_32bit_adds_the_32bit_vulkan_driver(self):
        self.assertEqual(self.packages([(DISPLAY, AMD)], "true"),
                         ["vulkan-radeon", "xf86-video-amdgpu", "lib32-vulkan-radeon"])
        self.assertEqual(self.packages([(DISPLAY, INTEL)], "true"),
                         ["vulkan-intel", "intel-media-driver", "lib32-vulkan-intel"])

    def test_nvidia_gets_the_open_driver_and_a_note(self):
        self.assertEqual(self.packages([(VGA_3D, NVIDIA)], "true"), ["vulkan-nouveau", "lib32-vulkan-nouveau"])
        self.assertIn("NVIDIA", self.stderr)

    def test_laptop_with_two_gpus_gets_both(self):
        self.assertEqual(self.packages([(DISPLAY, INTEL), (VGA_3D, NVIDIA)]),
                         ["vulkan-intel", "intel-media-driver", "vulkan-nouveau"])

    def test_only_display_devices_count(self):
        self.assertEqual(self.packages([(HOST_BRIDGE, INTEL), (AUDIO, AMD), (DISPLAY, AMD)]),
                         ["vulkan-radeon", "xf86-video-amdgpu"])

    def test_virtual_machine_gets_nothing(self):
        self.assertEqual(self.packages([(DISPLAY, QEMU), (HOST_BRIDGE, INTEL)]), [])
        self.assertIn("Mesa", self.stderr)

    def test_says_what_it_found(self):
        self.packages([(DISPLAY, INTEL)])
        self.assertIn("Intel", self.stderr)


class Editions(unittest.TestCase):
    def test_no_edition_lists_drivers_itself(self):
        for edition in EDITIONS:
            mode = REPO / "payload/editions" / edition / "mode.sh"
            out = bash(f'source "{mode}"; printf "%s\\n" "${{OFFICIAL_PACKAGES[@]}}" "${{AUR_PACKAGES[@]}}"').stdout
            with self.subTest(edition=edition):
                self.assertEqual(DRIVERS & set(out.split()), set())

    def test_only_desktop_wants_32bit_drivers(self):
        for edition in EDITIONS:
            mode = REPO / "payload/editions" / edition / "mode.sh"
            out = bash(f'source "{mode}"; echo "${{GPU_DRIVERS_32BIT:-false}}"').stdout.strip()
            with self.subTest(edition=edition):
                self.assertEqual(out, "true" if edition == "desktop" else "false")


if __name__ == "__main__":
    unittest.main()

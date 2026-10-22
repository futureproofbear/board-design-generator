"""Device-independent board specification.

A ``BoardSpec`` says what the board *does* -- the signal groups that must reach
the programmable device, the hard peripherals it needs, the supplies the
analogue chain wants -- without naming an FPGA.  Binding a spec to a device
(``bdgen.port``) is then a solvable problem rather than a rewrite, which is the
whole point of the exercise: swap the Zynq for a PolarFire SoC and let the
framework work out what that costs.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from bdgen.model import IOStandard


@dataclass
class SignalGroup:
    """A bundle of related signals that must land on the programmable device."""
    name: str
    signals: list                       # logical signal names
    io_standard: IOStandard             # preferred standard
    net_class: str = "default"
    differential: bool = False          # signals are pair base names
    direction: str = "bidir"            # into/out of the FPGA
    bank_affinity: str = ""             # "same_bank" | "any"
    max_rate_mbps: float = 0.0
    matched_group: str = ""
    notes: str = ""
    #: True when the far-end part fixes the logic level, so the group's I/O
    #: standard may not be renegotiated to fit a bank.  Set this whenever the
    #: attached device's interface supply is not itself adjustable.
    level_fixed: bool = False
    level_fixed_reason: str = ""

    @property
    def pin_count(self) -> int:
        return len(self.signals) * (2 if self.differential else 1)

    def alternatives(self) -> list:
        """I/O standards that would also work, cheapest-change first."""
        if self.level_fixed:
            return [self.io_standard]
        alt = {
            IOStandard.LVDS: [IOStandard.LVDS, IOStandard.LVDS25],
            IOStandard.LVDS25: [IOStandard.LVDS25, IOStandard.LVDS],
            IOStandard.LVCMOS33: [IOStandard.LVCMOS33, IOStandard.LVCMOS25],
            IOStandard.LVCMOS25: [IOStandard.LVCMOS25, IOStandard.LVCMOS18],
            IOStandard.LVCMOS18: [IOStandard.LVCMOS18, IOStandard.LVCMOS25],
        }
        return alt.get(self.io_standard, [self.io_standard])


@dataclass
class PeripheralNeed:
    """A hard-macro peripheral the board requires from the device."""
    name: str                           # logical name on the board
    kind: str                           # gigabit_ethernet | usb_host | sdcard |
                                        # uart | i2c | spi | boot_flash | ddr
    required: bool = True
    notes: str = ""
    #: how each device family satisfies this need
    providers: dict = field(default_factory=dict)


@dataclass
class RailNeed:
    name: str
    voltage: float
    current_ma: float
    purpose: str = ""
    tolerance: float = 0.05
    noise_sensitive: bool = False


@dataclass
class FunctionBlock:
    name: str
    description: str = ""
    parts: list = field(default_factory=list)      # library keys
    signal_groups: list = field(default_factory=list)
    rails: list = field(default_factory=list)


@dataclass
class BoardSpec:
    name: str
    description: str = ""
    blocks: list = field(default_factory=list)
    peripherals: list = field(default_factory=list)
    input_rails: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    def signal_groups(self) -> list:
        return [g for b in self.blocks for g in b.signal_groups]

    def group(self, name: str) -> SignalGroup:
        for g in self.signal_groups():
            if g.name == name:
                return g
        raise KeyError(name)

    def rails(self) -> list:
        return [r for b in self.blocks for r in b.rails]

    def total_fabric_pins(self) -> int:
        return sum(g.pin_count for g in self.signal_groups())

    def summary(self) -> dict:
        return {
            "name": self.name,
            "blocks": len(self.blocks),
            "signal_groups": len(self.signal_groups()),
            "fabric_pins_required": self.total_fabric_pins(),
            "peripherals": [p.kind for p in self.peripherals],
            "rails": len(self.rails()),
        }

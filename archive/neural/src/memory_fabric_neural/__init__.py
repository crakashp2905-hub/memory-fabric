"""Neural Memory Observatory (NMO): optional mechanistic-interpretability subsystem.

See docs/adr/0005-neural-memory-observatory.md for the trust boundary this package must never
cross: no code here may reach memory_fabric's ActionGate, elevate, or any lifecycle/authority
mutation path, and every receipt it writes carries authority="none". Nothing imports this
package by default; it has effect only when a caller explicitly constructs a NeuralRuntime.
"""

from __future__ import annotations

__stability__ = "experimental"
__version__ = "0.1.0"

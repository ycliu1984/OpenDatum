# Demo Robotics Datasets — Provenance & License Notice

All files in `examples/datasets/` are **clean-room, deterministic synthetic fixtures** released under OpenDatum's Apache-2.0 license for reproducible PLM, GraphRAG, and ECN impact testing.

## Architectural Inspiration & Upstream License Hygiene
- **SO-ARM100 / SO-101** (`TheRobotStudio/SO-ARM100`, Apache-2.0): Desktop 6-DOF robotic arm mechanical & actuator BOM topology.
- **OpenExo** (`naubiomech/OpenExo`, Hardware CERN-OHL-P v2.0): Modular assistive exoskeleton mechatronic sub-assembly structure.
- **Sixi 2** (`MarginallyClever/sixi-2`, GPL-2.0): Referenced conceptually only; zero GPL-2.0 files are copied or bundled into this Apache-2.0 repository.

## Built-in Verification Edge Cases
1. **Shared Parts (`where_used_count > 1`)**: `ASM-CTRL-BOX`, `PRT-BRG-608ZZ`, `PRT-FST-M3X12`, and `PRT-SRV-BUS01`.
2. **Multi-Hop ECN Blast Radius**: `PRT-MCU-CTRL` -> `ASM-CTRL-BOX` -> `ASM-ARM-101` & `ASM-EXO-100`.
3. **Unchanged Blueprint Fingerprint Trap**: `PRT-LNK-UPPER` Rev A & Rev B share an identical `blueprint_sha256`.
4. **ACL Ghost Node Fixture**: `ASM-SEC-FW` is marked `acl_level: restricted`.

Regenerate deterministically via:

```bash
python scripts/generate_demo_dataset.py
```

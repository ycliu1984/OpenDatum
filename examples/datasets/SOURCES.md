# Demo Robotics Datasets — Provenance & License Notice

All files in `examples/datasets/` are **clean-room, deterministic synthetic fixtures** released under OpenDatum's Apache-2.0 license for reproducible PLM, GraphRAG, and ECN impact testing.

## Files
- `items.json`: revision-independent Item identities (`acl_level` lives on the Item).
- `item_revisions.json`: ItemRevision records labelled `<major_rev>.<minor_seq>` (e.g. `A.1`, `B.1`) with `lifecycle_state` and the parent revision pointer.
- `bom_edges.csv`: **non-exact** BOM lines (`parent_item_id,parent_major_rev,parent_minor_seq,child_item_id,find_no,qty,unit,is_phantom`). A parent *revision* references a child *item*; the child revision floats and is resolved by `LATEST_WORKING` or `LATEST_FROZEN`.
- `suppliers.json`, `ecn_history.json`: master data and historical change notices.

## Architectural Inspiration & Upstream License Hygiene
- **SO-ARM100 / SO-101** (`TheRobotStudio/SO-ARM100`, Apache-2.0): Desktop 6-DOF robotic arm mechanical & actuator BOM topology.
- **OpenExo** (`naubiomech/OpenExo`, Hardware CERN-OHL-P v2.0): Modular assistive exoskeleton mechatronic sub-assembly structure.
- **Sixi 2** (`MarginallyClever/sixi-2`, GPL-2.0): Referenced conceptually only; zero GPL-2.0 files are copied or bundled into this Apache-2.0 repository.

## Built-in Verification Edge Cases
1. **Shared Parts (`where_used_count > 1`)**: `ASM-CTRL-BOX` (used by `ASM-ARM-101` and `ASM-EXO-100`) and `PRT-BRG-608ZZ` (used by `ASM-ARM-BASE`, `ASM-ARM-JNT`, `ASM-EXO-HIP`, `ASM-EXO-KNEE`); also `PRT-FST-M3X12` and `PRT-SRV-BUS01`.
2. **Multi-Hop ECN Blast Radius**: `PRT-MCU-CTRL` -> `ASM-CTRL-BOX` -> `ASM-ARM-101` & `ASM-EXO-100`.
3. **Unchanged Blueprint Fingerprint Trap**: `PRT-LNK-UPPER` A.1 (Frozen) and B.1 (In-Work, parent A.1) share an identical `blueprint_sha256`.
4. **ACL Ghost Node Fixture**: `ASM-SEC-FW` is marked `acl_level: restricted`.

Regenerate deterministically via:

```bash
python scripts/generate_demo_dataset.py
```

# Demo Blueprints — Provenance & License Notice

All PDFs in `examples/blueprints/` are **fully synthetic, sanitized** engineering drawings drawn programmatically with PyMuPDF under OpenDatum's Apache-2.0 license. They contain no third-party drawings, logos or customer data.

## Files
- `asm_arm_101_a1_clean.pdf`: clean assembly drawing of `ASM-ARM-101` rev `A.1`.
- `asm_exo_100_a1_trap.pdf`: trap drawing of `ASM-EXO-100` rev `A.1` with planted landmines:
  1. a white cover box + red-pen FreeText annotation changing `PRT-BRG-608ZZ` qty 2 -> 4 on top of the base drawing (native text layer still says 2);
  2. a right-overflowing description cell and a continuation line without `find_no`;
  3. `find_no` 10 / 20 / 40 (30 missing);
  4. the shared part `PRT-BRG-608ZZ` and the restricted node `ASM-SEC-FW`.

Regenerate deterministically (byte-identical) via:

```bash
python scripts/generate_demo_blueprints.py
```

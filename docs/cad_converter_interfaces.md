# OpenDatum CAD Converter Interface & Adapter Architecture

OpenDatum decouples deterministic CAD-to-EBOM linking (`opendatum.cad.linker`) and single-file 3D ECN reporting (`opendatum.cad.viewer`) from proprietary CAD kernels and heavy C++ tessellation libraries through a minimal Python `Protocol` boundary.

## 1. Core `CADConverter` Protocol

Defined in `packages/core/cad/converter.py`:

```python
from pathlib import Path
from typing import Protocol, runtime_checkable
from opendatum.cad.schema import AssemblyTree

@runtime_checkable
class CADConverter(Protocol):
    def convert_step_to_glb(self, step_path: Path, output_glb_path: Path) -> AssemblyTree:
        ...
```

### Contract Guarantees

1. **Deterministic Assembly Metadata**: Every converter returns an `AssemblyTree` whose `CADNode` entries carry stable `node_id`, `name`, `part_number`, `parent_id`, and a 16-float `transform_4x4`.
2. **glTF 2.0 Node Correlation**: Every exported node in `output_glb_path` should attach `extras.node_id` and `extras.part_number` matching its `CADNode`, allowing `render_3d_ecn_viewer_html()` to apply ECN pulsing highlights and ACL ghost wireframe materials without re-parsing proprietary formats.
3. **Graceful Degradation**: Optional native adapters expose `is_available() -> bool` using lazy `importlib.util.find_spec(...)` checks and raise `ConverterUnavailableError` if invoked without their runtime dependencies. `get_default_converter(prefer_opencascade=True)` falls back cleanly to the zero-dependency `FallbackStepConverter`.
4. **Zero Proprietary Coupling in Core**: `step_parser.py`, `linker.py`, and `viewer.py` strictly use the Python standard library and never import OpenCascade, NXOpen, or SolidWorks COM APIs.

---

## 2. OpenCascade Adapter (`cascadio` / `OCP`)

`OpenCascadeConverter` provides high-fidelity B-Rep tessellation when optional Apache/LGPL OpenCascade bindings (`cascadio` or `OCP`) are installed in an environment.

- **Discovery**: Checks `importlib.util.find_spec("cascadio")` or `importlib.util.find_spec("OCP")` without eager imports at module load time.
- **Execution Path**:
  1. Converts STEP AP203/AP214 B-Rep solids into triangulated glTF 2.0 binary meshes (e.g., via `cascadio.step_to_glb` or an `OCP` `STEPCAFControl_Reader` + `RWGltf_CafWriter` bridge).
  2. Parses the assembly hierarchy via `parse_step_file(step_path)` (or aligns `XCAFDoc` node labels to STEP `PRODUCT` IDs) to return a matching `AssemblyTree`.
- **Supply-Chain Compliance**: Strictly uses standard non-PRC open-source OpenCascade bindings (`cascadio` / `OCP`); no proprietary license servers required.

---

## 3. Siemens NX Integration Pattern (STEP / JT Export Bridge)

Enterprise Siemens NX assemblies (`.prt`) should be integrated via an **out-of-process export bridge** rather than embedding `NXOpen` inside `opendatum.cad`:

1. **Licensed Host Export Stage**:
   - Run an NX headless utility (`ug_step214` for STEP AP214 or `nx_to_jt` / Teamcenter Translator for JT) on a licensed NX build node or sidecar worker.
   - Configure STEP/JT export options to preserve Teamcenter Item ID / `DB_PART_NO` in STEP `PRODUCT.id` fields and maintain assembly occurrence hierarchy (`NEXT_ASSEMBLY_USAGE_OCCURRENCE`).
2. **Adapter Implementation (`SiemensNXBridgeConverter`)**:
   - Implements `CADConverter` in an external deployment plugin or sidecar client.
   - Accepts either an exported `.step` or triggers the NX batch export bridge to produce a normalized `.step` + tessellated `.glb` (via JT-to-glTF or OpenCascade tessellation).
   - Feeds the resulting `.glb` and `AssemblyTree` directly into `link_assembly_to_ebom()` and `render_3d_ecn_viewer_html()`.
3. **Isolation Benefit**: Keeps CI pipelines, Linux containers, and air-gapped environments completely free of Siemens NX runtime binaries and license daemons.

---

## 4. SolidWorks Integration Pattern (API / Task Scheduler STEP Export Bridge)

SolidWorks native assemblies (`.sldasm` / `.sldprt`) run on Windows COM and should likewise connect through an **out-of-process STEP export bridge**:

1. **Windows Export Stage**:
   - Use **SolidWorks Task Scheduler** (scheduled batch "Export Files" task to STEP AP214) or a standalone Windows COM worker invoking `ISldWorks::OpenDoc6` and `IModelDocExtension::SaveAs` with `swSaveAsSTEPAP214`.
   - Map SolidWorks Configuration `Part Number` / PDM custom properties onto exported STEP `PRODUCT` identifiers so `opendatum.cad.linker` resolves exact and `-REV`/`_REV`-normalized matches deterministically.
2. **Adapter Implementation (`SolidWorksBridgeConverter`)**:
   - Implements `CADConverter` by consuming the exported `.step` artifact from the SolidWorks Task Scheduler staging directory (or invoking the Windows COM worker over a local queue/CLI), then delegating `.step -> .glb` conversion to `OpenCascadeConverter` or `FallbackStepConverter`.
3. **Isolation Benefit**: Eliminates `pywin32` / COM apartment threading dependencies from `packages/core/cad/`, maintaining full cross-platform compatibility across Windows 11, WSL2, and Linux Docker hosts.

---

## 5. Adapter Comparison Summary

| Adapter | Runtime Dependencies | Geometry Fidelity | Core Coupling |
| --- | --- | --- | --- |
| `FallbackStepConverter` | Python 3.13 stdlib only | Unit-cube placeholders per `CADNode` | Built-in (`opendatum.cad`) |
| `OpenCascadeConverter` | Optional `cascadio` or `OCP` | Full B-Rep tessellated meshes | Lazy `find_spec` only |
| Siemens NX Bridge | Out-of-process NX STEP/JT worker | Full native NX tessellation / STEP | External plugin / sidecar |
| SolidWorks Bridge | Out-of-process COM / Task Scheduler | Full SolidWorks STEP AP214 export | External plugin / sidecar |

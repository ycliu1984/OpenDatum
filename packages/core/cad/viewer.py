"""Self-contained single-file HTML 3D ECN Impact Viewer generator."""

from __future__ import annotations

import base64
from dataclasses import asdict
import html
import json
from pathlib import Path

from .schema import LinkReport

# Pinned non-PRC CDN (unpkg.com) for Three.js ES module & addons.
_THREE_VERSION = "0.170.0"
_THREE_MODULE_URL = f"https://unpkg.com/three@{_THREE_VERSION}/build/three.module.js"
_THREE_ADDONS_URL = f"https://unpkg.com/three@{_THREE_VERSION}/examples/jsm/"


def _safe_json_for_script(payload: object) -> str:
    """Serialize payload to JSON safe for inline <script> embedding."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return raw.replace("</", "<\\/")


def render_3d_ecn_viewer_html(
    glb_path: Path,
    link_report: LinkReport,
    output_html_path: Path,
    title: str = "OpenDatum 3D ECN Impact Viewer",
) -> Path:
    """Render a self-contained single-file HTML 3D ECN Impact Viewer.

    Embeds the binary glTF 2.0 (.glb) payload as base64 and the serialized
    LinkReport JSON directly in the output HTML. Uses Three.js + GLTFLoader +
    OrbitControls from a pinned non-PRC CDN via ES module importmap, and
    automatically falls back to an offline HTML5 Canvas isometric renderer when
    CDN access or WebGL is unavailable.
    """
    src_glb = Path(glb_path)
    dst_html = Path(output_html_path)

    glb_b64 = base64.b64encode(src_glb.read_bytes()).decode("ascii")
    report_json = _safe_json_for_script(asdict(link_report))
    safe_title = html.escape(title, quote=True)

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <style>
    :root {{
      --bg: #0f172a;
      --panel: #1e293b;
      --panel-border: #334155;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --ecn: #ef4444;
      --acl: #a855f7;
      --orphan: #f59e0b;
      --missing: #fb7185;
      --ok: #22c55e;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      width: 100%;
      height: 100%;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      overflow: hidden;
    }}
    #viewer-shell {{
      display: flex;
      width: 100%;
      height: 100vh;
      overflow: hidden;
    }}
    #sidebar {{
      width: 360px;
      min-width: 300px;
      background: var(--panel);
      border-right: 1px solid var(--panel-border);
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }}
    .sidebar-header {{
      padding: 14px 16px;
      border-bottom: 1px solid var(--panel-border);
    }}
    .sidebar-header h1 {{
      margin: 0 0 6px 0;
      font-size: 16px;
      font-weight: 600;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 6px;
      margin-top: 8px;
    }}
    .kpi {{
      background: rgba(15, 23, 42, 0.65);
      border: 1px solid var(--panel-border);
      border-radius: 6px;
      padding: 6px 8px;
      font-size: 11px;
    }}
    .kpi strong {{
      display: block;
      font-size: 15px;
      color: #f8fafc;
    }}
    .sidebar-body {{
      flex: 1;
      overflow-y: auto;
      padding: 12px 14px;
    }}
    .section-title {{
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted);
      margin: 14px 0 8px 0;
      display: flex;
      align-items: center;
      justify-content: space-between;
    }}
    .section-title:first-child {{ margin-top: 0; }}
    .item-list {{
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}
    .item-card {{
      background: rgba(15, 23, 42, 0.65);
      border: 1px solid var(--panel-border);
      border-radius: 6px;
      padding: 8px 10px;
      font-size: 12px;
      cursor: pointer;
      transition: border-color 0.15s ease, background 0.15s ease;
    }}
    .item-card:hover, .item-card.active {{
      border-color: var(--accent);
      background: rgba(56, 189, 248, 0.12);
    }}
    .item-card.static {{ cursor: default; }}
    .item-card.static:hover {{
      border-color: var(--panel-border);
      background: rgba(15, 23, 42, 0.65);
    }}
    .item-top {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 6px;
    }}
    .part-code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-weight: 600;
      color: #f8fafc;
    }}
    .node-meta {{
      font-size: 11px;
      color: var(--muted);
      margin-top: 3px;
    }}
    .badges {{
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      margin-top: 5px;
    }}
    .badge {{
      display: inline-block;
      padding: 2px 6px;
      border-radius: 999px;
      font-size: 10px;
      font-weight: 600;
      letter-spacing: 0.03em;
    }}
    .badge-exact {{ background: rgba(34, 197, 94, 0.2); color: #86efac; }}
    .badge-normalized {{ background: rgba(56, 189, 248, 0.2); color: #7dd3fc; }}
    .badge-ecn {{ background: rgba(239, 68, 68, 0.25); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.5); }}
    .badge-acl {{ background: rgba(168, 85, 247, 0.22); color: #d8b4fe; border: 1px solid rgba(168, 85, 247, 0.5); }}
    .badge-orphan {{ background: rgba(245, 158, 11, 0.22); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.5); }}
    .badge-missing {{ background: rgba(251, 113, 133, 0.22); color: #fda4af; border: 1px solid rgba(251, 113, 133, 0.5); }}
    #viewport-wrap {{
      flex: 1;
      position: relative;
      background: radial-gradient(circle at 50% 35%, #1e293b 0%, #0b1120 100%);
      overflow: hidden;
    }}
    #three-container, #offline-isometric-canvas {{
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
    }}
    #offline-isometric-canvas {{
      display: none;
    }}
    #renderer-status {{
      position: absolute;
      top: 12px;
      right: 14px;
      padding: 6px 10px;
      border-radius: 6px;
      font-size: 11px;
      font-weight: 600;
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid var(--panel-border);
      color: var(--text);
      z-index: 10;
    }}
    #legend {{
      position: absolute;
      bottom: 12px;
      left: 14px;
      display: flex;
      gap: 12px;
      padding: 7px 12px;
      border-radius: 6px;
      background: rgba(15, 23, 42, 0.82);
      border: 1px solid var(--panel-border);
      font-size: 11px;
      z-index: 10;
    }}
    .legend-item {{ display: flex; align-items: center; gap: 6px; }}
    .swatch {{ width: 10px; height: 10px; border-radius: 2px; display: inline-block; }}
    .swatch-ecn {{ background: #ef4444; box-shadow: 0 0 6px #ef4444; }}
    .swatch-acl {{ background: transparent; border: 1px dashed #c084fc; }}
    .swatch-normal {{ background: #94a3b8; }}
    .swatch-orphan {{ background: #f59e0b; }}
  </style>
  <script type="importmap">
  {{
    "imports": {{
      "three": "{_THREE_MODULE_URL}",
      "three/addons/": "{_THREE_ADDONS_URL}"
    }}
  }}
  </script>
</head>
<body>
  <div id="viewer-shell">
  <aside id="sidebar">
    <div class="sidebar-header">
      <h1>{safe_title}</h1>
      <div class="kpi-grid" id="kpi-grid"></div>
    </div>
    <div class="sidebar-body">
      <div class="section-title">
        <span>Matched BOM Items</span>
        <span id="matched-count" class="badge badge-exact">0</span>
      </div>
      <ul id="matched-list" class="item-list"></ul>

      <div class="section-title">
        <span>Orphan 3D Nodes</span>
        <span id="orphan-count" class="badge badge-orphan">0</span>
      </div>
      <ul id="orphan-3d-list" class="item-list"></ul>

      <div class="section-title">
        <span>Missing 3D BOM Parts</span>
        <span id="missing-count" class="badge badge-missing">0</span>
      </div>
      <ul id="missing-bom-list" class="item-list"></ul>
    </div>
  </aside>

  <main id="viewport-wrap">
    <div id="renderer-status">Initializing 3D Viewer...</div>
    <div id="three-container"></div>
    <canvas id="offline-isometric-canvas"></canvas>
    <div id="legend">
      <span class="legend-item"><span class="swatch swatch-ecn"></span>ECN Impacted (Pulsing Red)</span>
      <span class="legend-item"><span class="swatch swatch-acl"></span>ACL Restricted (Ghost Wireframe)</span>
      <span class="legend-item"><span class="swatch swatch-normal"></span>Unaffected (Metallic)</span>
      <span class="legend-item"><span class="swatch swatch-orphan"></span>Orphan 3D Node</span>
    </div>
  </main>
  </div>

  <script id="opendatum-glb-base64" type="application/octet-stream">{glb_b64}</script>
  <script id="opendatum-link-report" type="application/json">{report_json}</script>

  <script type="module">
    const GLB_BASE64 = document.getElementById("opendatum-glb-base64").textContent.trim();
    const LINK_REPORT = JSON.parse(document.getElementById("opendatum-link-report").textContent);

    const matchByNodeId = new Map();
    for (const m of LINK_REPORT.matches || []) {{
      matchByNodeId.set(m.cad_node_id, m);
    }}

    function base64ToUint8Array(b64) {{
      const binary = atob(b64);
      const len = binary.length;
      const bytes = new Uint8Array(len);
      for (let i = 0; i < len; i += 1) {{
        bytes[i] = binary.charCodeAt(i);
      }}
      return bytes;
    }}

    function decodeGlbJsonChunk(bytes) {{
      const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
      const jsonLen = view.getUint32(12, true);
      const jsonBytes = bytes.slice(20, 20 + jsonLen);
      return JSON.parse(new TextDecoder("utf-8").decode(jsonBytes));
    }}

    const glbBytes = base64ToUint8Array(GLB_BASE64);
    const gltfMeta = decodeGlbJsonChunk(glbBytes);
    const gltfNodeMetaById = new Map();
    for (const node of gltfMeta.nodes || []) {{
      const nid = node.extras && node.extras.node_id ? node.extras.node_id : node.name;
      gltfNodeMetaById.set(nid, node);
    }}

    let focusCallback = () => {{}};

    function setActiveCard(nodeId) {{
      document.querySelectorAll(".item-card[data-node-id]").forEach((el) => {{
        el.classList.toggle("active", el.dataset.nodeId === nodeId);
      }});
    }}

    function focusNode(nodeId) {{
      setActiveCard(nodeId);
      focusCallback(nodeId);
    }}

    function buildSidebar() {{
      const stats = LINK_REPORT.summary_stats || {{}};
      const kpiGrid = document.getElementById("kpi-grid");
      const kpis = [
        ["CAD Nodes", stats.total_cad_nodes ?? (LINK_REPORT.matches || []).length],
        ["ECN Impacted", stats.ecn_impacted_nodes ?? 0],
        ["ACL Ghost", stats.acl_restricted_nodes ?? 0],
        ["Matched", stats.matched_cad_nodes ?? 0],
        ["Orphan 3D", (LINK_REPORT.orphan_3d_nodes || []).length],
        ["Missing 3D", (LINK_REPORT.missing_3d_bom_parts || []).length],
      ];
      kpiGrid.innerHTML = kpis
        .map(([label, val]) => `<div class="kpi"><strong>${{val}}</strong>${{label}}</div>`)
        .join("");

      const matchedList = document.getElementById("matched-list");
      const orphanList = document.getElementById("orphan-3d-list");
      const missingList = document.getElementById("missing-bom-list");

      const matchedItems = (LINK_REPORT.matches || []).filter((m) => m.match_type !== "unmatched");
      document.getElementById("matched-count").textContent = String(matchedItems.length);
      document.getElementById("orphan-count").textContent = String((LINK_REPORT.orphan_3d_nodes || []).length);
      document.getElementById("missing-count").textContent = String((LINK_REPORT.missing_3d_bom_parts || []).length);

      for (const m of matchedItems) {{
        const meta = gltfNodeMetaById.get(m.cad_node_id);
        const displayName = m.acl_restricted
          ? "[RESTRICTED SUB-ASSEMBLY]"
          : (meta ? meta.name : m.cad_node_id);
        const li = document.createElement("li");
        li.className = "item-card";
        li.dataset.nodeId = m.cad_node_id;
        li.innerHTML = `
          <div class="item-top">
            <span class="part-code">${{m.bom_part_number}}</span>
            <span class="badge ${{m.match_type === "exact" ? "badge-exact" : "badge-normalized"}}">${{m.match_type.toUpperCase()}}</span>
          </div>
          <div class="node-meta">Node ${{m.cad_node_id}} &middot; ${{displayName}}</div>
          <div class="badges">
            ${{m.ecn_impacted ? '<span class="badge badge-ecn">ECN IMPACTED</span>' : ""}}
            ${{m.acl_restricted ? '<span class="badge badge-acl">ACL RESTRICTED</span>' : ""}}
          </div>
        `;
        li.addEventListener("click", () => focusNode(m.cad_node_id));
        matchedList.appendChild(li);
      }}

      for (const orphanId of LINK_REPORT.orphan_3d_nodes || []) {{
        const meta = gltfNodeMetaById.get(orphanId);
        const partNo = meta && meta.extras ? meta.extras.part_number : "UNLINKED";
        const li = document.createElement("li");
        li.className = "item-card";
        li.dataset.nodeId = orphanId;
        li.innerHTML = `
          <div class="item-top">
            <span class="part-code">${{partNo}}</span>
            <span class="badge badge-orphan">ORPHAN 3D</span>
          </div>
          <div class="node-meta">Node ${{orphanId}} &middot; ${{meta ? meta.name : "Unmatched 3D Node"}}</div>
        `;
        li.addEventListener("click", () => focusNode(orphanId));
        orphanList.appendChild(li);
      }}

      for (const missingPart of LINK_REPORT.missing_3d_bom_parts || []) {{
        const li = document.createElement("li");
        li.className = "item-card static";
        li.innerHTML = `
          <div class="item-top">
            <span class="part-code">${{missingPart}}</span>
            <span class="badge badge-missing">MISSING 3D</span>
          </div>
          <div class="node-meta">Present in EBOM, absent from 3D STEP geometry</div>
        `;
        missingList.appendChild(li);
      }}
    }}

    async function startThreeJsRenderer(THREE, OrbitControls, GLTFLoader) {{
      const container = document.getElementById("three-container");
      const statusEl = document.getElementById("renderer-status");

      const scene = new THREE.Scene();
      scene.background = new THREE.Color(0x0f172a);

      const camera = new THREE.PerspectiveCamera(
        45,
        container.clientWidth / Math.max(1, container.clientHeight),
        0.1,
        1000
      );
      camera.position.set(8, 7, 10);

      const renderer = new THREE.WebGLRenderer({{ antialias: true }});
      renderer.setPixelRatio(window.devicePixelRatio || 1);
      renderer.setSize(container.clientWidth, container.clientHeight);
      container.appendChild(renderer.domElement);

      const controls = new OrbitControls(camera, renderer.domElement);
      controls.enableDamping = true;

      scene.add(new THREE.AmbientLight(0xffffff, 0.7));
      const keyLight = new THREE.DirectionalLight(0xffffff, 1.35);
      keyLight.position.set(12, 18, 10);
      scene.add(keyLight);
      const fillLight = new THREE.DirectionalLight(0x93c5fd, 0.5);
      fillLight.position.set(-10, 6, -8);
      scene.add(fillLight);

      const grid = new THREE.GridHelper(24, 24, 0x334155, 0x1e293b);
      grid.position.y = -0.55;
      scene.add(grid);

      const ecnMaterials = [];
      const objectByNodeId = new Map();

      const loader = new GLTFLoader();
      const gltf = await new Promise((resolve, reject) => {{
        loader.parse(glbBytes.buffer, "", resolve, reject);
      }});

      gltf.scene.traverse((obj) => {{
        if (!obj.isMesh) return;
        const extras = obj.userData || {{}};
        const nodeId = extras.node_id || obj.name;
        const link = matchByNodeId.get(nodeId);
        objectByNodeId.set(nodeId, obj);

        if (link && link.acl_restricted) {{
          // Translucent wireframe ghost material for ACL-restricted nodes
          obj.material = new THREE.MeshStandardMaterial({{
            color: 0xc084fc,
            transparent: true,
            opacity: 0.25,
            wireframe: true,
            depthWrite: false,
          }});
        }} else if (link && link.ecn_impacted) {{
          // Pulsing red emissive highlight for ECN-impacted nodes
          const mat = new THREE.MeshStandardMaterial({{
            color: 0xdc2626,
            emissive: new THREE.Color(0xff1e1e),
            emissiveIntensity: 0.65,
            metalness: 0.35,
            roughness: 0.35,
          }});
          ecnMaterials.push(mat);
          obj.material = mat;
        }} else if (link && link.match_type === "unmatched") {{
          // Orphan 3D node tint
          obj.material = new THREE.MeshStandardMaterial({{
            color: 0xf59e0b,
            metalness: 0.4,
            roughness: 0.45,
          }});
        }} else {{
          // Normal metallic shading for unaffected nodes
          obj.material = new THREE.MeshStandardMaterial({{
            color: 0x94a3b8,
            metalness: 0.75,
            roughness: 0.25,
          }});
        }}
      }});

      scene.add(gltf.scene);

      const box = new THREE.Box3().setFromObject(gltf.scene);
      const center = box.getCenter(new THREE.Vector3());
      controls.target.copy(center);
      camera.position.set(center.x + 8, center.y + 7, center.z + 10);
      controls.update();

      focusCallback = (nodeId) => {{
        const targetObj = objectByNodeId.get(nodeId);
        if (!targetObj) return;
        const pos = new THREE.Vector3();
        targetObj.getWorldPosition(pos);
        controls.target.copy(pos);
        camera.position.set(pos.x + 3.2, pos.y + 2.6, pos.z + 3.6);
        controls.update();
      }};

      window.addEventListener("resize", () => {{
        const w = container.clientWidth;
        const h = Math.max(1, container.clientHeight);
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h);
      }});

      statusEl.textContent = "Three.js WebGL Renderer (Interactive)";

      const clock = new THREE.Clock();
      function animate() {{
        requestAnimationFrame(animate);
        const t = clock.getElapsedTime();
        const pulse = 0.3 + 0.65 * (0.5 + 0.5 * Math.sin(t * 4.2));
        for (const mat of ecnMaterials) {{
          mat.emissiveIntensity = pulse;
        }}
        controls.update();
        renderer.render(scene, camera);
      }}
      animate();
    }}

    function startOfflineCanvasFallback(reason) {{
      const threeContainer = document.getElementById("three-container");
      const canvas = document.getElementById("offline-isometric-canvas");
      const statusEl = document.getElementById("renderer-status");

      threeContainer.style.display = "none";
      canvas.style.display = "block";
      statusEl.textContent = "Offline HTML5 Canvas Isometric Fallback";
      if (reason) {{
        statusEl.title = String(reason);
      }}

      const ctx = canvas.getContext("2d");
      let focusedNodeId = null;

      focusCallback = (nodeId) => {{
        focusedNodeId = nodeId;
      }};

      const cubeVertices = [
        [-0.5, -0.5, -0.5], [0.5, -0.5, -0.5], [0.5, 0.5, -0.5], [-0.5, 0.5, -0.5],
        [-0.5, -0.5,  0.5], [0.5, -0.5,  0.5], [0.5, 0.5,  0.5], [-0.5, 0.5,  0.5],
      ];
      const cubeFaces = [
        [3, 2, 6, 7], // top (+Y)
        [4, 5, 6, 7], // front (+Z)
        [1, 5, 6, 2], // right (+X)
      ];
      const cubeEdges = [
        [0,1],[1,2],[2,3],[3,0],[4,5],[5,6],[6,7],[7,4],[0,4],[1,5],[2,6],[3,7],
      ];

      function resizeCanvas() {{
        const rect = canvas.parentElement.getBoundingClientRect();
        canvas.width = Math.max(320, Math.floor(rect.width));
        canvas.height = Math.max(240, Math.floor(rect.height));
      }}
      resizeCanvas();
      window.addEventListener("resize", resizeCanvas);

      function projectIso(x, y, z, cx, cy, scale) {{
        const cos30 = 0.8660254;
        const sin30 = 0.5;
        return [
          cx + (x - z) * cos30 * scale,
          cy + ((x + z) * sin30 - y) * scale,
        ];
      }}

      function drawFrame(ts) {{
        const w = canvas.width;
        const h = canvas.height;
        ctx.clearRect(0, 0, w, h);

        const nodes = gltfMeta.nodes || [];
        let focusOffset = [0, 0, 0];
        if (focusedNodeId) {{
          const fn = gltfNodeMetaById.get(focusedNodeId);
          if (fn && fn.translation) focusOffset = fn.translation;
        }} else if (nodes.length > 0) {{
          let sx = 0, sy = 0, sz = 0;
          for (const n of nodes) {{
            const t = n.translation || [0, 0, 0];
            sx += t[0]; sy += t[1]; sz += t[2];
          }}
          focusOffset = [sx / nodes.length, sy / nodes.length, sz / nodes.length];
        }}

        const scale = focusedNodeId ? 58 : 40;
        const cx = w * 0.5;
        const cy = h * 0.52;
        const pulse = 0.55 + 0.45 * Math.sin(ts * 0.005);

        // Painter's algorithm sort by isometric depth (x + z)
        const sortedNodes = [...nodes].sort((a, b) => {{
          const ta = a.translation || [0, 0, 0];
          const tb = b.translation || [0, 0, 0];
          return (ta[0] + ta[2]) - (tb[0] + tb[2]);
        }});

        for (const node of sortedNodes) {{
          const nodeId = node.extras && node.extras.node_id ? node.extras.node_id : node.name;
          const link = matchByNodeId.get(nodeId);
          const t = node.translation || [0, 0, 0];
          const dx = t[0] - focusOffset[0];
          const dy = t[1] - focusOffset[1];
          const dz = t[2] - focusOffset[2];

          const pts = cubeVertices.map(([vx, vy, vz]) =>
            projectIso(dx + vx, dy + vy, dz + vz, cx, cy, scale)
          );

          const isAcl = Boolean(link && link.acl_restricted);
          const isEcn = Boolean(link && link.ecn_impacted);
          const isOrphan = Boolean(link && link.match_type === "unmatched");
          const isFocused = nodeId === focusedNodeId;

          if (isAcl) {{
            ctx.save();
            ctx.setLineDash([4, 3]);
            ctx.strokeStyle = "rgba(192, 132, 252, 0.72)";
            ctx.lineWidth = isFocused ? 2.4 : 1.3;
            for (const [a, b] of cubeEdges) {{
              ctx.beginPath();
              ctx.moveTo(pts[a][0], pts[a][1]);
              ctx.lineTo(pts[b][0], pts[b][1]);
              ctx.stroke();
            }}
            ctx.restore();
          }} else {{
            const palette = isEcn
              ? [
                  `rgba(239, 68, 68, ${{(0.55 + 0.4 * pulse).toFixed(2)}})`,
                  `rgba(220, 38, 38, ${{(0.5 + 0.4 * pulse).toFixed(2)}})`,
                  `rgba(185, 28, 28, ${{(0.5 + 0.4 * pulse).toFixed(2)}})`,
                ]
              : isOrphan
                ? ["#fbbf24", "#f59e0b", "#d97706"]
                : ["#cbd5e1", "#94a3b8", "#64748b"];

            cubeFaces.forEach((face, idx) => {{
              ctx.beginPath();
              ctx.moveTo(pts[face[0]][0], pts[face[0]][1]);
              for (let k = 1; k < face.length; k += 1) {{
                ctx.lineTo(pts[face[k]][0], pts[face[k]][1]);
              }}
              ctx.closePath();
              ctx.fillStyle = palette[idx];
              ctx.fill();
              ctx.strokeStyle = isFocused ? "#38bdf8" : "#0f172a";
              ctx.lineWidth = isFocused ? 2.4 : 1.0;
              ctx.stroke();
            }});
          }}

          const labelPt = projectIso(dx, dy + 0.72, dz, cx, cy, scale);
          ctx.fillStyle = isFocused ? "#38bdf8" : "#e2e8f0";
          ctx.font = isFocused ? "bold 11px monospace" : "10px monospace";
          ctx.textAlign = "center";
          const labelText = isAcl
            ? "[RESTRICTED]"
            : (link && link.bom_part_number ? link.bom_part_number : nodeId);
          ctx.fillText(labelText, labelPt[0], labelPt[1]);
        }}

        requestAnimationFrame(drawFrame);
      }}

      requestAnimationFrame(drawFrame);
    }}

    async function initViewer() {{
      buildSidebar();
      try {{
        const probe = document.createElement("canvas");
        const gl = probe.getContext("webgl2") || probe.getContext("webgl");
        if (!gl) {{
          throw new Error("WebGL context unavailable");
        }}
        const [THREE, controlsMod, loaderMod] = await Promise.all([
          import("three"),
          import("three/addons/controls/OrbitControls.js"),
          import("three/addons/loaders/GLTFLoader.js"),
        ]);
        await startThreeJsRenderer(THREE, controlsMod.OrbitControls, loaderMod.GLTFLoader);
      }} catch (err) {{
        startOfflineCanvasFallback(err);
      }}
    }}

    initViewer();
  </script>
</body>
</html>
"""

    dst_html.parent.mkdir(parents=True, exist_ok=True)
    dst_html.write_text(html_doc, encoding="utf-8", newline="\n")
    return dst_html

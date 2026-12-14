# Spike H: real CAD and building-model toolchains in Archil's runtime

**Verdict: yes.** Real open toolchains run in Archil's default-size exec VM (2 vCPU / 4 GiB) on real building models, fast
enough to keep Spike G's loop:
- **All five toolchains ran:** IfcOpenShell, build123d (the OpenCascade kernel), OpenSCAD, Blender and FreeCAD.
- **3 options:** on the real Duplex IFC (2.4 MB), each built on its own branch: edit, write the IFC, make a GLB, compute
  metrics with the geometry kernel, and diff elements against the base. **5.6 to 5.9 s** from the base checkpoint.
- **24 options:** 7.7 to 7.8 s, 24 of 24 ok, byte-identical across runs.
- **The 13 MB Clinic model:** 24 options in 18.6 s.

Packaging that works best: the toolchain as a **tarball on the Archil disk, unpacked to `/tmp` at the start of each exec
(0.8 to 0.9 s)**. Sandboxes work too, but in this loop they buy nothing that parallel exec VMs do not already give.

Window: 16:37 to 17:15 UTC, 9 Dec 2026. Disk: `archil-spike-h` = `dsk-<disk-id>`, new for this spike. Its
default disk token is kept only in the gitignored `spikes/h-cad/.secrets/` and was never used.

Tags:
- **[ran]**: run from this container against Archil (aws-us-east-1). The raw file is named; all raw files are in
  `results/raw/h-*`.
- **[docs]**: the URL I opened.
- **[untested]**: not tried.

Times for one VM:
- **wall:** from the start request to the poll that returned done, measured here, including about 0.3 to 1 s of HTTP
  and polling overhead.
- **exec:** Archil's `executeMs`.

Code: `spikes/h-cad/`.
- `ax.py`: the exec client.
- `vm/ifc_job.py`: the IFC option job.
- `vm/cad_job.py`: build123d.
- `vm/house.scad`: OpenSCAD.
- `vm/blend_job.py`: Blender.
- `vm/fc_job.py`: FreeCAD.
- `loop.py`: the branch loop.
- `routes*.py`, `big.py`, `tools3.py`, `conv.py`: the packaging, model-size and toolchain tests.
- `sandbox*.py`, `desktop*.py`: the sandbox and desktop tests.

## Answers in one table

| Toolchain | Runs where | Route used | One-time cost | Per run (wall / work in VM) | Peak memory | Largest real model handled |
| --- | --- | --- | --- | --- | --- | --- |
| IfcOpenShell 0.9 (Python API) + IfcConvert 0.8 | exec, 2 vCPU / 4 GiB | tarball on disk (370 MB) | `pip --target` 6.7 s + IfcConvert download 0.9 s, once | Duplex full job: 4.3 to 5.6 s wall, job 2.7 s. Clinic 13 MB: 14.5 s wall | 125 MB (Duplex), 258 + 321 MB (Clinic), 625 + 953 MB (Schependomlaan) | Schependomlaan 65 MB (academic-use licence only): 30.8 s on 2 vCPU, 20.7 s on 8 vCPU / 16 GiB (bills 4 calls). Largest CC BY: Clinic HVAC 27 MB, 20.6 s |
| build123d 0.12 (OCC kernel via OCP) | exec | tarball on disk (725 MB incl. libGL) | pip 9.7 to 13.2 s + `apt-get install libgl1` 22.8 s, once | 2 houses with 17 and 65 booleans, STEP + GLB: 9.7 s wall for both, setup 1.7 s, import 1.1 to 1.6 s, build 0.2 / 1.9 s | 444 MB | Parametric (generated), 1.26 MB STEP |
| OpenSCAD 2026.12 | exec | public image `baseImage` / Build Image `imageId` | first use 15.7 s; Build Image 24.6 s | House with booleans: manifold backend 22 to 52 ms, CGAL 1.4 s; 3.7 to 4.5 s wall | not measured | Generated (OpenSCAD reads no IFC) |
| Blender 5.4 headless | exec | public image `blendergrid/blender:5.4` | first use 30.6 s | Duplex GLB: import, decimate, preview GLB and a 640×400 Cycles CPU PNG in 3.4 s (11.7 s wall). Clinic HVAC GLB (528k faces to 104k): 10.5 s (18.8 s wall) | 647 MB / 1,014 MB | Clinic HVAC (15 MB GLB from a 27 MB IFC) |
| FreeCAD 1.1.1 FreeCADCmd | exec | public image (2.9 GB) | first use 123 s | Part booleans + STEP: 1.1 s (7.7 s wall) | 86 to 147 MB | Booleans run. **IFC import failed**: the BIM importer needs PySide6, absent headless; ifcopenshell, pip-installed into the image (4.9 s), does open the Duplex inside FreeCADCmd (147 ms) |
| FreeCAD 1.0.2 GUI | desktop sandbox | AppImage from GitHub, extracted on the root disk | download 3.4 s, extract 5.5 s | Opened an option's IFC from a disk branch (screenshot). A second launch with a full-import macro showed no window | not measured | Duplex option |

Every exec above ran at the default size (one call each, $0.00005) except the 8 vCPU / 16 GiB Schependomlaan run.

## 1. Getting a heavy toolchain into an exec VM (IfcOpenShell first)

The same real job ran through each route [ran, `h-routes-r1.json`, `h-routes-r2.json`, `h-routes-dcopies.json`,
`h-conv-c1-*.json`]: open the Duplex, write it, diff it, compute geometry metrics and write a GLB.

| Route | One-time cost | Per exec start | Per exec run | What breaks |
| --- | --- | --- | --- | --- |
| **a. pip (or apt) at exec time, default image** | none | queue about 1 to 1.5 s | **setup 6.1 to 6.3 s** (pip 198 MB + IfcConvert zip), then job 2.4 to 2.6 s; **9.6 to 10.4 s wall** | Every exec pays the install and depends on PyPI and GitHub being up. build123d adds apt: pip 9.7 to 13.2 s plus `apt-get install libgl1` 22.8 s per exec [`h-a-apt-b123d.json`] |
| **b. `baseImage`, public image with the tool** | first use: 15.7 s (openscad, 226 MB compressed), 30.6 s (blender, 650 MB), 44.0 s (aecgeeks/ifcopenshell, 784 MB), 122.8 s (FreeCAD, 2.9 GB) [`h-b-first-*.json`] | queue 2.0 to 2.7 s on the second use [`h-b-second-*`, `h-routes-r1`]; **3.4 to 4.7 s about 20 min after last use** (still prepared, not first-use cost) [`h-tool-warm-*.json`] | IfcConvert Duplex to GLB 1.5 to 1.8 s (3.4 to 4.3 s wall); Clinic 7.2 s (8.4 s wall) | **The public IfcOpenShell image has IfcConvert but no numpy and no pip**: `ifcopenshell.api` fails with `ModuleNotFoundError: No module named 'numpy'`. So the Python API route needs an image that does not exist publicly. How long images stay prepared beyond 20 min: unknown |
| **c. Build Image, then `imageId`** | `POST /api/images` to ready: 24.6 s (openscad:trixie, new); 4.3 s (aecgeeks/ifcopenshell:22.04, which appears to reuse the prepared v0.8.0 layers) [`h-c-build-start.json`, Get Image timestamps] | queue 0.8 to 2.1 s | Same as b: Duplex conversion 1.6 s (2.4 to 3.4 s wall) | Same missing numpy as b. Build Image only pulls an existing OCI reference: no Dockerfile, so a custom image must be pushed to a registry first [docs] https://docs.archil.com/api-reference/images/build-image.md. Not done: no registry was available to this spike |
| **d1. Installed onto the disk as files (`pip --target`), mounted** | 6.7 s install, 2,577 files, 267 MB | default-image queue, about 0.7 to 1.5 s | first VM to read the tree: Python import **2.6 s**; later VMs 0.9 to 1.0 s; job 3.4 to 5.5 s, wall 4.4 to 6.8 s | Many small files over the mount cost about 0.8 s more than a local install, even when warm |
| **d1 + prefetch** | `POST /api/disks/{id}/prefetch` for all 2,577 files: 2.7 s, `bytesWarmed: 0` [`h-prefetch-*.json`] | same | **no change**: import 2.6 s cold with and without prefetch | Freshly written data is already in Archil's cache, so prefetch warmed nothing. What it does after eviction: unknown [untested] |
| **d2. Tarball on the disk, unpacked to `/tmp` per exec** | tar of venv + IfcConvert, 370 MB, 2.5 s once | default-image queue | **setup 0.81 to 0.89 s**, then job 2.7 s at local-install speed (import 0.2 s); **4.3 to 5.6 s wall** | Tied to the default image's Python 3.10 and glibc. If Archil changes its default image, rebuild the tarball. build123d's 725 MB tarball took 1.7 s |

**Recommendation for packaging:** d2, a tarball on the disk, for anything Python-based. It needs no registry, makes no
network call per exec, and keeps the fastest queue. The user's idea of prebuilding onto the disk works, but as one file,
not as a tree. For tools already shipped as a good public image (OpenSCAD, Blender), `baseImage` is fine once warm. The
first use takes 15 to 123 s, so warm it before a demo.

## 2. Real toolchains on real models

Models (all fetched by an exec VM straight onto the disk, `models/`) [ran, `h-dl-models.json`]:

| File | Size | Source | Licence |
| --- | --- | --- | --- |
| Duplex_A_20110907.ifc (Revit 2011, IFC2X3, 295 products) | 2.4 MB | buildingsmart-community/Community-Sample-Test-Files, commit `e464f80`, "IFC 2.3.0.1 (IFC 2x3)/Duplex Apartment" | CC BY 4.0 (folder README) |
| Duplex_MEP_20110907.ifc | 17.9 MB | same folder | CC BY 4.0 |
| Clinic_Architectural.ifc (3,318 products) | 13.0 MB | same repo, "Medical-Dental Clinic" (a real building, redacted) | CC BY 4.0 (folder README) |
| Clinic_HVAC.ifc (11,363 products) | 26.9 MB | same folder | CC BY 4.0 |
| IFC Schependomlaan incl planningsdata.ifc (3,508 products) | 65.1 MB | same repo, "Schependomlaan/As Planned models" | **Not open**: "permission to use the data for scientific and academic purposes" (folder README). Used for a size test only |

The KIT FZK-Haus was not fetched. **The largest openly licensed model I found is Clinic_HVAC at 27 MB.** I found no
furnished open model in the hundreds of MB. The 65 MB model is academic-use only.

**IfcOpenShell job** (`vm/ifc_job.py`), per option:
1. Open the base IFC and apply a deterministic edit:
   - raise the storeys by dz per level (a taller storey height);
   - move N walls by dx;
   - add N pieces of furniture from a five-item library (table, bed, sofa, desk, shelf) as extruded boxes contained in
     the right storey, with GUIDs derived from inputs.
2. Write the IFC.
3. Element-level diff by GlobalId against the base: class, name, container, placement, representation.
4. Metrics: counts per class, storeys, plus volumes and floor areas from the geometry iterator, which tessellates
   through OpenCascade.
5. A GLB via IfcConvert.

[ran, `h-big-b1-*.json`, `h-routes-*.json`]

| Model | Size | 2 vCPU job (open, edit, write, diff, metrics, GLB) | GLB | Memory (Python + IfcConvert) |
| --- | --- | --- | --- | --- |
| Duplex | 2.4 MB | 2.7 s (GLB 1.2 s) | 1.0 MB | 125 + 125 MB |
| Clinic architectural, + 20 desks | 13 MB | 12.1 s (GLB 6.5 s, metrics 3.2 s) | 6.8 MB | 258 + 378 MB |
| Clinic HVAC (no geometry metrics) | 27 MB | 17.8 s (GLB 12.7 s) | 15.3 MB | 382 + 605 MB |
| Schependomlaan | 65 MB | 28.1 s (GLB 20.3 s) | 20.8 MB | 625 + 953 MB |
| Schependomlaan, 8 vCPU / 16 GiB | 65 MB | 12.1 s (GLB 6.2 s) | 20.8 MB | 649 + 1,203 MB |

- Nothing came near the 4 GiB or the 5-minute limit. The 8 vCPU size bills as 4 calls ($0.0002).
- **Element diff works**:
  - storey +0.3 m: 278 of 295 Duplex products changed (everything above the lowest storey moved);
  - 3 walls moved: 7 changed (the walls plus their hosted openings and windows);
  - 4 beds: 4 added.
- **GLB determinism**: IfcConvert with `-j 2` gave a different GLB on every run of the same input, even different sizes.
  **`-j 1` gave 3 of 3 identical** [`h-big-b1-glbdet-j1.json`]. The job uses `-j 1`; the Duplex GLB costs about 1.2 s at
  that setting.
- **A bug found and fixed** before the loop: editing a storey's placement point in place moved other things that shared
  that point (furniture volume changed under a storey edit). The job now writes new placement entities.

**build123d** (`vm/cad_job.py`) [ran, `h-cad-b123d-1.json`]:
- A walled house with slabs, window and door openings, and optional columns.
- 2 storeys with 17 cuts built in 0.20 s; 4 storeys with 65 cuts and 6 columns in 1.95 s.
- STEP 21 / 92 ms, GLB 8 / 46 ms.
- Volumes and surface areas come from the kernel.
- The roof in this script is cut away to nothing (volume 0, a script bug, not fixed).
- Breaks without `libGL.so.1`; the tarball carries the 9 libraries it needs.

**OpenSCAD** [ran, `h-tool-t1-openscad-*.json`]:
- A house with openings, a roof and balconies.
- Manifold backend 22 to 52 ms, CGAL 1.4 s.
- STL output identical across `baseImage` (bookworm) and `imageId` (trixie): `5011b3f297f92f3e`.

**Blender** [ran, `h-tool-t1-blender-*.json`]:
- Imported the IfcConvert GLBs, decimated them, wrote a preview GLB and a Cycles CPU thumbnail.
- Thumbnails: `results/raw/h-thumb-t1-blender-duplex.png`, `h-thumb-t1-blender-clinic.png`.
- download.blender.org returned HTTP 403 to a sandbox, so a Blender tarball is not fetchable from there. The Docker
  Hub image works.

**FreeCAD headless** [ran, `h-tool-t1-freecad.json`, `h-tool-warm-freecad-ifc.json`, `h-tool-freecad-ifc2.json`]:
- Booleans and STEP work.
- IFC import does not: `No module named 'PySide6'` from `importers.importIFC`, after ifcopenshell was added.

## 3. The loop on a real model

`loop.py`, driven from this container as the DO would drive it [ran, `h-loop-*.json`, `h-loop-determinism.json`]:
1. Seed on main: copy the base IFC, build the base outputs, checkpoint `h0-<run>`.
2. N branches from it, in parallel.
3. One async exec per branch: main mounted read-only for the tools tarball, the branch mounted conditional. Each exec
   unpacks the tools, runs the edit and writes `house-<run>/option/{model.ifc, model.glb, metrics.json, diff.json,
   op.json}` on its branch.
4. Poll all.

| Run | Model | Options | Branches created | Execs started | VM start spread | First VM start to last VM end | Checkpoint to all done | OK |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| L3a / L3b | Duplex | 3 (storey +0.3 m, move 3 walls 0.6 m, 4 beds) | 0.45 / 0.17 s | 0.24 / 0.20 s | 0.13 / 0.27 s | 3.3 / 3.4 s | **5.9 / 5.6 s** | 3 / 3 |
| S24a-d (4 runs) | Duplex | 24 combinations (4 storey heights × 3 wall moves × furniture item and count) | 0.54 to 0.59 s | 0.57 to 0.66 s | 1.2 to 1.4 s | 4.4 to 4.6 s | **7.7 to 7.8 s** | 24 / 24 each |
| C3a | Clinic 13 MB | 3 | 0.20 s | 0.21 s | 3 ms | 13.0 s | 15.6 s | 3 / 3 |
| C24a | Clinic 13 MB | 24 | 0.49 s | 0.59 s | 1.5 s | 15.4 s | **18.6 s** | 24 / 24 |

- Per option in the VM: executeMs median 4.1 s (Duplex), 13.9 s (Clinic); job median 2.7 s and 12.6 s.
- Seeding (one exec plus checkpoint): 5.3 to 5.7 s (Duplex), 14.5 s (Clinic).
- **Byte-identical across two runs:**
  - S24c against S24d: **24 of 24 for all four outputs** (IFC, GLB, metrics, diff), and the base too.
  - Earlier pairs (L3, S24a/b): GLB, metrics and diff 24 of 24, but the IFC matched only for the storey edit. The cause
    was `ifcopenshell.api` stamping new `IfcOwnerHistory` rows with the wall clock. They are now pinned to a fixed
    time.
- Metrics and diff hashes from the VM equal those from a local run in this container (same IfcOpenShell 0.9.0).
- Cost: 24 options = 25 calls ≈ $0.0013. Branches: 129 on this disk at 17:13 UTC (from `GET /api/disks/{id}/branches`), all undeletable.

## 4. Sandboxes

[ran, `h-sandbox-s1.json` … `s4.json`; docs https://docs.archil.com/compute/sandboxes/introduction.md,
https://docs.archil.com/api-reference/sandboxes/fork-sandbox.md]. All sandboxes were 2 vCPU / 4 GiB, driven with
Archil's Python SDK 0.26.2 from this container.

| Operation | Time |
| --- | --- |
| Create (default image / python:3.12-bookworm / with a branch mounted) | 3.9 s / 2.6 s / 1.2 s |
| First exec | 1.8 to 3.3 s |
| Install IfcOpenShell once (pip, python:3.12 image) | 9.2 s. The default `node:24-bookworm` image has no pip |
| Pause (running, toolchain loaded) | 2.1 to 6.2 s |
| Resume | 0.48 to 0.74 s |
| Stop / start | 0.69 to 2.7 s / 0.82 to 1.2 s |
| Fork of a running sandbox, no mounted disk | 2.2 to 4.8 s; first exec in the fork 1.7 to 2.0 s; 3 forks at once 6.6 s |
| Fork of a stopped sandbox, no mounted disk | 1.1 s, first exec 1.6 s |
| **Fork of a stopped sandbox with a disk branch mounted** | **failed: HTTP 409 `sandbox_fork_checkpoint` "The sandbox fork checkpoint is unavailable", 3 of 3 tries** (SDK, REST without and with the sandbox's own `checkpoint`). The documented path ("stop, then fork") did not work here |
| Fork of a running sandbox with a mount | refused, as documented: "sandbox has mounted disks … stop the sandbox before forking it" |

- **A warm process survives:** a Python process started with the SDK's `run`, holding the parsed model, was alive after
  pause and resume, and alive in a fork. Processes started in the background from `exec` end with the exec, as the
  desktop docs say [docs] https://docs.archil.com/compute/sandboxes/desktops.md.
- **Warm loop in one process:** IfcOpenShell imported and the base parsed once (0.24 s), then 24 options built in sequence
  (edit, write, geometry metrics, diff) at a median **1.14 s each, 27.6 s in all**. The same 24 as parallel exec VMs
  finish in 7.7 s. So for this loop exec wins on wall clock. A sandbox earns its place for:
  - work over 5 minutes (none here: the 65 MB model took 28 s);
  - a person or a long-running service working on a model kept in memory;
  - an interactive desktop.
- **Cost:** $0.055 per vCPU-hour + $0.020 per GiB-hour [docs, same page], so 2 vCPU / 4 GiB = **$0.19 per hour** while
  running, nothing while stopped or paused. An exec at the default size is $0.00005 per call.
- **Sandboxes started and all stopped** [ran, `h-sandboxes-list.json`; none deleted]: `spike-h-cad`,
  `spike-h-fork0/1/2`, `spike-h-cad-s2`, `spike-h-s2-fork0/1/2`, `spike-h-cad-s3`, `spike-h-s4-forkst`,
  `spike-h-s4-fork2`, and the desktop `spike-h-desk-d1`. 12 in all, all `stopped`.

## 5. A person editing next to the disk (desktop sandbox)

[ran, `h-desktop-d1.json`, `h-desktop-fc.json`, `h-desktop-fc2.json`; screenshot `results/raw/h-desktop-fc-2.png`]
- Created a desktop sandbox (`desktop=True`, Ubuntu 26.04 with XFCE) in 3.0 s; `desktop.start()` took 7.0 s the first
  time and 0.4 to 3.1 s later.
- The option branch from run L3a (4 beds) was mounted read-only at `/mnt/b`.
- Blender: download.blender.org refused the download with HTTP 403.
- FreeCAD 1.0.2: the AppImage downloaded from GitHub in 3.4 s (796 MB) and extracted in 5.5 s. FreeCAD opened
  `/mnt/b/house-L3a/option/model.ifc` in the BIM workbench. The screenshot shows the document named after the IFC and
  `_IfcBuilding` in the BIM tree. Its lazy IFC mode had not drawn the geometry at 60 s, and a welcome dialog was on top.
- A second launch with a macro forcing a full import showed no FreeCAD window within 69 s. Cause unknown; not pursued.
- The desktop was stopped after each try. Not tried: sharing a viewer link.

## 6. Windows and macOS (docs only)

[docs] https://docs.archil.com/compute/ci-runners.md:
- Archil CI runners run GitHub Actions jobs on "Windows: an EC2 instance that runs only that job, on a machine Archil
  operates" (Windows Server 2025, x86_64, 4 CPU / 16 GiB) and "macOS: a macOS virtual machine on Apple silicon"
  (macOS 26, arm64, 4 CPU / 7 GiB).
- They "run on machines Archil operates, not in your workspace", from shared pools with limited capacity during the
  preview, with a 6-hour maximum per job.
- The page says nothing about mounting Archil disks on them or using them outside GitHub Actions. It mentions no
  Windows or macOS sandbox or exec.
- On what the docs say, Revit, AutoCAD, Rhino and ArchiCAD could at most run inside a GitHub Actions job on such a
  runner. Nothing was tried.

## What failed or is unknown

- **Forking a stopped sandbox with a disk mounted:** 409 `sandbox_fork_checkpoint`, 3 of 3.
- **The public IfcOpenShell image lacks numpy and pip**, so the Python API does not run there.
- **FreeCAD headless IFC import** needs PySide6.
- **download.blender.org** returns 403 to Archil VMs.
- **IfcConvert `-j 2` output is not deterministic** (`-j 1` is).
- **Prefetch warmed 0 bytes** right after the data was written; its effect after cache eviction is unknown.
- **Unknown:**
  - how long a prepared `baseImage` stays warm beyond about 20 minutes;
  - whether Archil keeps the disk-tarball path fast once its cache evicts (not testable in this window);
  - whether a branch counts as a disk for limits (Spike F's open question; 129 branches on this disk).
- **S3 reads from this container returned 403:** this container's proxy adds the key only for the control host, so the
  scripts carried files inside exec commands instead. The DO's S3 read path from Spike F is unaffected.

## Recommendation

- **Toolchain for the demo: IfcOpenShell** (Python API for edits, metrics and element diff; IfcConvert `-j 1` for GLB),
  on the real Duplex (CC BY 4.0), with the Clinic (CC BY 4.0) as the "it scales" shot.
- **Packaging:** a tarball on the disk unpacked per exec, on the default image.
- **Optional:** Blender from its public image for PNG thumbnails, in a second exec per option (3.4 s) or only for the
  accepted option.
- **build123d** is the route if the demo wants parametric solids with booleans and STEP instead of a real IFC.
- **OpenSCAD** is fastest but schematic.
- **FreeCAD** is not worth it headless.
- **The viewer is unchanged** from Spike G: GLBs of 1 to 7 MB are inside what G's page streamed (26 MB).

**Hours to a recorded demo** of "design options for a real building model on branches", on top of E, F and G:
**4.5 to 6**.

| Piece | Hours |
| --- | --- |
| Port G's seed and options routes to `ifc_job.py`, with the tarball | 1 |
| Comparison page: element diff and metrics columns from the JSON G already serves | 1.5 to 2 |
| Accept, reusing F (copy 5 files, checkpoint) | 0.5 |
| A thumbnail per option, optional | 0.5 |
| Polish and recording | 1 to 1.5 |
| Margin for an edit that looks wrong in 3D | 0.5 |

**Largest remaining risk: the edits, not the runtime.**
- Scripted edits on a Revit-exported IFC are shallow:
  - raising a storey moves its elements but does not stretch the walls below;
  - moving walls does not re-trim the walls joined to them;
  - furniture is boxes.
- An architect will see this in the 3D view.
- A convincing demo needs a few well-chosen edits that stay valid, such as storey height on a model whose walls are per
  storey, or furniture placement in spaces. Do not offer arbitrary geometry changes.
- Second risk: the toolchain tarball depends on Archil's default exec image (Python 3.10). Pin it with an image of our
  own once a registry is available.

## Branch limit exceeded

The planner set a limit of 80 branches on this disk in a message queued at 16:42 UTC. That message reached this
session only at 17:14, after the spike had finished. The disk holds **129 branches, 49 over the limit**:
- L3a and L3b: 3 + 3.
- S24a to S24d: 4 × 24 = 96. S24c and S24d re-ran the determinism check after the timestamp fix.
- C3a: 3.
- C24a: 24.

No more branches will be created.

## Spend

- `GET /api/billing/usage`: **$0.21 for the account at 17:13 UTC**, against $0.15 at the start; it was $0.17 at
  17:09 [ran, `h-billing-usage-1.json`, `h-billing-usage-2.json`].
- At 17:13 it showed 0.40 vCPU-hours and 0.80 GiB-hours of sandbox time ($0.04). Tool calls still read 3,215, the
  same as at 17:09, so calls lag behind.
- This spike's own estimate: about 420 exec calls (≈ $0.02); sandboxes about 12 to 15 minutes of 2 vCPU / 4 GiB across
  12 sandboxes (≈ $0.05); storage of about 1.6 GB of tools and models on the disk (≈ $0.01 per day if it stays active).
  **Under $0.10**, well inside the $2 budget.

"""Reading 3D files into build123d shapes: STEP, and the mesh formats STL, 3MF and glTF/GLB.

`read(path)` gives [(label, shape, colour or None)], one entry per object, in
mm, ready for `show()`. The viewer's file tabs read files with it, and so can
any other tool that shows a file.

A mesh part becomes build123d faces that carry only a triangulation (no surface,
no edges), as build123d's import_stl makes them: one face per STL or 3MF object,
one per glTF primitive. The viewer shows such faces as they are, and
bounding_box() reads the triangulation, so everything after reading treats a
mesh part like a B-rep one. The alternative, a B-rep face per triangle
(build123d's Mesher), takes minutes for a print-sized mesh and is not needed for
looking at it.

A part whose triangles close up is wrapped in a Solid, since the viewer caps
(hatches) the cut faces of solids only; a cut face of an open mesh shows the
grey back of its walls instead.

build123d is imported when a file is read, not with this module: the viewer
runs without it until a file is opened.
"""

#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

from pathlib import Path

STEP_SUFFIXES = (".step", ".stp")
MESH_SUFFIXES = (".stl", ".3mf", ".glb", ".gltf")
SUFFIXES = STEP_SUFFIXES + MESH_SUFFIXES


def read(path):
    """[(label, shape, colour or None)] of a 3D file, one entry per object, in mm.

    A STEP is one entry: its assembly as build123d imports it, with the names
    and colours it carries. A mesh file is one entry per object. Raises
    ValueError for a file this cannot read.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in STEP_SUFFIXES:
        from build123d import import_step

        shape = import_step(str(path))
        return [(shape.label or path.stem, shape, None)]
    if suffix in MESH_SUFFIXES:
        patch_mesh_tessellation()
        return _read_mesh(str(path))
    raise ValueError(f"{path.name}: not a 3D file this viewer reads ({', '.join(SUFFIXES)})")


# A mesh part becomes build123d faces that carry only a triangulation (no surface, no edges), as build123d's
# import_stl makes them: one face per STL or 3MF object, one per glTF primitive. The viewer shows such faces as
# they are, and bounding_box() reads the triangulation, so everything after reading treats a mesh part like a B-rep one. The alternative, a B-rep face per
# triangle (build123d's Mesher), takes minutes for a print-sized mesh and is not needed for a picture.
#
# A part whose triangles close up is wrapped in a Solid, since the viewer caps (hatches) the cut faces of solids
# only; a cut face of an open mesh shows the grey back of its walls instead.

def _read_mesh(path):
    """[(label, shape, color or None)] of a mesh file, one entry per object, in mm."""
    stem, suffix = Path(path).stem, Path(path).suffix.lower()
    if suffix == ".stl":
        from build123d import import_stl  # OCCT's reader: 0.3 s for 900k triangles
        parts = [(stem, import_stl(path), None)]
    else:
        parts = _read_3mf(path) if suffix == ".3mf" else _read_gltf(path)
    parts = [p for p in parts if p[1] is not None]
    if not parts:
        raise ValueError(f"{path} holds no triangles (a Draco-compressed glTF is not supported)")
    # Name unnamed objects after the file, and keep names unique: parts are selected by name
    seen, out = {}, []
    for i, (name, face, color) in enumerate(parts):
        name = name or (stem if len(parts) == 1 else f"{stem}_{i + 1}")
        seen[name] = seen.get(name, 0) + 1
        out.append((name if seen[name] == 1 else f"{name}_{seen[name]}", _as_solid_if_closed(face), color))
    return out


def _as_solid_if_closed(shape):
    """`shape` (mesh faces) as a Solid when its triangles form a closed, outward-oriented surface, else as it is.

    three-cad-viewer draws a cut's cap with the stencil buffer, counting the front and back faces behind each pixel:
    that is right for any watertight, consistently oriented mesh, B-rep or not, but the viewer only does it for
    solids. The test: with coincident vertices merged (glTF splits them at sharp edges), every directed edge
    appears once and its reverse once. The enclosed volume must be positive too: the viewer draws only the front
    of a solid's faces, so an inside-out mesh would show its far walls from the inside. It costs about 2 s per
    million triangles, once per read. The Solid is for the viewer only: it has no
    surfaces, and OCCT's booleans crash on it.
    """
    import numpy as np
    from build123d import Solid
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS_Shell, TopoDS_Solid
    vertices, triangles = [], []
    for face in shape.faces():
        loc = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face.wrapped, loc)
        if poly is None:
            return shape
        trsf = loc.Transformation()
        v = [poly.Node(i).Transformed(trsf).Coord() for i in range(1, poly.NbNodes() + 1)]
        t = np.array([poly.Triangle(i).Get() for i in range(1, poly.NbTriangles() + 1)], dtype=np.int64) - 1
        if face.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
            t = t[:, ::-1]
        triangles.append(t + sum(len(x) for x in vertices))
        vertices.append(np.array(v, dtype=float).reshape(-1, 3))
    if not triangles:
        return shape
    points, index = np.unique(np.concatenate(vertices), axis=0, return_inverse=True)
    tri = index.reshape(-1)[np.concatenate(triangles)]
    tri = tri[(tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 2] != tri[:, 0])]   # merged to slivers
    n = len(points)
    directed = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    keys = np.sort(directed[:, 0] * n + directed[:, 1])
    reverse = np.sort(directed[:, 1] * n + directed[:, 0])
    if not np.array_equal(keys, reverse) or not (np.diff(keys) != 0).all():   # sorting: 1 s less than np.unique
        return shape
    a, b, c = points[tri[:, 0]], points[tri[:, 1]], points[tri[:, 2]]
    if np.einsum("ij,ij->i", a, np.cross(b, c)).sum() <= 0:
        return shape
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for face in shape.faces():
        builder.Add(shell, face.wrapped)
    solid = TopoDS_Solid()
    builder.MakeSolid(solid)
    builder.Add(solid, shell)
    return Solid(solid)


def _mesh_face(vertices, triangles):
    """A Face holding only the triangulation of `vertices` (n x 3, mm) and `triangles` (m x 3, 0-based)."""
    from build123d import Face
    from OCP.BRep import BRep_Builder
    from OCP.gp import gp_Pnt
    from OCP.Poly import Poly_Triangle, Poly_Triangulation
    from OCP.TopoDS import TopoDS_Face
    if not len(triangles):
        return None
    # Filling node by node costs about 1 s per million triangles; OCP has no bulk setter from arrays.
    poly = Poly_Triangulation(len(vertices), len(triangles), False)
    for i, (x, y, z) in enumerate(vertices.tolist(), 1):
        poly.SetNode(i, gp_Pnt(x, y, z))
    for i, (a, b, c) in enumerate(triangles.tolist(), 1):
        poly.SetTriangle(i, Poly_Triangle(a + 1, b + 1, c + 1))
    face = TopoDS_Face()
    BRep_Builder().MakeFace(face, poly)
    return Face.cast(face)


def _read_3mf(path):
    """The build items of a 3MF, each placed by its transform, through lib3mf (a build123d dependency).

    Slicers (PrusaSlicer, Bambu Studio, OrcaSlicer) keep the object names their user sees in a config file beside
    the model; the model's own names are missing (PrusaSlicer) or generic, so the config's win. Colours are left
    out: slicer projects have none, and the palette tells the objects apart.
    """
    import re
    import zipfile

    import lib3mf
    import numpy as np
    wrapper = lib3mf.get_wrapper()
    model = wrapper.CreateModel()
    model.QueryReader("3mf").ReadFromFile(path)
    to_mm = {0: 0.001, 1: 1.0, 2: 10.0, 3: 25.4, 4: 304.8, 5: 1000.0}[int(model.GetUnit())]

    slicer_names = {}
    with zipfile.ZipFile(path) as z:
        for cfg in ("Metadata/Slic3r_PE_model.config", "Metadata/model_settings.config"):
            if cfg in z.namelist():
                text = z.read(cfg).decode("utf-8", "replace")
                for oid, body in re.findall(r'<object id="(\d+)"(.*?)</object>', text, re.DOTALL):
                    m = re.search(r'<metadata[^>]*key="name"[^>]*value="([^"]*)"', body)
                    if m:
                        slicer_names.setdefault(int(oid), m.group(1))

    def matrix(transform):
        """A 3MF transform as a 4 x 4 matrix acting on row vectors (x, y, z, 1), its own convention."""
        m = np.eye(4)
        m[:, :3] = np.array([list(row) for row in transform.Fields], dtype=float)
        return m

    def meshes(obj, placement):
        """(vertices, triangles) of every mesh in `obj`, components resolved, in build coordinates."""
        if obj.IsMeshObject():
            mesh = model.GetMeshObjectByID(obj.GetUniqueResourceID())
            pos, tri = mesh.GetVertices(), mesh.GetTriangleIndices()
            if not tri:
                return []
            # lib3mf returns a list of ctypes structs viewing one buffer: read the buffer, not 10^6 structs
            v = np.frombuffer(pos[0]._b_base_, dtype=np.float32).reshape(-1, 3).astype(float)
            t = np.frombuffer(tri[0]._b_base_, dtype=np.uint32).reshape(-1, 3)
            return [((np.c_[v, np.ones(len(v))] @ placement)[:, :3], t)]
        found = []
        if obj.IsComponentsObject():
            comps = model.GetComponentsObjectByID(obj.GetUniqueResourceID())
            for i in range(comps.GetComponentCount()):
                comp = comps.GetComponent(i)
                found += meshes(comp.GetObjectResource(), matrix(comp.GetTransform()) @ placement)
        return found

    parts = []
    items = model.GetBuildItems()
    while items.MoveNext():
        item = items.GetCurrent()
        obj = item.GetObjectResource()
        found = meshes(obj, matrix(item.GetObjectTransform()) @ np.diag([to_mm, to_mm, to_mm, 1.0]))
        # one part per object: its meshes (volumes) merged into one triangulation
        vertices = np.concatenate([v for v, _ in found]) if found else np.zeros((0, 3))
        offsets = np.cumsum([0] + [len(v) for v, _ in found[:-1]])
        triangles = (np.concatenate([t.astype(np.int64) + o for (_, t), o in zip(found, offsets)])
                     if found else np.zeros((0, 3), dtype=np.int64))
        name = slicer_names.get(obj.GetModelResourceID()) or obj.GetName()
        parts.append((name, _mesh_face(vertices, triangles), None))
    return parts


def _read_gltf(path):
    """The leaf nodes of a glTF/GLB with their names and colours, through OCCT's reader.

    glTF is Y-up in metres; the reader converts to Z-up mm, which gives build123d's GLBs back in the CAD frame.
    """
    from build123d import Shape
    from OCP.BRep import BRep_Tool
    from OCP.Message import Message_ProgressRange
    from OCP.Quantity import Quantity_TOC_sRGB
    from OCP.RWGltf import RWGltf_CafReader
    from OCP.RWMesh import RWMesh_CoordinateSystem_Zup
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_DocumentTool
    from OCP.XCAFPrs import (
        XCAFPrs_DocumentExplorer,
        XCAFPrs_DocumentExplorerFlags_OnlyLeafNodes,
    )
    doc = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    reader = RWGltf_CafReader()
    reader.SetSystemLengthUnit(0.001)
    reader.SetSystemCoordinateSystem(RWMesh_CoordinateSystem_Zup)
    reader.SetDocument(doc)
    if not reader.Perform(path, Message_ProgressRange()):
        raise ValueError(f"OCCT could not read {path}")
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    materials = XCAFDoc_DocumentTool.VisMaterialTool_s(doc.Main())

    def name(label):
        attr = TDataStd_Name()
        return attr.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), attr) else ""

    parts = []
    nodes = XCAFPrs_DocumentExplorer(doc, XCAFPrs_DocumentExplorerFlags_OnlyLeafNodes)
    while nodes.More():
        node = nodes.Current()
        shape = shapes.GetShape_s(node.RefLabel)
        faces = Shape.cast(shape).faces()
        # The colour is a material on the faces (one per glTF primitive); the first face's stands for the part
        material = materials.GetShapeMaterial(faces[0].wrapped) if faces else None
        color = None
        if material is not None:
            rgba = material.BaseColor()
            color = (*rgba.GetRGB().Values(Quantity_TOC_sRGB), rgba.Alpha())
        tris = [t for t in (BRep_Tool.Triangulation_s(f.wrapped, TopLoc_Location()) for f in faces) if t]
        for t in tris:
            # ocp_tessellate takes UV nodes for a sign of a surface to evaluate normals on, and crashes the
            # process on a face that has none
            t.RemoveUVNodes()
        # No triangles: data OCCT can't decode (Draco compression); the faces exist but stay empty
        empty = not any(t.NbTriangles() for t in tris)
        part = None if empty else Shape.cast(shape.Located(node.Location))
        parts.append((name(node.Label) or name(node.RefLabel), part, color))
        nodes.Next()
    return parts


_mesh_patch = []


def patch_mesh_tessellation():
    """Make ocp_tessellate fast for faces without a surface, i.e. meshes.

    ocp_tessellate computes the normals of such a face in a Python loop per triangle (15 s for 900k triangles)
    and, finding no edges, outlines every triangle (2 s and ~65 MB more to send; the viewer draws none of it).
    Vectorised normals give the same result in a fraction of a second; a mesh part gets no edges.
    TODO: offer the vectorised normals to ocp_tessellate upstream, then drop this patch.
    """
    if _mesh_patch:
        return
    import numpy as np
    from ocp_tessellate.tessellator import Tessellator

    def compute_missing_normals(self):
        vertices = np.asarray(self.vertices, dtype=float).reshape(-1, 3)
        triangles = np.asarray(self.triangles, dtype=np.int64).reshape(-1, 3)
        normals = np.asarray(self.normals, dtype=np.float32).reshape(-1, 3)
        for v_offset, v_count, t_offset, t_count in self.faces_without_normals:
            tri = triangles[t_offset:t_offset + t_count]
            c = vertices[tri]
            n = np.cross(c[:, 2] - c[:, 1], c[:, 0] - c[:, 1])     # area-weighted, as the loop it replaces
            idx = (tri - v_offset).ravel()
            summed = np.stack([np.bincount(idx, np.repeat(n[:, k], 3), v_count) for k in range(3)], axis=1)
            length = np.linalg.norm(summed, axis=1, keepdims=True)
            normals[v_offset:v_offset + v_count] = summed / np.where(length > 0, length, 1)
        return normals.ravel()

    Tessellator._compute_missing_normals = compute_missing_normals
    Tessellator._compute_missing_edges = lambda self: None
    _mesh_patch.append(True)


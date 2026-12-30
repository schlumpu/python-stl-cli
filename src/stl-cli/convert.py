import base64
import gzip
import json
import re
import struct
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import trimesh
from lxml import etree

from logger import logger

_MODEL_REL = b"3dmanufacturing/2013/01/3dmodel"
_CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_UNIT_TO_MM = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}


def is_3mf(path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            rels = archive.read("_rels/.rels")
    except (zipfile.BadZipFile, KeyError, OSError):
        return False
    return _MODEL_REL in rels


def convert_3mf(infilename, outfilename, verbose: bool = False) -> bool:
    infilename = Path(infilename)
    outfilename = Path(outfilename)
    try:
        if verbose:
            logger.info("convert_3mf", infilename=str(infilename), outfilename=str(outfilename))
        if not is_3mf(infilename):
            raise ValueError(f"not a 3mf file: {infilename}")

        mesh = _load_mesh(infilename)
        if mesh is None or mesh.is_empty or len(mesh.faces) == 0:
            raise ValueError("no mesh geometry in 3mf")

        scale = _unit_scale_to_mm(infilename)
        if scale != 1.0:
            mesh.apply_scale(scale)

        outfilename.parent.mkdir(parents=True, exist_ok=True)
        mesh.export(str(outfilename), file_type="stl")
        if verbose:
            logger.info("convert_3mf_done", faces=int(len(mesh.faces)), outfilename=str(outfilename))
        return True
    except Exception:
        logger.exception("convert_3mf_failed")
        if outfilename.exists():
            outfilename.unlink()
        return False


def convert_ags(infilename, outfilename, verbose: bool = False) -> bool:
    infilename = Path(infilename)
    outfilename = Path(outfilename)
    try:
        if verbose:
            logger.info("convert_ags", infilename=str(infilename), outfilename=str(outfilename))

        document = json.loads(infilename.read_bytes().decode("utf-8-sig"))
        _warn_ags_features(infilename, document)
        vertices, faces = _read_ags_mesh(document)
        # Runebrace stores the mesh Y-up; rotate to Z-up to match the STL exports.
        vertices = np.column_stack((vertices[:, 0], -vertices[:, 2], vertices[:, 1]))

        mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
        if mesh.is_empty or len(mesh.faces) == 0:
            raise ValueError("no mesh geometry in ags")

        outfilename.parent.mkdir(parents=True, exist_ok=True)
        mesh.export(str(outfilename), file_type="stl")
        if verbose:
            logger.info("convert_ags_done", faces=int(len(mesh.faces)), outfilename=str(outfilename))
        return True
    except Exception:
        logger.exception("convert_ags_failed")
        if outfilename.exists():
            outfilename.unlink()
        return False


def _warn_ags_features(path: Path, document: dict) -> None:
    version = document.get("Version")
    if version != "1.7":
        logger.warning("ags_untested_version", path=str(path), version=version)
    if document.get("IsHollowed") or document.get("IsProceduralHollow") or document.get("Holes"):
        logger.warning("ags_hollowed_or_drilled", path=str(path))
    scales = (document.get("ModelScalePercent", 100), document.get("MasterScalePercent", 100))
    if any(scale != 100 for scale in scales):
        logger.warning("ags_scaled_model", path=str(path), scales=scales)


def _read_ags_mesh(document: dict):
    """Decode the mesh stored apart from the supports.

    Layout, little-endian: uint32 vertex count, float32 xyz per vertex,
    uint32 index count, uint32 per index, uint32 normal count, float32 xyz per normal.
    """
    payload = document.get("ModifiedMeshDataBase64Gz")
    if not payload:
        raise ValueError("ags file has no mesh data")
    data = gzip.decompress(base64.b64decode(payload))

    offset = 0

    def read_count():
        nonlocal offset
        if offset + 4 > len(data):
            raise ValueError("ags mesh data is truncated")
        count = struct.unpack_from("<I", data, offset)[0]
        offset += 4
        return count

    def read_block(size):
        nonlocal offset
        if offset + size > len(data):
            raise ValueError("ags mesh data is truncated")
        block = data[offset:offset + size]
        offset += size
        return block

    vertex_count = read_count()
    vertices = np.frombuffer(read_block(vertex_count * 12), dtype="<f4").reshape(-1, 3)
    index_count = read_count()
    if index_count % 3:
        raise ValueError("ags index count is not a multiple of 3")
    faces = np.frombuffer(read_block(index_count * 4), dtype="<u4").reshape(-1, 3)
    normal_count = read_count()
    read_block(normal_count * 12)
    if offset != len(data):
        raise ValueError("ags mesh data has unexpected trailing bytes")
    if vertex_count == 0 or index_count == 0:
        raise ValueError("no mesh geometry in ags")
    if int(faces.max()) >= vertex_count:
        raise ValueError("ags mesh index is out of range")
    if not np.isfinite(vertices).all():
        raise ValueError("ags mesh has a non-finite coordinate")
    return vertices.astype(np.float64), faces.astype(np.int64)


def _load_mesh(path: Path) -> trimesh.Trimesh:
    roles = _bambu_part_roles(path)
    _warn_prusa_volumes(path)

    if roles and any(subtype != "normal_part" for subtype in roles.values()):
        return _load_with_roles(path, roles)

    loaded = trimesh.load(str(path), file_type="3mf", force="mesh")
    if isinstance(loaded, trimesh.Scene):
        loaded = loaded.to_geometry()
    return loaded


def _load_with_roles(path: Path, roles: dict) -> trimesh.Trimesh:
    scene = trimesh.load_scene(str(path))
    parents = _part_parents(path)
    grouped = defaultdict(lambda: {"normal": [], "negative": []})

    for node in scene.graph.nodes_geometry:
        transform, geom_name = scene.graph[node]
        part_id = _part_id(geom_name, node, roles)
        subtype = roles.get(part_id, "normal_part")
        if subtype not in ("normal_part", "negative_part"):
            logger.info("skip_3mf_part", part_id=part_id, subtype=subtype)
            continue
        mesh = scene.geometry[geom_name].copy()
        mesh.apply_transform(transform)
        parent = parents.get(part_id, part_id)
        if subtype == "negative_part":
            grouped[parent]["negative"].append(mesh)
        else:
            grouped[parent]["normal"].append(mesh)

    results = []
    for parent, parts in grouped.items():
        if not parts["normal"]:
            continue
        solid = _combine(parts["normal"])
        if parts["negative"]:
            solid = trimesh.boolean.difference(
                [solid, *parts["negative"]],
                engine="manifold",
            )
            if solid is None or solid.is_empty:
                raise ValueError(f"boolean difference failed for object {parent}")
        results.append(solid)

    if not results:
        raise ValueError("no mesh geometry in 3mf")
    if len(results) == 1:
        return results[0]
    return trimesh.util.concatenate(results)


def _combine(meshes):
    if len(meshes) == 1:
        return meshes[0]
    try:
        combined = trimesh.boolean.union(meshes, engine="manifold")
        if combined is not None and not combined.is_empty:
            return combined
    except Exception:
        logger.info("union_failed_concatenating", count=len(meshes))
    return trimesh.util.concatenate(meshes)


def _part_id(geom_name, node, roles: dict) -> str:
    for candidate in (str(geom_name), str(node)):
        if candidate in roles:
            return candidate
        base = candidate.split("#", 1)[0]
        if base in roles:
            return base
    return str(geom_name)


def _bambu_part_roles(path: Path) -> dict:
    roles = {}
    with zipfile.ZipFile(path) as archive:
        config_name = _find_member(archive, "metadata/model_settings.config")
        if not config_name:
            return roles
        root = etree.fromstring(archive.read(config_name))
    for part in root.findall(".//part"):
        part_id = part.get("id")
        subtype = part.get("subtype")
        if part_id and subtype:
            roles[part_id] = subtype
    return roles


def _part_parents(path: Path) -> dict:
    parents = {}
    with zipfile.ZipFile(path) as archive:
        model_name = _root_model_name(archive)
        root = etree.fromstring(archive.read(model_name))
    ns = {"m": _CORE_NS}
    for obj in root.find("m:resources", ns):
        if etree.QName(obj).localname != "object":
            continue
        object_id = obj.get("id")
        components = obj.find("m:components", ns)
        if components is None:
            parents[object_id] = object_id
            continue
        for component in components:
            part_id = component.get("objectid")
            if part_id:
                parents[part_id] = object_id
    return parents


def _warn_prusa_volumes(path: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        config_name = _find_member(archive, "metadata/slic3r_pe_model.config")
        if not config_name:
            return
        text = archive.read(config_name).decode("utf-8", "replace")
    others = [
        value
        for value in ("NegativeVolume", "Modifier", "SupportBlocker", "SupportEnforcer")
        if value in text
    ]
    if others:
        logger.warning(
            "prusa_special_volumes_not_applied",
            path=str(path),
            volumes=others,
        )


def _unit_scale_to_mm(path: Path) -> float:
    with zipfile.ZipFile(path) as archive:
        model_name = _root_model_name(archive)
        _event, root = next(
            etree.iterparse(archive.open(model_name), events=("start",), tag="{*}model")
        )
    unit = (root.get("unit") or "millimeter").strip().lower()
    if unit not in _UNIT_TO_MM:
        raise ValueError(f"unsupported 3mf unit: {unit}")
    return _UNIT_TO_MM[unit]


def _root_model_name(archive: zipfile.ZipFile) -> str:
    rels = etree.fromstring(archive.read("_rels/.rels"))
    for rel in rels:
        target = rel.get("Target")
        rel_type = rel.get("Type", "")
        if target and "3dmodel" in rel_type:
            return target.lstrip("/")
    fallback = _find_member(archive, "3d/3dmodel.model")
    if not fallback:
        raise ValueError("3mf has no model part")
    return fallback


def _find_member(archive: zipfile.ZipFile, lowercase_name: str):
    for name in archive.namelist():
        if name.replace("\\", "/").lower() == lowercase_name:
            return name
    return None


# suffix -> converter(infilename, outfilename, verbose=False) -> bool
CONVERTERS = {
    ".3mf": convert_3mf,
    ".ags": convert_ags,
}


def stl_path(path):
    """Where a converted file's STL goes."""
    path = Path(path)
    stem = path.stem
    if path.suffix.lower() == ".ags":
        stem = re.sub(r"\s*\(supported\)", "", stem, flags=re.IGNORECASE)
    return path.with_name(f"{stem}.stl")

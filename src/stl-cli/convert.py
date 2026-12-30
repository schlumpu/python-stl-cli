import zipfile
from collections import defaultdict
from pathlib import Path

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
}

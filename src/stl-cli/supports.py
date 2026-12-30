from pathlib import Path

import numpy as np
import trimesh

from logger import logger

_MIN_TRIANGLE_SHARE = 0.5
_LARGE_SHELL_FACES = 256


def remove_supports(infilename, outfilename, verbose: bool = False) -> bool:
    infilename = Path(infilename)
    outfilename = Path(outfilename)
    try:
        if verbose:
            logger.info("remove_supports", infilename=str(infilename), outfilename=str(outfilename))

        vertices, faces, dropped = _load_triangles(infilename)
        if len(faces) == 0:
            raise ValueError("no valid triangles")

        labels = _connected_labels(len(vertices), faces)
        face_labels = labels[faces[:, 0]]
        shell_count = int(labels.max()) + 1
        counts = np.bincount(face_labels, minlength=shell_count)
        kept = int(np.argmax(counts))
        kept_faces = faces[face_labels == kept]

        if shell_count == 1:
            _write_stl(vertices, kept_faces, outfilename, drop_to_zero=False)
            if verbose:
                logger.info(
                    "remove_supports_single_shell",
                    faces=int(len(kept_faces)),
                    dropped_nan=dropped,
                )
            return True

        kept_share = counts[kept] / len(faces)
        if kept_share < _MIN_TRIANGLE_SHARE:
            logger.warning(
                "remove_supports_skipped",
                reason="largest shell is less than half the triangles",
                share=round(float(kept_share), 3),
                path=str(infilename),
            )
            return False

        if not _is_closed(kept_faces):
            logger.warning(
                "remove_supports_skipped",
                reason="largest shell is not closed",
                path=str(infilename),
            )
            return False

        file_zmin = float(vertices[:, 2].min())
        kept_zmin = float(vertices[kept_faces.reshape(-1), 2].min())
        if kept_zmin <= file_zmin:
            logger.warning(
                "remove_supports_skipped",
                reason="largest shell does not sit above the raft",
                kept_zmin=round(kept_zmin, 3),
                file_zmin=round(file_zmin, 3),
                path=str(infilename),
            )
            return False

        _write_stl(vertices, kept_faces, outfilename, drop_to_zero=True)
        removed_shells = shell_count - 1
        removed_faces = int(len(faces) - len(kept_faces))
        if verbose:
            logger.info(
                "remove_supports_done",
                path=str(infilename),
                removed_shells=removed_shells,
                removed_faces=removed_faces,
                kept_faces=int(len(kept_faces)),
                dropped_nan=dropped,
            )
            _log_removed_shells(vertices, faces, labels, face_labels, counts, kept, kept_zmin)
        return True
    except Exception:
        logger.exception("remove_supports_failed", path=str(infilename))
        if outfilename.exists():
            outfilename.unlink()
        return False


def _load_triangles(path: Path):
    mesh = trimesh.load(str(path), force="mesh", process=False)
    if isinstance(mesh, trimesh.Scene):
        mesh = mesh.to_geometry()
    triangles = np.asarray(mesh.triangles, dtype=np.float64)
    if triangles.size == 0:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), 0

    valid = np.isfinite(triangles).all(axis=(1, 2))
    dropped = int((~valid).sum())
    triangles = triangles[valid]
    if len(triangles) == 0:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), dropped

    # STL stores float32; merge identical vertices on that precision.
    flat = np.ascontiguousarray(triangles.reshape(-1, 3), dtype=np.float32)
    keys = flat.view("V12").ravel()
    _, first, inverse = np.unique(keys, return_index=True, return_inverse=True)
    vertices = flat[first].astype(np.float64)
    faces = inverse.reshape(-1, 3).astype(np.int64)
    return vertices, faces, dropped


def _connected_labels(vertex_count, faces):
    parent = np.arange(vertex_count)
    left = np.concatenate((faces[:, 0], faces[:, 1]))
    right = np.concatenate((faces[:, 1], faces[:, 2]))
    while True:
        parent_left, parent_right = parent[left], parent[right]
        differ = parent_left != parent_right
        if not differ.any():
            break
        left, right = left[differ], right[differ]
        parent_left, parent_right = parent_left[differ], parent_right[differ]
        np.minimum.at(
            parent,
            np.maximum(parent_left, parent_right),
            np.minimum(parent_left, parent_right),
        )
        while True:
            compressed = parent[parent]
            if np.array_equal(compressed, parent):
                break
            parent = compressed
    _, labels = np.unique(parent, return_inverse=True)
    return labels


def _is_closed(faces) -> bool:
    edges = np.sort(
        np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]])),
        axis=1,
    )
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return bool(np.all(counts == 2))


def _write_stl(vertices, faces, outfilename: Path, drop_to_zero: bool):
    used = np.unique(faces.reshape(-1))
    remap = np.empty(len(vertices), dtype=np.int64)
    remap[used] = np.arange(len(used))
    kept_vertices = vertices[used].copy()
    if drop_to_zero:
        kept_vertices[:, 2] -= kept_vertices[:, 2].min()
    mesh = trimesh.Trimesh(vertices=kept_vertices, faces=remap[faces], process=False)
    outfilename.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(str(outfilename), file_type="stl")


def _log_removed_shells(vertices, faces, labels, face_labels, counts, kept, kept_zmin):
    shell_count = len(counts)
    zmin = np.full(shell_count, np.inf)
    np.minimum.at(zmin, labels, vertices[:, 2])
    for index in np.argsort(-counts):
        if index == kept:
            continue
        if counts[index] <= _LARGE_SHELL_FACES:
            continue
        if zmin[index] < kept_zmin:
            continue
        shell_vertices = vertices[faces[face_labels == index].reshape(-1)]
        size = shell_vertices.max(axis=0) - shell_vertices.min(axis=0)
        logger.info(
            "remove_supports_removed_shell",
            faces=int(counts[index]),
            size=[round(float(value), 2) for value in size],
            zmin=round(float(zmin[index]), 2),
        )

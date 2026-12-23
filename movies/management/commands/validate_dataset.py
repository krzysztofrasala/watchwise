"""Verify the reviewed catalog snapshot before releasing it."""
import hashlib
import json

import numpy as np
import pandas as pd
from django.core.management.base import BaseCommand, CommandError

from movies import services


def validate_arrays(ids, neighbors, vectors, dense):
    count = len(ids)
    if not count or not ids.is_unique or ids.isna().any():
        raise CommandError("Missing or duplicate movie IDs")
    indices, scores = neighbors["indices"], neighbors["scores"]
    if (indices.ndim != 2 or indices.shape != scores.shape
            or indices.shape[0] != count or not indices.shape[1]):
        raise CommandError("Invalid neighbor matrix dimensions")
    if np.any(indices < 0) or np.any(indices >= count):
        raise CommandError("Neighbor index outside catalog")
    if not np.isfinite(scores).all() or np.any(np.diff(scores, axis=1) > 0):
        raise CommandError("Invalid neighbor scores")
    if np.any(np.diff(np.sort(indices, axis=1), axis=1) == 0):
        raise CommandError("Duplicate neighbors")
    if vectors is None or vectors.ndim != 2 or vectors.shape[0] != count:
        raise CommandError("Missing or misaligned vectors")
    values = vectors if dense else vectors.data
    norms = np.linalg.norm(vectors, axis=1) if dense else vectors.multiply(vectors).sum(axis=1)
    if not np.isfinite(values).all() or np.any(norms == 0):
        raise CommandError("Empty or non-finite movie vectors")


class Command(BaseCommand):
    help = "Check catalog file hashes, ordered IDs, neighbors and movie vectors."

    def handle(self, *args, **options):
        manifest = json.loads((services.DATA_DIR / "manifest.json").read_text())
        for path in (services.MOVIE_DICT_FILE, services.MOVIES_CSV_FILE,
                     services.NEIGHBORS_FILE, services.VECTORS_FILE):
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"][path.name]:
                raise CommandError(f"Missing or changed dataset file: {path.name}")

        movies, neighbors = services.load_dataset()
        ids = movies["movie_id"]
        csv_ids = pd.read_csv(services.MOVIES_CSV_FILE, usecols=["id"])["id"]
        if not csv_ids.is_unique or set(csv_ids) != set(ids):
            raise CommandError("CSV movie IDs do not match the catalog")
        ordered = ",".join(map(str, ids)).encode("ascii")
        if hashlib.sha256(ordered).hexdigest() != manifest["ordered_ids_sha256"]:
            raise CommandError("Movie ID order differs from reviewed snapshot")
        _, vectors, dense = services.load_dataset_with_vectors()
        validate_arrays(ids, neighbors, vectors, dense)
        self.stdout.write(self.style.SUCCESS(f"Validated {len(ids)} movies"))

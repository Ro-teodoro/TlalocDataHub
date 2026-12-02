"""Estudios hidrológicos: capas del usuario y resultados persistidos en disco."""
import json
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from ..geo.layers import LayerError, describe_layer, layer_kind

LAYER_ROLES = {
    "dem": "Modelo digital de elevación (GeoTIFF)",
    "uso_suelo": "Uso de suelo y vegetación (vectorial)",
    "suelo": "Edafología / grupo hidrológico (vectorial)",
    "limite": "Límite de cuenca propio (vectorial)",
    "otra": "Otra capa",
}
RASTER_ROLES = {"dem"}
STUDY_ID = re.compile(r"^[0-9a-f]{8}$")
MAX_NAME = 120


class StudyError(ValueError):
    pass


class StudyStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, study_id):
        if not STUDY_ID.match(study_id or ""):
            raise StudyError("Identificador de estudio inválido")
        return self.root / study_id

    def _file(self, study_id):
        return self._dir(study_id) / "study.json"

    def create(self, name, station=None):
        name = (name or "").strip()
        if not name:
            raise StudyError("El estudio requiere un nombre")
        study_id = uuid.uuid4().hex[:8]
        (self._dir(study_id) / "layers").mkdir(parents=True)
        study = {
            "id": study_id,
            "nombre": name[:MAX_NAME],
            "estacion": station,
            "creado": datetime.now().isoformat(timespec="seconds"),
            "capas": {},
            "resultados": {},
        }
        self.save(study)
        return study

    def save(self, study):
        path = self._file(study["id"])
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(study, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(path)

    def get(self, study_id):
        path = self._file(study_id)
        if not path.exists():
            raise KeyError(study_id)
        return json.loads(path.read_text(encoding="utf-8"))

    def list(self):
        studies = []
        for folder in sorted(self.root.iterdir()):
            file = folder / "study.json"
            if STUDY_ID.match(folder.name) and file.exists():
                study = json.loads(file.read_text(encoding="utf-8"))
                studies.append({k: study.get(k) for k in ("id", "nombre", "estacion", "creado")}
                               | {"capas": list(study.get("capas", {})),
                                  "resultados": list(study.get("resultados", {}))})
        return sorted(studies, key=lambda s: s["creado"] or "", reverse=True)

    def delete(self, study_id):
        folder = self._dir(study_id)
        if not folder.exists():
            raise KeyError(study_id)
        shutil.rmtree(folder)

    def set_result(self, study_id, key, value):
        study = self.get(study_id)
        study["resultados"][key] = value
        self.save(study)
        return study

    def layer_path(self, study_id, role):
        study = self.get(study_id)
        layer = study["capas"].get(role)
        if not layer:
            raise KeyError(role)
        return self._dir(study_id) / "layers" / layer["archivo"]

    def work_dir(self, study_id):
        folder = self._dir(study_id) / "work"
        folder.mkdir(exist_ok=True)
        return folder

    def add_layer(self, study_id, role, filename, stream):
        if role not in LAYER_ROLES:
            raise StudyError(f"Rol de capa inválido: {role}")
        study = self.get(study_id)
        suffix = Path(filename or "").suffix.lower()
        kind = layer_kind(f"x{suffix}")
        if (role in RASTER_ROLES) != (kind == "raster"):
            expected = "ráster (.tif)" if role in RASTER_ROLES else "vectorial"
            raise StudyError(f"La capa '{role}' debe ser {expected}")
        stored_name = f"{role}{suffix}"
        destination = self._dir(study_id) / "layers" / stored_name
        # Reemplaza una capa previa del mismo rol, aunque tuviera otra extensión
        previous = study["capas"].get(role)
        if previous:
            (self._dir(study_id) / "layers" / previous["archivo"]).unlink(missing_ok=True)
        with open(destination, "wb") as out:
            shutil.copyfileobj(stream, out)
        try:
            info = describe_layer(destination)
        except LayerError:
            destination.unlink(missing_ok=True)
            raise
        study["capas"][role] = {
            "archivo": stored_name,
            "original": Path(filename).name,
            "cargada": datetime.now().isoformat(timespec="seconds"),
            **info,
        }
        # Resultados derivados de la capa anterior dejan de ser válidos
        if role == "dem":
            for stale in ("cuenca", "cn", "areal"):
                study["resultados"].pop(stale, None)
        self.save(study)
        return study["capas"][role]

    def remove_layer(self, study_id, role):
        study = self.get(study_id)
        layer = study["capas"].pop(role, None)
        if not layer:
            raise KeyError(role)
        (self._dir(study_id) / "layers" / layer["archivo"]).unlink(missing_ok=True)
        self.save(study)

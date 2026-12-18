"""Complete vector areas live on this device. Existing raster cache is preserved."""
import json
import os
import uuid
from collections import OrderedDict
from tile_manager import TileManager
from api_client import ApiError


class LocalTileManager(TileManager):
    def load_offline_tilesets(self):
        self.areas_dir = self.data_dir / "offline_areas"
        self.areas_dir.mkdir(parents=True, exist_ok=True)
        self.packages = {}
        self._vector_cache = OrderedDict()
        self.offline_tilesets = {}
        for path in sorted(self.areas_dir.glob("*.json"), key=lambda p: p.stat().st_mtime):
            try:
                area = json.loads(path.read_text(encoding="utf-8"))
                self.packages[path.stem] = {**{k:v for k,v in area.items() if k != 'tiles'}, 'tiles': list(area['tiles'])}
                self.offline_tilesets[area["name"]] = {"bounds": area["bounds"], "min_zoom": 0, "max_zoom": area["maxZoom"], "id": path.stem}
            except (OSError, ValueError, KeyError) as exc:
                raise ApiError(f"Не удалось прочитать скачанную карту: {path.name}") from exc

    def get_vector_tile(self, key):
        for area_id, area in reversed(list(self.packages.items())):
            if key in area["tiles"]:
                if area_id not in self._vector_cache:
                    self._vector_cache[area_id] = json.loads((self.areas_dir / (area_id + '.json')).read_text(encoding='utf-8'))['tiles']
                    while len(self._vector_cache)>2:
                        self._vector_cache.popitem(last=False)
                self._vector_cache.move_to_end(area_id)
                return self._vector_cache[area_id][key]
        return ""

    def download_area(self, bounds, zoom_levels, name, progress_callback=None, thread=None):
        if name in self.offline_tilesets:
            raise ApiError("Область с таким названием уже есть. Укажите другое название.")
        if progress_callback:
            progress_callback.emit(0, 1)
        area = self.api.request("POST", "/offline/package", payload={"bounds": list(bounds), "max_zoom": 14}, timeout=(4, 180))
        if thread and not thread._is_running:
            return 0
        area["name"] = name
        path = self.areas_dir / (str(uuid.uuid4()) + ".json")
        temp = path.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8") as output:
            json.dump(area, output, ensure_ascii=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, path)
        self.load_offline_tilesets()
        if progress_callback:
            progress_callback.emit(1, 1)
        return len(area["tiles"])

    def get_stats(self):
        return {"total_tiles": sum(len(a["tiles"]) for a in self.packages.values()), "tilesets": self.offline_tilesets,
                "total_size_mb": round(sum(a["bytes"] for a in self.packages.values()) / 1048576, 1)}

    def remove_tileset(self, name):
        area_id = self.offline_tilesets[name]["id"]
        count = len(self.packages[area_id]["tiles"])
        (self.areas_dir / (area_id + ".json")).unlink()
        self.load_offline_tilesets()
        return count, 1

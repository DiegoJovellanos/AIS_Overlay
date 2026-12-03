"""
Sincronización AIS HUD <-> Supabase (solo librería estándar, sin pip).

Reparto de campos:
  - El overlay manda sobre la posición: lat, lon, heading_rad, last_seen, lost.
  - El panel remoto (y el editor local) mandan sobre los metadatos:
    name, organismo, estado, mmsi, ship_type, ubicacion, notes, color, deleted.

Cada ciclo: registrar barcos nuevos -> subir ediciones locales -> bajar
ediciones remotas -> subir posiciones que cambiaron -> borrar en remoto lo
que ya no existe en local.
"""
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

META_FIELDS = (
    "name", "organismo", "estado", "mmsi", "ship_type", "ubicacion", "notes", "color"
)


class SupabaseSync(threading.Thread):
    def __init__(self, overlay, cfg):
        super().__init__(daemon=True)
        self.ov = overlay
        self.base = cfg["url"].rstrip("/") + "/rest/v1/ships"
        self.key = cfg["key"]
        self.interval = float(cfg.get("interval_s", 2))
        self._halt = threading.Event()
        self.pushed = {}          # id -> último estado de posición enviado
        self._last_err = None
        with self.ov.lock:
            self.known = {sid for sid, d in self.ov.ships.items() if d.get("synced")}

    # ── HTTP ────────────────────────────────────────────
    def _req(self, method, query="", body=None, prefer=None):
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        if self.key.startswith("eyJ"):       # clave legacy (JWT) -> también como Bearer
            headers["Authorization"] = "Bearer " + self.key
        if prefer:
            headers["Prefer"] = prefer
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + query, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    # ── Utilidades ──────────────────────────────────────
    @staticmethod
    def _snapshot(ov):
        with ov.lock:
            return {sid: dict(d) for sid, d in ov.ships.items()}

    @staticmethod
    def _pos_state(d):
        return (round(d.get("lat", 0.0), 6), round(d.get("lon", 0.0), 6),
                round(d.get("heading_rad", 0.0), 3), bool(d.get("lost", False)))

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    def _pos_row(self, sid, d):
        lat, lon, hd, lost = self._pos_state(d)
        return {"id": sid, "lat": lat, "lon": lon, "heading_rad": hd,
                "last_seen": self._now(), "lost": lost}

    # ── Ciclo ───────────────────────────────────────────
    def _cycle(self):
        ov = self.ov
        ships = self._snapshot(ov)

        # 1) Registrar barcos nuevos (con metadatos y posición)
        new = [sid for sid, d in ships.items() if not d.get("synced")]
        if new:
            rows = []
            for sid in new:
                row = self._pos_row(sid, ships[sid])
                for f in META_FIELDS:
                    row[f] = ships[sid].get(f) or ("" if f != "color" else None)
                rows.append(row)
            self._req("POST", "?on_conflict=id", rows, "resolution=ignore-duplicates,return=minimal")
            with ov.lock:
                for sid in new:
                    if sid in ov.ships:
                        ov.ships[sid]["synced"] = True
                        ov.ships[sid]["meta_dirty"] = False
            self.known.update(new)
            for sid in new:
                self.pushed[sid] = self._pos_state(ships[sid])

        # 2) Subir ediciones locales de metadatos
        for sid, d in ships.items():
            if sid in new or not d.get("synced") or not d.get("meta_dirty"):
                continue
            meta = {f: d.get(f) for f in META_FIELDS}
            self._req("PATCH", "?id=eq." + urllib.parse.quote(sid), meta, "return=minimal")
            with ov.lock:
                cur = ov.ships.get(sid)
                if cur is not None and all(cur.get(f) == meta[f] for f in META_FIELDS):
                    cur["meta_dirty"] = False

        # 3) Bajar ediciones remotas (solo filas cuyo meta_seq es nuevo)
        last = int(ov.config.get("sync_last_seq", 0))
        rows = self._req(
            "GET",
            "?select=id,name,organismo,estado,mmsi,ship_type,ubicacion,notes,color,lat,lon,heading_rad,last_seen,lost,deleted,meta_seq"
            f"&meta_seq=gt.{last}&order=meta_seq.asc") or []
        if rows:
            with ov.lock:
                for r in rows:
                    d = ov.ships.get(r["id"])
                    if d is not None and not d.get("meta_dirty"):
                        if r.get("deleted"):
                            del ov.ships[r["id"]]      # el paso 5 limpia la fila remota
                        else:
                            for f in META_FIELDS:
                                if r.get(f) is not None:
                                    d[f] = r[f]
                    last = max(last, int(r["meta_seq"]))
                ov.config["sync_last_seq"] = last
            ov._save_config()

        # 4) Subir posiciones (solo las que cambiaron)
        ships = self._snapshot(ov)
        pos_rows = []
        for sid, d in ships.items():
            if not d.get("synced"):
                continue
            st = self._pos_state(d)
            if self.pushed.get(sid) != st:
                pos_rows.append(self._pos_row(sid, d))
        if pos_rows:
            self._req("POST", "?on_conflict=id", pos_rows, "resolution=merge-duplicates,return=minimal")
            for r in pos_rows:
                self.pushed[r["id"]] = self._pos_state(ships[r["id"]])

        # 5) Borrar en remoto lo que ya no existe en local
        gone = [sid for sid in self.known if sid not in ships]
        if gone:
            ids = urllib.parse.quote(",".join(gone), safe=",")
            self._req("DELETE", f"?id=in.({ids})")
            self.known.difference_update(gone)
            for sid in gone:
                self.pushed.pop(sid, None)

    # ── Hilo ────────────────────────────────────────────
    def run(self):
        while not self._halt.is_set():
            try:
                self._cycle()
                if self._last_err:
                    print("[sync] conexión recuperada")
                    self._last_err = None
            except urllib.error.HTTPError as e:
                self._report(f"HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:200]}")
            except Exception as e:
                self._report(str(e))
            self._halt.wait(self.interval)

    def _report(self, msg):
        if msg != self._last_err:      # no inundar la consola cada ciclo
            print(f"[sync] {msg}")
            self._last_err = msg

    def stop(self):
        self._halt.set()

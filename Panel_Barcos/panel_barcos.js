const URL_ = "https://dlcijjcgbekbqymovswm.supabase.co";
const KEY = "sb_publishable_ieRbS_Nz0V7hN7Z2iZjNLg_qOYqL5ZO"; // la pública, nunca la secreta
const POLL_MS = 5000;

const $ = (id) => document.getElementById(id);
const rows = new Map();
const selectedIds = new Set();

async function api(path, opt = {}) {
  const resource = path.startsWith("/rpc/") ? path : `/ships${path}`;
  const r = await fetch(`${URL_}/rest/v1${resource}`, {
    ...opt,
    headers: {
      apikey: KEY,
      "Content-Type": "application/json",
      ...opt.headers,
    },
  });
  if (!r.ok) throw new Error((await r.text()).slice(0, 160));
  return r.status === 204 ? null : r.json();
}
const ago = (t) => {
  if (!t) return "";
  const s = Math.max(0, (Date.now() - new Date(t)) / 1000);
  return s < 60
    ? `hace ${s | 0} s`
    : s < 3600
      ? `hace ${(s / 60) | 0} min`
      : `hace ${(s / 3600) | 0} h`;
};

function render(d) {
  const ids = new Set(d.map((s) => s.id));
  for (const [id, tr] of rows)
    if (!ids.has(id)) {
      tr.remove();
      rows.delete(id);
      selectedIds.delete(id);
    }
  d.forEach((s) => {
    let tr = rows.get(s.id);
    if (!tr) {
      tr = document.createElement("tr");
      tr.innerHTML =
        `<td><input class="select-ship" type="checkbox" aria-label="Seleccionar barco"> <span class="ship-id"></span> <span class="dot"></span></td>` +
        ["name", "organismo", "estado", "ship_type", "ubicacion", "mmsi", "notes"]
          .map((f) => `<td><input type="text" data-f="${f}"></td>`)
          .join("") +
        `<td><input type="color" data-f="color"></td><td class="pos"></td><td class="seen"></td><td><button class="del">Eliminar</button></td>`;
      tr.querySelector(".ship-id").textContent = s.id;
      const checkbox = tr.querySelector(".select-ship");
      checkbox.onchange = () => {
        if (checkbox.checked) selectedIds.add(s.id);
        else selectedIds.delete(s.id);
        updateSwapButton();
      };
      tr.querySelectorAll("input").forEach((i) => {
        if (i.type === "checkbox") return;
        i.oninput = () => (i.dataset.dirty = 1);
        i.onchange = () => save(s.id, tr, i);
      });
      tr.querySelector(".del").onclick = () => del(s.id, tr);
      $("tb").appendChild(tr);
      rows.set(s.id, tr);
    }
    tr.querySelector(".select-ship").checked = selectedIds.has(s.id);
    tr.classList.toggle("lost", !!s.lost);
    tr.querySelectorAll("input").forEach((i) => {
      if (i !== document.activeElement && !i.dataset.dirty)
        i.value = s[i.dataset.f] ?? (i.type === "color" ? "#ff88ff" : "");
    });
    tr.querySelector(".pos").textContent =
      s.lat == null ? "" : `${s.lat.toFixed(4)}, ${s.lon.toFixed(4)}`;
    tr.querySelector(".seen").textContent = ago(s.last_seen);
  });
  updateSwapButton();
}

function updateSwapButton() {
  const button = $("swap");
  button.disabled = selectedIds.size !== 2;
  button.textContent = selectedIds.size === 2
    ? "Intercambiar datos de los 2 barcos"
    : `Intercambiar datos (selecciona 2; ${selectedIds.size} seleccionados)`;
}

async function swapSelected() {
  if (selectedIds.size !== 2) return;
  const [id1, id2] = selectedIds;
  if (!confirm(`¿Intercambiar los datos identificativos de los barcos ${id1} y ${id2}? Sus IDs y posiciones no cambiarán.`))
    return;
  const button = $("swap");
  button.disabled = true;
  try {
    await api("/rpc/swap_ships", {
      method: "POST",
      body: JSON.stringify({ p_id1: id1, p_id2: id2 }),
      headers: { Prefer: "return=minimal" },
    });
    selectedIds.clear();
    await poll();
  } catch (x) {
    alert("No se pudieron intercambiar los barcos: " + x.message);
  } finally {
    updateSwapButton();
  }
}
async function poll() {
  try {
    const d = await api(
      "?select=id,name,organismo,estado,mmsi,ship_type,ubicacion,notes,color,lat,lon,last_seen,lost&deleted=eq.false&order=name.asc",
    );
    render(d);
    $("st").textContent =
      `${d.length} barcos · actualizado ${new Date().toLocaleTimeString()}`;
  } catch (x) {
    $("st").textContent = "Sin conexión: " + x.message;
  }
}
async function save(id, tr, i) {
  try {
    await api(`?id=eq.${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ [i.dataset.f]: i.value }),
      headers: { Prefer: "return=minimal" },
    });
    delete i.dataset.dirty;
    tr.classList.add("saved");
    setTimeout(() => tr.classList.remove("saved"), 900);
  } catch (x) {
    alert("No se pudo guardar: " + x.message);
  }
}
async function del(id, tr) {
  if (!confirm("¿Eliminar este barco? También desaparecerá del HUD.")) return;
  try {
    await api(`?id=eq.${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ deleted: true }),
      headers: { Prefer: "return=minimal" },
    });
    tr.remove();
    rows.delete(id);
    selectedIds.delete(id);
    updateSwapButton();
  } catch (x) {
    alert("No se pudo eliminar: " + x.message);
  }
}
function start() {
  $("swap").onclick = swapSelected;
  updateSwapButton();
  poll();
  setInterval(() => {
    if (!document.hidden) poll();
  }, POLL_MS);
}
start();

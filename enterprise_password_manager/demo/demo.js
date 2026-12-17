/**
 * TICO BOX - Demo frontend (sin backend, sin base de datos).
 * Todos los datos viven en memoria: al refrescar la página se reinicia todo.
 * Sin localStorage / sessionStorage / cookies / fetch.
 */

const INITIAL_ENTRIES = [
  { id: uid(), name: 'Correo corporativo', username: 'ana.garcia@empresa.com', password: 'Tico#2026!Seguro', url: 'https://mail.empresa.com', category: 'Trabajo', folder: 'Trabajo', notes: 'Cuenta principal de correo. Activar MFA en el sistema real.', favorite: true, lastAccess: 'Hace 5 min' },
  { id: uid(), name: 'GitHub', username: 'agarcia-dev', password: 'Gh_Dev$2026xQ', url: 'https://github.com', category: 'Trabajo', folder: 'Trabajo', notes: 'Token personal guardado en el gestor real.', favorite: false, lastAccess: 'Hace 10 min' },
  { id: uid(), name: 'Banco en línea', username: 'ana.garcia', password: 'B4nc0*Clave!92', url: 'https://banco.ejemplo.com', category: 'Finanzas', folder: 'Personal', notes: 'Ejemplo de registro sensible.', favorite: true, lastAccess: 'Ayer' },
  { id: uid(), name: 'Instagram', username: 'ana.garcia', password: 'Insta2026_demo', url: 'https://instagram.com', category: 'Redes sociales', folder: 'Personal', notes: '', favorite: false, lastAccess: 'Hace 3 días' },
  { id: uid(), name: 'Panel AWS', username: 'admin', password: 'Aws!Prod#2026', url: 'https://console.aws.amazon.com', category: 'Infraestructura', folder: 'Infraestructura', notes: 'Acceso solo administradores.', favorite: false, lastAccess: 'Hace 2 h' },
];

const INITIAL_FOLDERS = [
  { id: uid(), name: 'Trabajo' },
  { id: uid(), name: 'Personal' },
  { id: uid(), name: 'Infraestructura' },
];

const INITIAL_USERS = [
  { id: uid(), name: 'Ana García', email: 'ana.garcia@empresa.com', role: 'superadmin', status: 'Activo', lastAccess: 'Hace 2 min' },
  { id: uid(), name: 'Carlos Rojas', email: 'carlos.rojas@empresa.com', role: 'admin', status: 'Activo', lastAccess: 'Hace 1 h' },
  { id: uid(), name: 'María López', email: 'maria.lopez@empresa.com', role: 'user', status: 'Activo', lastAccess: 'Ayer' },
  { id: uid(), name: 'Soporte TI', email: 'soporte@empresa.com', role: 'user', status: 'Inactivo', lastAccess: 'Hace 15 días' },
];

const INITIAL_GROUPS = [
  { id: uid(), name: 'TI', desc: 'Equipo de tecnología', members: 3 },
  { id: uid(), name: 'Finanzas', desc: 'Accesos financieros', members: 2 },
  { id: uid(), name: 'Gerencia', desc: 'Dirección y gerencia', members: 2 },
];

const INITIAL_AUDIT = [
  { date: '2026-04-08 09:12', user: 'ana.garcia@empresa.com', action: 'LOGIN', actionLabel: 'Inicio de sesión', resource: 'Sistema', ip: '10.0.0.5', ok: true },
  { date: '2026-04-08 09:15', user: 'ana.garcia@empresa.com', action: 'PASSWORD_CREATED', actionLabel: 'Contraseña creada', resource: 'Correo corporativo', ip: '10.0.0.5', ok: true },
  { date: '2026-04-08 09:20', user: 'ana.garcia@empresa.com', action: 'PASSWORD_VIEWED', actionLabel: 'Contraseña vista', resource: 'GitHub', ip: '10.0.0.5', ok: true },
  { date: '2026-04-08 09:40', user: 'carlos.rojas@empresa.com', action: 'PASSWORD_UPDATED', actionLabel: 'Contraseña actualizada', resource: 'Panel AWS', ip: '10.0.0.12', ok: true },
  { date: '2026-04-08 10:05', user: 'externo@correo.com', action: 'LOGIN', actionLabel: 'Inicio de sesión', resource: 'Sistema', ip: '181.30.2.10', ok: false },
  { date: '2026-04-08 10:30', user: 'maria.lopez@empresa.com', action: 'PASSWORD_VIEWED', actionLabel: 'Contraseña vista', resource: 'Banco en línea', ip: '10.0.0.21', ok: true },
];

let entries = JSON.parse(JSON.stringify(INITIAL_ENTRIES));
let folders = JSON.parse(JSON.stringify(INITIAL_FOLDERS));
let users = JSON.parse(JSON.stringify(INITIAL_USERS));
let groups = JSON.parse(JSON.stringify(INITIAL_GROUPS));
let auditLogs = JSON.parse(JSON.stringify(INITIAL_AUDIT));
let categories = ['Trabajo', 'Finanzas', 'Redes sociales', 'Personal', 'Infraestructura'];
let currentFolder = ''; // '' = all
let pendingDelete = null; // {type, id}

function uid() { return 'e_' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4); }
function escapeHtml(str) {
  return String(str ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}
function normalize(str) { return String(str || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g,''); }

function showToast(message, type = 'success') {
  const container = document.getElementById('toastContainer');
  const el = document.createElement('div');
  const bg = type === 'danger' ? 'text-bg-danger' : type === 'warning' ? 'text-bg-warning' : type === 'info' ? 'text-bg-info' : 'text-bg-success';
  el.className = `toast align-items-center border-0 ${bg}`;
  el.role = 'alert';
  el.innerHTML = `<div class="d-flex"><div class="toast-body">${escapeHtml(message)}</div><button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div>`;
  container.appendChild(el);
  const t = new bootstrap.Toast(el, { delay: 2600 });
  t.show();
  el.addEventListener('hidden.bs.toast', () => el.remove());
}

function copyText(text, label='Copiado') {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => showToast(label, 'success')).catch(() => fallbackCopy(text, label));
  } else { fallbackCopy(text, label); }
}
function fallbackCopy(text, label) {
  const ta = document.createElement('textarea'); ta.value = text; document.body.appendChild(ta); ta.select();
  try { document.execCommand('copy'); showToast(label, 'success'); } catch(e) { showToast('No se pudo copiar', 'danger'); }
  ta.remove();
}

/* ---------- Navegación principal ---------- */
function showMainView(view, el) {
  document.querySelectorAll('.demo-main-view').forEach(v => v.style.display = 'none');
  const target = document.getElementById('main-view-' + view);
  if (target) target.style.display = '';
  document.querySelectorAll('.sidebar-nav .nav-link[data-demo-view]').forEach(a => a.classList.toggle('active', a.dataset.demoView === view));
  if (el) { /* already handled by query */ }

  if (view === 'vault') renderVault();
  if (view === 'dashboard') renderDashboard();
  if (view === 'admin-dashboard') renderAdminStats();
  if (view === 'admin-users') renderUsers();
  if (view === 'admin-groups') renderGroups();
  if (view === 'admin-audit') renderAudit();
  // close sidebar on mobile
  if (window.innerWidth < 992) document.getElementById('sidebar').classList.remove('show');
}

function toggleSidebar() {
  const sidebar = document.getElementById('sidebar');
  const main = document.getElementById('mainContent');
  if (window.innerWidth < 992) { sidebar.classList.toggle('show'); return; }
  sidebar.classList.toggle('collapsed');
  main.classList.toggle('expanded');
}

function toggleTheme() {
  const html = document.documentElement;
  const current = html.getAttribute('data-bs-theme') || 'light';
  const next = current === 'dark' ? 'light' : 'dark';
  html.setAttribute('data-bs-theme', next);
  const icon = document.querySelector('.sidebar-footer .btn-outline-secondary i');
  if (icon) icon.className = next === 'dark' ? 'bi bi-sun-fill' : 'bi bi-moon-fill';
  showToast(next === 'dark' ? 'Tema oscuro (demo)' : 'Tema claro (demo)', 'info');
}

function demoLogout() { showToast('Demo: no hay sesión real. Refresca la página para reiniciar.', 'warning'); }

/* ---------- Dashboard ---------- */
function renderDashboard() {
  const total = entries.length;
  const fav = entries.filter(e => e.favorite).length;
  const weak = entries.filter(e => scorePassword(e.password).label === 'Débil').length;
  const strong = entries.filter(e => scorePassword(e.password).label === 'Fuerte').length;
  setText('dashTotal', total); setText('dashFav', fav); setText('dashWeak', weak); setText('dashStrong', strong);
}
function setText(id, v){ const el=document.getElementById(id); if(el) el.textContent=v; }

function scorePassword(pw) {
  const p = String(pw || '');
  let score = 0;
  if (p.length >= 8) score++;
  if (p.length >= 12) score++;
  if (/[A-Z]/.test(p) && /[a-z]/.test(p)) score++;
  if (/\d/.test(p)) score++;
  if (/[^A-Za-z0-9]/.test(p)) score++;
  if (score <= 2) return { label: 'Débil', cls: 'bg-danger', pct: 33 };
  if (score <= 4) return { label: 'Media', cls: 'bg-warning', pct: 66 };
  return { label: 'Fuerte', cls: 'bg-success', pct: 100 };
}
function strengthBadge(pw) {
  const s = scorePassword(pw);
  const textCls = s.cls === 'bg-warning' ? 'bg-warning text-dark' : s.cls;
  return '<span class="badge ' + textCls + '">' + s.label + '</span>';
}
function getFilteredEntries() {
  const q = normalize(document.getElementById('searchInput')?.value || '');
  const cat = document.getElementById('categoryFilter')?.value || '';
  const type = document.getElementById('typeFilter')?.value || '';
  return entries.filter(e => {
    if (currentFolder && (e.folder || '') !== currentFolder) return false;
    if (type === 'favorites' && !e.favorite) return false;
    if (cat && (e.category || '') !== cat) return false;
    if (q) {
      const hay = normalize([e.name, e.username, e.url, e.category, e.folder, e.notes].join(' '));
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}
function renderVault() {
  renderFolderTree();
  renderCategoryFilter();
  const list = getFilteredEntries();
  const tbody = document.getElementById('vaultTableBody');
  const empty = document.getElementById('emptyState');
  const count = document.getElementById('resultsCount');
  if (count) count.textContent = list.length + ' registro' + (list.length === 1 ? '' : 's');
  if (!tbody) return;
  if (list.length === 0) { tbody.innerHTML = ''; if (empty) empty.style.display = ''; return; }
  if (empty) empty.style.display = 'none';
  tbody.innerHTML = list.map(e => {
    const favIcon = e.favorite ? '<i class="bi bi-star-fill text-warning"></i>' : '<i class="bi bi-star text-muted"></i>';
    return '<tr class="vault-row">' +
      '<td class="text-center"><button class="btn btn-sm btn-link p-0" onclick="toggleFavorite(\'' + e.id + '\')" title="Favorito">' + favIcon + '</button></td>' +
      '<td><a href="#" class="fw-semibold text-decoration-none" onclick="openViewModal(\'' + e.id + '\'); return false;">' + escapeHtml(e.name) + '</a>' +
        '<div class="small text-muted text-truncate" style="max-width:220px">' + (e.url ? escapeHtml(e.url.replace(/^https?:\/\//,'')) : '&nbsp;') + '</div></td>' +
      '<td><span class="text-muted">' + escapeHtml(e.username || '-') + '</span></td>' +
      '<td>' + (e.folder ? '<span class="badge bg-light text-dark border"><i class="bi bi-folder2 me-1"></i>' + escapeHtml(e.folder) + '</span>' : '<span class="text-muted">-</span>') + '</td>' +
      '<td>' + strengthBadge(e.password) + '</td>' +
      '<td><span class="badge bg-secondary">Normal</span></td>' +
      '<td><small class="text-muted">' + escapeHtml(e.lastAccess || '-') + '</small></td>' +
      '<td><div class="row-actions">' +
        '<button class="btn btn-sm btn-outline-primary" title="Ver" onclick="openViewModal(\'' + e.id + '\')"><i class="bi bi-eye"></i></button>' +
        '<button class="btn btn-sm btn-outline-secondary" title="Copiar contraseña" onclick="copyPassword(\'' + e.id + '\')"><i class="bi bi-clipboard"></i></button>' +
        '<button class="btn btn-sm btn-outline-secondary" title="Editar" onclick="openEntryModal(\'' + e.id + '\')"><i class="bi bi-pencil"></i></button>' +
        '<button class="btn btn-sm btn-outline-danger" title="Eliminar" onclick="confirmDeleteEntry(\'' + e.id + '\')"><i class="bi bi-trash3"></i></button>' +
      '</div></td>' +
    '</tr>';
  }).join('');
}
function renderFolderTree() {
  const container = document.getElementById('folderListContainer');
  const q = normalize(document.getElementById('folderSearch')?.value || '');
  setText('folderAllCount', entries.length);
  const allLink = document.getElementById('folderAllLink');
  if (allLink) allLink.classList.toggle('active', currentFolder === '');
  if (!container) return;
  const visible = folders.filter(f => !q || normalize(f.name).includes(q));
  container.innerHTML = visible.map(f => {
    const count = entries.filter(e => (e.folder || '') === f.name).length;
    const active = currentFolder === f.name ? ' active' : '';
    const safe = escapeHtml(f.name).replace(/'/g, "\\'");
    return '<div class="folder-node"><div class="folder-row d-flex align-items-center">' +
      '<a href="#" class="folder-link' + active + '" onclick="selectFolder(\'' + safe + '\'); return false;">' +
        '<span class="folder-icon"><i class="bi bi-folder2"></i></span>' +
        '<span class="folder-name text-truncate">' + escapeHtml(f.name) + '</span>' +
        '<span class="folder-count badge">' + count + '</span>' +
      '</a>' +
      '<div class="ms-auto d-flex gap-1 pe-1">' +
        '<button class="btn btn-sm btn-link text-secondary p-0 px-1" title="Editar" onclick="openFolderModal(\'' + f.id + '\')"><i class="bi bi-pencil" style="font-size:.75rem"></i></button>' +
        '<button class="btn btn-sm btn-link text-danger p-0 px-1" title="Eliminar" onclick="confirmDeleteFolder(\'' + f.id + '\')"><i class="bi bi-trash3" style="font-size:.75rem"></i></button>' +
      '</div>' +
    '</div></div>';
  }).join('');
}
function selectFolder(name) { currentFolder = name || ''; renderVault(); }
function renderCategoryFilter() {
  const sel = document.getElementById('categoryFilter');
  if (!sel) return;
  const current = sel.value;
  sel.innerHTML = ['<option value="">Todas las categorías</option>'].concat(categories.map(c => '<option value="' + escapeHtml(c) + '">' + escapeHtml(c) + '</option>')).join('');
  if ([...sel.options].some(o => o.value === current)) sel.value = current;
}

/* ---------- Entry CRUD ---------- */
function openEntryModal(id) {
  const e = id ? entries.find(x => x.id === id) : null;
  document.getElementById('entryModalTitle').innerHTML = e ? '<i class="bi bi-pencil-square me-2 text-primary"></i>Editar Contraseña' : '<i class="bi bi-plus-lg me-2 text-primary"></i>Nueva Contraseña';
  document.getElementById('entryId').value = e ? e.id : '';
  document.getElementById('entryName').value = e ? e.name : '';
  document.getElementById('entryUsername').value = e ? e.username : '';
  document.getElementById('entryUrl').value = e ? e.url : '';
  document.getElementById('entryPassword').value = e ? e.password : '';
  document.getElementById('entryNotes').value = e ? e.notes : '';
  document.getElementById('entryFavorite').checked = e ? !!e.favorite : false;
  fillFolderSelect(e ? e.folder : currentFolder);
  fillCategorySelect(e ? e.category : '');
  clearEntryValidation();
  updateEntryStrength();
  bootstrap.Modal.getOrCreateInstance(document.getElementById('entryModal')).show();
}
function fillFolderSelect(selected) {
  const sel = document.getElementById('entryFolder');
  sel.innerHTML = '<option value="">Sin carpeta</option>' + folders.map(f => '<option value="' + escapeHtml(f.name) + '">' + escapeHtml(f.name) + '</option>').join('');
  if (selected && [...sel.options].some(o => o.value === selected)) sel.value = selected;
}
function fillCategorySelect(selected) {
  const sel = document.getElementById('entryCategory');
  const base = ['Trabajo','Finanzas','Redes sociales','Personal','Infraestructura'];
  const all = Array.from(new Set(base.concat(categories)));
  sel.innerHTML = '<option value="">Sin categoría</option>' + all.map(c => '<option value="'+escapeHtml(c)+'">'+escapeHtml(c)+'</option>').join('');
  if (selected && ![...sel.options].some(o => o.value === selected)) {
    const opt = document.createElement('option'); opt.value = selected; opt.textContent = selected; sel.appendChild(opt);
  }
  if (selected) sel.value = selected;
}
function clearEntryValidation() { ['entryName','entryPassword'].forEach(id => document.getElementById(id).classList.remove('is-invalid')); }
function saveEntry() {
  const id = document.getElementById('entryId').value.trim();
  const name = document.getElementById('entryName').value.trim();
  const username = document.getElementById('entryUsername').value.trim();
  const url = document.getElementById('entryUrl').value.trim();
  const password = document.getElementById('entryPassword').value;
  const folder = document.getElementById('entryFolder').value;
  const category = document.getElementById('entryCategory').value;
  const notes = document.getElementById('entryNotes').value.trim();
  const favorite = document.getElementById('entryFavorite').checked;
  let ok = true;
  if (!name) { document.getElementById('entryName').classList.add('is-invalid'); ok = false; } else document.getElementById('entryName').classList.remove('is-invalid');
  if (!password) { document.getElementById('entryPassword').classList.add('is-invalid'); ok = false; } else document.getElementById('entryPassword').classList.remove('is-invalid');
  if (!ok) return;
  if (id) {
    const e = entries.find(x => x.id === id);
    if (e) Object.assign(e, { name, username, url, password, folder, category, notes, favorite });
    showToast('Contraseña actualizada (solo en esta sesión).', 'success');
  } else {
    entries.unshift({ id: uid(), name, username, url, password, folder, category, notes, favorite, lastAccess: 'Ahora' });
    showToast('Contraseña creada (solo en esta sesión).', 'success');
  }
  bootstrap.Modal.getInstance(document.getElementById('entryModal')).hide();
  renderVault(); renderDashboard();
}
function confirmDeleteEntry(id) {
  const e = entries.find(x => x.id === id); if (!e) return;
  pendingDelete = { type: 'entry', id };
  document.getElementById('confirmDeleteText').textContent = '¿Seguro que deseas eliminar "' + e.name + '"? Esta acción solo afecta la demo en memoria.';
  document.getElementById('confirmDeleteBtn').onclick = executeDelete;
  bootstrap.Modal.getOrCreateInstance(document.getElementById('confirmDeleteModal')).show();
}
function executeDelete() {
  if (!pendingDelete) return;
  if (pendingDelete.type === 'entry') {
    entries = entries.filter(x => x.id !== pendingDelete.id);
    showToast('Contraseña eliminada (solo en esta sesión).', 'success');
    renderVault(); renderDashboard();
  } else if (pendingDelete.type === 'folder') {
    const f = folders.find(x => x.id === pendingDelete.id);
    if (f) {
      entries.forEach(e => { if (e.folder === f.name) e.folder = ''; });
      if (currentFolder === f.name) currentFolder = '';
      folders = folders.filter(x => x.id !== pendingDelete.id);
      showToast('Carpeta eliminada (solo en esta sesión).', 'success');
      renderVault();
    }
  } else if (pendingDelete.type === 'user') {
    users = users.filter(x => x.id !== pendingDelete.id);
    showToast('Usuario eliminado (solo en esta sesión).', 'success');
    renderUsers(); renderAdminStats();
  } else if (pendingDelete.type === 'group') {
    groups = groups.filter(x => x.id !== pendingDelete.id);
    showToast('Grupo eliminado (solo en esta sesión).', 'success');
    renderGroups();
  }
  pendingDelete = null;
  const modal = bootstrap.Modal.getInstance(document.getElementById('confirmDeleteModal'));
  if (modal) modal.hide();
}
function toggleFavorite(id) { const e = entries.find(x => x.id === id); if (!e) return; e.favorite = !e.favorite; renderVault(); renderDashboard(); }
function copyPassword(id) { const e = entries.find(x => x.id === id); if (!e) return; copyText(e.password, 'Contraseña copiada'); }

let viewModalEntryId = null;
function openViewModal(id) {
  const e = entries.find(x => x.id === id); if (!e) return;
  viewModalEntryId = id;
  setText('viewEntryTitle', e.name);
  setText('viewName', e.name);
  setText('viewFolder', e.folder || '-');
  setText('viewUsername', e.username || '-');
  const urlEl = document.getElementById('viewUrl');
  if (e.url) { urlEl.innerHTML = '<a href="'+escapeHtml(e.url)+'" target="_blank" rel="noopener">'+escapeHtml(e.url)+'</a>'; } else { urlEl.textContent = '-'; }
  const pw = document.getElementById('viewPassword');
  pw.textContent = '••••••••••••'; pw.dataset.revealed = 'false'; pw.dataset.value = e.password;
  document.getElementById('viewPasswordIcon').className = 'bi bi-eye';
  setText('viewCategory', e.category || '-');
  document.getElementById('viewFavorite').innerHTML = e.favorite ? '<span class="badge bg-warning text-dark"><i class="bi bi-star-fill me-1"></i>Sí</span>' : '<span class="text-muted">No</span>';
  setText('viewNotes', e.notes || '-');
  document.getElementById('viewEditBtn').onclick = function() {
    bootstrap.Modal.getInstance(document.getElementById('viewEntryModal')).hide();
    setTimeout(() => openEntryModal(id), 200);
  };
  bootstrap.Modal.getOrCreateInstance(document.getElementById('viewEntryModal')).show();
}
function toggleViewPassword() {
  const pw = document.getElementById('viewPassword');
  const revealed = pw.dataset.revealed === 'true';
  pw.textContent = revealed ? '••••••••••••' : (pw.dataset.value || '');
  pw.dataset.revealed = revealed ? 'false' : 'true';
  document.getElementById('viewPasswordIcon').className = revealed ? 'bi bi-eye' : 'bi bi-eye-slash';
}
function copyViewPassword() { const pw = document.getElementById('viewPassword'); copyText(pw.dataset.value || '', 'Contraseña copiada'); }

/* ---------- Folders / Categories ---------- */
function openFolderModal(id) {
  const f = id ? folders.find(x => x.id === id) : null;
  document.getElementById('folderModalTitle').innerHTML = f ? '<i class="bi bi-pencil-square me-2 text-primary"></i>Editar Carpeta' : '<i class="bi bi-folder-plus me-2 text-primary"></i>Nueva Carpeta';
  document.getElementById('folderId').value = f ? f.id : '';
  document.getElementById('folderName').value = f ? f.name : '';
  document.getElementById('folderName').classList.remove('is-invalid');
  bootstrap.Modal.getOrCreateInstance(document.getElementById('folderModal')).show();
}
function saveFolder() {
  const id = document.getElementById('folderId').value.trim();
  const name = document.getElementById('folderName').value.trim();
  const input = document.getElementById('folderName');
  if (!name) { input.classList.add('is-invalid'); return; }
  input.classList.remove('is-invalid');
  if (id) {
    const f = folders.find(x => x.id === id);
    if (f) { const old = f.name; f.name = name; entries.forEach(e => { if (e.folder === old) e.folder = name; }); if (currentFolder === old) currentFolder = name; showToast('Carpeta actualizada (solo en esta sesión).', 'success'); }
  } else {
    if (folders.some(f => normalize(f.name) === normalize(name))) { showToast('Ya existe una carpeta con ese nombre.', 'warning'); return; }
    folders.push({ id: uid(), name }); showToast('Carpeta creada (solo en esta sesión).', 'success');
  }
  bootstrap.Modal.getInstance(document.getElementById('folderModal')).hide();
  renderVault();
}
function confirmDeleteFolder(id) {
  const f = folders.find(x => x.id === id); if (!f) return;
  pendingDelete = { type: 'folder', id };
  document.getElementById('confirmDeleteText').textContent = '¿Eliminar la carpeta "' + f.name + '"? Las contraseñas quedarán sin carpeta (solo demo).';
  document.getElementById('confirmDeleteBtn').onclick = executeDelete;
  bootstrap.Modal.getOrCreateInstance(document.getElementById('confirmDeleteModal')).show();
}
function openCategoryModal() { document.getElementById('categoryName').value = ''; bootstrap.Modal.getOrCreateInstance(document.getElementById('categoryModal')).show(); }
function saveCategory() {
  const name = (document.getElementById('categoryName').value || '').trim();
  if (!name) { showToast('Ingresa un nombre de categoría.', 'warning'); return; }
  if (!categories.some(c => normalize(c) === normalize(name))) categories.push(name);
  bootstrap.Modal.getInstance(document.getElementById('categoryModal')).hide();
  renderCategoryFilter(); showToast('Categoría agregada (solo en esta sesión).', 'success');
}

/* ---------- Admin Users ---------- */
function renderAdminStats() { setText('adminStatUsers', users.length); setText('adminStatActive', users.filter(u => u.status === 'Activo').length); }
function roleBadge(role) {
  if (role === 'superadmin') return '<span class="badge bg-danger">Superadmin</span>';
  if (role === 'admin') return '<span class="badge bg-primary">Administrador</span>';
  return '<span class="badge bg-secondary">Usuario</span>';
}
function statusBadge(status) { return status === 'Activo' ? '<span class="badge bg-success">Activo</span>' : '<span class="badge bg-secondary">Inactivo</span>'; }
function renderUsers() {
  renderAdminStats();
  const q = normalize(document.getElementById('userSearchInput')?.value || '');
  const role = document.getElementById('userRoleFilter')?.value || '';
  const list = users.filter(u => {
    if (role && u.role !== role) return false;
    if (q && !normalize([u.name,u.email,u.role,u.status].join(' ')).includes(q)) return false;
    return true;
  });
  setText('usersCount', list.length + ' usuario' + (list.length === 1 ? '' : 's'));
  const tbody = document.getElementById('usersTableBody');
  const empty = document.getElementById('usersEmpty');
  if (!tbody) return;
  if (list.length === 0) { tbody.innerHTML=''; if(empty) empty.style.display=''; return; }
  if (empty) empty.style.display='none';
  tbody.innerHTML = list.map(u => {
    const initials = escapeHtml((u.name||'U').split(/\s+/).filter(Boolean).slice(0,2).map(p=>p[0].toUpperCase()).join(''));
    return '<tr>' +
      '<td><div class="d-flex align-items-center gap-3">' +
        '<div class="rounded-circle bg-primary bg-opacity-10 text-primary fw-bold d-inline-flex align-items-center justify-content-center" style="width:36px;height:36px;font-size:.75rem;">'+initials+'</div>' +
        '<div><div class="fw-semibold">'+escapeHtml(u.name)+'</div><div class="small text-muted">'+escapeHtml(u.email)+'</div></div>' +
      '</div></td>' +
      '<td>'+roleBadge(u.role)+'</td><td>'+statusBadge(u.status)+'</td>' +
      '<td class="text-muted small">'+escapeHtml(u.lastAccess || '-')+'</td>' +
      '<td><div class="row-actions">' +
        '<button class="btn btn-sm btn-outline-secondary" title="Editar" onclick="openUserModal(\''+u.id+'\')"><i class="bi bi-pencil"></i></button>' +
        '<button class="btn btn-sm btn-outline-danger" title="Eliminar" onclick="confirmDeleteUser(\''+u.id+'\')"><i class="bi bi-trash3"></i></button>' +
      '</div></td></tr>';
  }).join('');
}
function openUserModal(id) {
  const u = id ? users.find(x => x.id === id) : null;
  document.getElementById('userModalTitle').innerHTML = u ? '<i class="bi bi-pencil-square me-2 text-primary"></i>Editar Usuario' : '<i class="bi bi-person-plus me-2 text-primary"></i>Nuevo Usuario';
  document.getElementById('userId').value = u ? u.id : '';
  document.getElementById('userName').value = u ? u.name : '';
  document.getElementById('userEmail').value = u ? u.email : '';
  document.getElementById('userRole').value = u ? u.role : 'user';
  document.getElementById('userStatus').value = u ? u.status : 'Activo';
  document.getElementById('userName').classList.remove('is-invalid');
  document.getElementById('userEmail').classList.remove('is-invalid');
  bootstrap.Modal.getOrCreateInstance(document.getElementById('userModal')).show();
}
function saveUser() {
  const id = document.getElementById('userId').value.trim();
  const name = document.getElementById('userName').value.trim();
  const email = document.getElementById('userEmail').value.trim();
  const role = document.getElementById('userRole').value;
  const status = document.getElementById('userStatus').value;
  const nameEl = document.getElementById('userName');
  const emailEl = document.getElementById('userEmail');
  let ok = true;
  if (!name) { nameEl.classList.add('is-invalid'); ok = false; } else nameEl.classList.remove('is-invalid');
  if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { emailEl.classList.add('is-invalid'); ok = false; } else emailEl.classList.remove('is-invalid');
  if (!ok) return;
  if (id) { const u = users.find(x => x.id === id); if (u) Object.assign(u, { name, email, role, status }); showToast('Usuario actualizado (solo en esta sesión).', 'success'); }
  else { users.unshift({ id: uid(), name, email, role, status, lastAccess: 'Nunca' }); showToast('Usuario creado (solo en esta sesión).', 'success'); }
  bootstrap.Modal.getInstance(document.getElementById('userModal')).hide();
  renderUsers();
}
function confirmDeleteUser(id) {
  const u = users.find(x => x.id === id); if (!u) return;
  pendingDelete = { type: 'user', id };
  document.getElementById('confirmDeleteText').textContent = '¿Eliminar al usuario "' + u.name + '"? (Solo demo)';
  document.getElementById('confirmDeleteBtn').onclick = executeDelete;
  bootstrap.Modal.getOrCreateInstance(document.getElementById('confirmDeleteModal')).show();
}

/* ---------- Groups ---------- */
function renderGroups() {
  const tbody = document.getElementById('groupsTableBody');
  if (!tbody) return;
  tbody.innerHTML = groups.map(g => '<tr>' +
    '<td class="fw-semibold">' + escapeHtml(g.name) + '</td>' +
    '<td class="text-muted">' + escapeHtml(g.desc || '-') + '</td>' +
    '<td><span class="badge bg-light text-dark border">' + g.members + ' miembros</span></td>' +
    '<td><div class="row-actions">' +
      '<button class="btn btn-sm btn-outline-secondary" title="Editar" onclick="openGroupModal(\''+g.id+'\')"><i class="bi bi-pencil"></i></button>' +
      '<button class="btn btn-sm btn-outline-danger" title="Eliminar" onclick="confirmDeleteGroup(\''+g.id+'\')"><i class="bi bi-trash3"></i></button>' +
    '</div></td></tr>').join('');
}
function openGroupModal(id) {
  const g = id ? groups.find(x => x.id === id) : null;
  document.getElementById('groupModalTitle').innerHTML = g ? '<i class="bi bi-pencil-square me-2 text-primary"></i>Editar Grupo' : '<i class="bi bi-diagram-3 me-2 text-primary"></i>Nuevo Grupo';
  document.getElementById('groupId').value = g ? g.id : '';
  document.getElementById('groupName').value = g ? g.name : '';
  document.getElementById('groupDesc').value = g ? g.desc : '';
  document.getElementById('groupName').classList.remove('is-invalid');
  bootstrap.Modal.getOrCreateInstance(document.getElementById('groupModal')).show();
}
function saveGroup() {
  const id = document.getElementById('groupId').value.trim();
  const name = document.getElementById('groupName').value.trim();
  const desc = document.getElementById('groupDesc').value.trim();
  const nameEl = document.getElementById('groupName');
  if (!name) { nameEl.classList.add('is-invalid'); return; }
  nameEl.classList.remove('is-invalid');
  if (id) { const g = groups.find(x => x.id === id); if (g) Object.assign(g, { name, desc }); showToast('Grupo actualizado (solo en esta sesión).', 'success'); }
  else { groups.push({ id: uid(), name, desc, members: 0 }); showToast('Grupo creado (solo en esta sesión).', 'success'); }
  bootstrap.Modal.getInstance(document.getElementById('groupModal')).hide();
  renderGroups();
}
function confirmDeleteGroup(id) {
  const g = groups.find(x => x.id === id); if (!g) return;
  pendingDelete = { type: 'group', id };
  document.getElementById('confirmDeleteText').textContent = '¿Eliminar el grupo "' + g.name + '"? (Solo demo)';
  document.getElementById('confirmDeleteBtn').onclick = executeDelete;
  bootstrap.Modal.getOrCreateInstance(document.getElementById('confirmDeleteModal')).show();
}

/* ---------- Audit ---------- */
function renderAudit() {
  const q = normalize(document.getElementById('auditSearch')?.value || '');
  const action = document.getElementById('auditActionFilter')?.value || '';
  const list = auditLogs.filter(l => {
    if (action && l.action !== action) return false;
    if (q && !normalize([l.user,l.actionLabel,l.resource,l.ip,l.date].join(' ')).includes(q)) return false;
    return true;
  });
  const tbody = document.getElementById('auditTableBody');
  if (!tbody) return;
  tbody.innerHTML = list.map(l => '<tr>' +
    '<td class="text-muted small">' + escapeHtml(l.date) + '</td>' +
    '<td>' + escapeHtml(l.user) + '</td>' +
    '<td><span class="badge bg-light text-dark border">' + escapeHtml(l.actionLabel) + '</span></td>' +
    '<td>' + escapeHtml(l.resource) + '</td>' +
    '<td class="text-muted small">' + escapeHtml(l.ip) + '</td>' +
    '<td>' + (l.ok ? '<span class="badge bg-success">OK</span>' : '<span class="badge bg-danger">Fallo</span>') + '</td>' +
  '</tr>').join('');
}

/* ---------- Settings ---------- */
function saveDemoSettings() { showToast('Configuración guardada (solo en esta sesión).', 'success'); }

/* ---------- Password generator ---------- */
function generatePasswordString(length, upper, lower, nums, syms) {
  let chars = '';
  if (upper) chars += 'ABCDEFGHJKLMNPQRSTUVWXYZ';
  if (lower) chars += 'abcdefghijkmnopqrstuvwxyz';
  if (nums) chars += '23456789';
  if (syms) chars += '!@#$%*+-_=?.';
  if (!chars) chars = 'abcdefghijkmnopqrstuvwxyz23456789';
  let out = '';
  const arr = new Uint32Array(length);
  if (window.crypto && crypto.getRandomValues) crypto.getRandomValues(arr);
  else for (let i=0;i<length;i++) arr[i] = Math.floor(Math.random()*1e9);
  for (let i=0;i<length;i++) out += chars[arr[i] % chars.length];
  return out;
}
function generatePassword() {
  const length = parseInt(document.getElementById('genLength').value || '16', 10);
  const upper = document.getElementById('genUpper').checked;
  const lower = document.getElementById('genLower').checked;
  const nums = document.getElementById('genNums').checked;
  const syms = document.getElementById('genSyms').checked;
  const pw = generatePasswordString(length, upper, lower, nums, syms);
  document.getElementById('genOutput').value = pw;
  updateStrengthUI(pw, 'genStrengthBar', 'genStrengthText');
}
function updateStrengthUI(pw, barId, textId) {
  const s = scorePassword(pw);
  const bar = document.getElementById(barId);
  const text = document.getElementById(textId);
  if (bar) { bar.style.width = s.pct + '%'; bar.className = 'progress-bar ' + s.cls; }
  if (text) text.textContent = 'Fortaleza: ' + s.label;
}
function updateEntryStrength() { updateStrengthUI(document.getElementById('entryPassword')?.value || '', 'entryStrengthBar', 'entryStrengthText'); }
function toggleEntryPassword() {
  const inp = document.getElementById('entryPassword');
  const icon = document.getElementById('entryPasswordIcon');
  if (inp.type === 'password') { inp.type = 'text'; icon.className = 'bi bi-eye-slash'; }
  else { inp.type = 'password'; icon.className = 'bi bi-eye'; }
}
function generateIntoEntry() {
  const pw = generatePasswordString(16, true, true, true, true);
  const inp = document.getElementById('entryPassword');
  inp.value = pw; inp.type = 'text';
  document.getElementById('entryPasswordIcon').className = 'bi bi-eye-slash';
  updateEntryStrength();
}
function copyGenerated() { copyText(document.getElementById('genOutput').value, 'Contraseña copiada'); }
function useGeneratedPassword() {
  const pw = document.getElementById('genOutput').value;
  const entryModal = document.getElementById('entryModal');
  const isEntryOpen = entryModal.classList.contains('show');
  if (isEntryOpen) {
    document.getElementById('entryPassword').value = pw;
    document.getElementById('entryPassword').type = 'text';
    document.getElementById('entryPasswordIcon').className = 'bi bi-eye-slash';
    updateEntryStrength();
    bootstrap.Modal.getInstance(document.getElementById('passwordGeneratorModal')).hide();
    showToast('Contraseña aplicada al formulario.', 'success');
  } else {
    copyText(pw, 'Contraseña copiada (abre “Nueva Contraseña” para usarla)');
  }
}

document.addEventListener('DOMContentLoaded', function() {
  const pw = document.getElementById('entryPassword');
  if (pw) pw.addEventListener('input', updateEntryStrength);
  const genModal = document.getElementById('passwordGeneratorModal');
  if (genModal) genModal.addEventListener('shown.bs.modal', generatePassword);
  renderVault(); renderDashboard(); renderAdminStats(); renderUsers(); renderGroups(); renderAudit();
});

// Pannello amministratore (Fase 3).
export async function open(root) {
  root.textContent = '';
  const h = document.createElement('h1');
  h.textContent = 'Amministrazione';
  const p = document.createElement('p');
  p.className = 'sub';
  p.textContent = 'In costruzione.';
  root.append(h, p);
}

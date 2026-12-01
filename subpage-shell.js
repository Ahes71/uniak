(() => {
  const sidebar = document.getElementById('sidebar');
  const menuButton = document.getElementById('mobileMenu');
  const page = document.body.dataset.page || 'support';
  const labels = { announcements: 'Duyurular', events: 'Etkinlikler', support: 'Destek Merkezi' };

  document.querySelectorAll('[data-shell-page]').forEach((link) => {
    if (link.dataset.shellPage === page) link.classList.add('active');
  });
  const crumb = document.getElementById('shellCrumb');
  if (crumb) crumb.textContent = labels[page] || 'Yönetim Merkezi';

  if (!sidebar || !menuButton) return;
  menuButton.addEventListener('click', () => {
    const isOpen = sidebar.classList.toggle('open');
    menuButton.setAttribute('aria-expanded', String(isOpen));
  });
  sidebar.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => {
    sidebar.classList.remove('open');
    menuButton.setAttribute('aria-expanded', 'false');
  }));
  document.addEventListener('click', (event) => {
    if (!sidebar.classList.contains('open') || sidebar.contains(event.target) || menuButton.contains(event.target)) return;
    sidebar.classList.remove('open');
    menuButton.setAttribute('aria-expanded', 'false');
  });
})();

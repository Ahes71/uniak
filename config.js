// Dosya Gezgini'nden açıldığında da yerel API'ye yönlendir; oturum ve veriler
// her zaman aynı sunucu/veritabanı üzerinden yürüsün.
if (location.protocol === 'file:') {
  const page = location.pathname.split('/').pop() || 'index.html';
  location.replace(`http://127.0.0.1:8765/${page}${location.search}${location.hash}`);
}
window.UNIAK_CONFIG = Object.freeze({ apiBase: '' });

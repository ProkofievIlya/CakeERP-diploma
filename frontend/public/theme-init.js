// apply the saved theme before the first paint (no flash of the wrong theme); see src/lib/theme.ts.
// A file, not an inline <script>: the Content-Security-Policy (nginx.conf) allows scripts only from this site.
try {
  var t = localStorage.getItem('cakeerp.theme');
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
} catch (e) {}

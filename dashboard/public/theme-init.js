// Apply the saved theme before first paint (no flash). External file so the CSP needs no 'unsafe-inline'.
try {
  var saved = localStorage.getItem("mt-theme");
  if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
} catch (e) {
  /* storage blocked: follow the OS setting */
}

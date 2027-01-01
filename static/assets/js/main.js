/**
* Template Name: NiceAdmin
* Updated: Aug 30 2023 with Bootstrap v5.3.1
* Template URL: https://bootstrapmade.com/nice-admin-bootstrap-admin-html-template/
* Author: BootstrapMade.com
* License: https://bootstrapmade.com/license/
*/
(function() {
  "use strict";

  const backToTop = document.querySelector('.back-to-top')
  if (backToTop) {
    const updateVisibility = () => backToTop.classList.toggle('active', window.scrollY > 100)
    updateVisibility()
    window.addEventListener('pageshow', updateVisibility)
    window.addEventListener('scroll', updateVisibility, { passive: true })
  }

  document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(element => {
    bootstrap.Tooltip.getOrCreateInstance(element)
  })
})();

// On a wide screen every main section of the menu is open. Inside them, only one heading is open at a time: the one that holds the page.
document.addEventListener("DOMContentLoaded", function () {
  // On a phone or tablet the menu is a drawer that shows one section at a time, so opening them all would hide all but the last
  const wide = window.matchMedia("(min-width: 76.25em)");
  const toggles = Array.from(document.querySelectorAll('input.md-nav__toggle[id^="__nav_"]'));
  const isMain = (toggle) => toggle.id.replace(/^__nav_/, "").split("_").length === 1;

  function set(toggle, open) {
    toggle.checked = open;
    toggle.indeterminate = false;
    toggle.classList.remove("md-toggle--indeterminate"); // it turns the arrow as if the list were open
    const nav = toggle.parentElement.querySelector("nav.md-nav");
    if (nav) nav.setAttribute("aria-expanded", String(open));
  }

  function setNavDepth() {
    if (!wide.matches) return;
    toggles.forEach((toggle) => set(toggle, isMain(toggle) || toggle.parentElement.classList.contains("md-nav__item--active")));
  }

  toggles.forEach(function (toggle) {
    toggle.addEventListener("change", function () {
      if (!wide.matches || !toggle.checked || isMain(toggle)) return;
      toggles.forEach((other) => other !== toggle && !isMain(other) && set(other, false));
    });
  });

  setNavDepth();
  wide.addEventListener("change", setNavDepth);
  window.setTimeout(setNavDepth, 0);
  window.setTimeout(setNavDepth, 250);
  window.requestAnimationFrame(setNavDepth);
});

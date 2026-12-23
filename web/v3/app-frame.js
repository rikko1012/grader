/* app-frame.js: see ui_v3.APP_PARTS. Runs only under html[data-app-feel]. */
(function () {
  'use strict';
  var root = document.documentElement;
  if (!window.ScoutV3 || !root.hasAttribute('data-app-feel')) return;
})();

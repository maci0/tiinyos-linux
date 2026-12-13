"use strict";

// Only patch a unique chunk. A split bundle needs review.
module.exports = function bundleAsset(files, stem, extension = ".js") {
  const prefix = stem + "-";
  const matches = files.filter(name => name.startsWith(prefix) && name.endsWith(extension) &&
    /^[\w-]{8}$/.test(name.slice(prefix.length, -extension.length)));
  if (matches.length === 1) return matches[0];
  console.warn("TiinyOS bundle:", stem, "expected one chunk, found", matches.length);
};

module.exports.rendererAdapters = function rendererAdapters(releases) {
  const store = require("./agent-store");
  const catalog = () => require("./store-catalog.json");
  return {
    "agent-artwork-source": source => store.adaptStoreArtwork(source, catalog()),
    "agent-store-entry": source => store.adaptStore(source, releases(), catalog().carousel),
    index: source => require("./model-store.js").adaptBadges(store.adaptSidebar(source, catalog())),
    "workspace-dashboard-view": require("./workspace-reads").adaptDashboardNavigation,
    "settings-row-arrow": store.adaptCatalogController,
  };
};

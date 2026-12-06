"use strict";

// Adjust the read budgets in the shipped TiinyOS 1.1.2 desktop hosts.
function adaptWorkspaceReads(source) {
  const edits = [
    // Wi-Fi discovery can report the new DHCP lease before the advertised Wi-Fi list changes.
    ["function endpointAddress(value, local) {", "function endpointAddress(value, local, effectiveIP) {"],
    ["return [...candidates.filter((endpoint) => endpoint.kind === preferredKind)",
      `if (value.local === local && value.reachable === true && value.device_ip === effectiveIP &&
        ipv4$1(effectiveIP) && candidates.some(endpoint => endpoint.address === effectiveIP)) return effectiveIP;
    return [...candidates.filter((endpoint) => endpoint.kind === preferredKind)`],
    ["endpointAddress(candidate, device.local)", "endpointAddress(candidate, device.local, effective.device_ip)"],
    // A like refresh that replaces a pending page read must publish its outcome.
    ['retainDirectory: true', 'retainDirectory: snapshot.directory.status === "ready"'],
    // Keep successful reads within the same authenticated source across short page visits.
    [`const existing = reads.get(route);
			if (existing?.completed) {
				reads.delete(route);
				return Promise.resolve(existing.completed.value);
			}`, `let existing = reads.get(route);
			if (existing?.completed) {
				const value = existing.completed.value, age = performance.now() - value.receivedAt;
				if (age >= 0 && age < primedDirectoryFreshnessMs) {
					existing.unseen = false;
					return Promise.resolve(value);
				}
				reads.delete(route);
				if (existing.unseen && route === "directory" && value.canonical.length) return Promise.resolve({...value, revalidate:true});
				existing = undefined;
			}`],
    ["if (outcome.ok && !attempt.observers.size && outcome.value.canonical.length) try {",
      "if (outcome.ok && !outcome.value.revalidate) try {"],
    ["if (retain && outcome.ok) attempt.completed = outcome;",
      "if (retain && outcome.ok) { attempt.completed = outcome; attempt.unseen = !attempt.observers.size; }"],
    ['kind: "categories",\n\t\t\tcanonical\n', 'kind: "categories",\n\t\t\treceivedAt: performance.now(),\n\t\t\tcanonical\n'],
    ["var storeReadRetryDelays = [\n\t1e3,\n\t2e3,\n\t3e3,\n\t4e3,\n\t5e3\n];", "var storeReadRetryDelays = [250];"],
    ["for (const delay of storeReadRetryDelays) try {",
      "const startedAt = performance.now();\n\t\tfor (const delay of storeReadRetryDelays) try {"],
    ["if (!canRetryRead(error) && !interrupted || signal.aborted || !current()) throw error;",
      "if (performance.now() - startedAt >= 1000 || error?.kind === 'timeout' || error?.httpStatus === 504 || !canRetryRead(error) && !interrupted || signal.aborted || !current()) throw error;"],
    // A page joining the prefetch gets the same retry and timeout handling as a direct read.
    ["const response = await requestDirectory(controller.signal);",
      "const response = await readWithRetry(controller.signal, isSourceCurrent ?? isCurrent, () => requestDirectory(controller.signal));"],
    ["if (!controller.signal.aborted) return response;\n\t\t\t\t} catch {}\n\t\t\t\tif (prime === attempt) prime = void 0;",
      "if (!controller.signal.aborted) return response;\n\t\t\t\t} catch (error) {\n\t\t\t\t\tif (prime === attempt) prime = void 0;\n\t\t\t\t\treturn {error};\n\t\t\t\t}\n\t\t\t\tif (prime === attempt) prime = void 0;"],
    ["if (response) {\n\t\t\t\t\tconst age = performance.now() - response.receivedAt;",
      "if (response && 'error' in response) throw response.error;\n\t\t\t\tif (response) {\n\t\t\t\t\tconst age = performance.now() - response.receivedAt;"],
    // Week navigation reuses recent results. Refresh invalidates just the week being read.
    ["let cache;\n\tconst scope = () =>", `const weeks = new Map();
    function visibleSnapshot(snapshot, grant) {
      if (!grant || options.metadata.isCurrent(grant)) return snapshot;
      return {...snapshot, agents:snapshot.agents.map(({name, total, models}) => ({name, total, models}))};
    }
    const scope = () =>`],
    ['if (weekly.status === "fulfilled" && applications.status === "fulfilled") cache = {',
      'if (weekly.status === "fulfilled" && applications.status === "fulfilled") weeks.set(flight.date, { metadataGrant:flight.metadataGrant,'],
    ["at: performance.now()\n\t\t\t};\n\t\t\treturn snapshot;",
      "at: performance.now()\n\t\t\t});\n\t\t\tif (weeks.size > 2) weeks.delete(weeks.keys().next().value);\n\t\t\treturn snapshot;"],
    ["if (cache && !matches(session, cache)) cache = void 0;",
      "for (const [week, entry] of weeks) if (!matches(session, entry) || performance.now() - entry.at >= 3e4) weeks.delete(week);\n\t\tif (refresh) weeks.delete(date);\n\t\tconst cache = weeks.get(date);"],
    ["if (!refresh && cache?.value.weekStart === date && performance.now() - cache.at < 3e4)", "if (cache)"],
    ["value: cache.value\n\t\t};\n\t\tlet flight", "value: visibleSnapshot(cache.value, cache.metadataGrant)\n\t\t};\n\t\tlet flight"],
    ["flight.leases.has(lease) ? {\n\t\t\t\tok: true,\n\t\t\t\tvalue", "flight.leases.has(lease) ? {\n\t\t\t\tok: true,\n\t\t\t\tvalue: visibleSnapshot(value, flight.metadataGrant)"],
    ["if (!session || cache && !matches(session, cache)) cache = void 0;",
      "for (const [date, entry] of weeks) if (!session || !matches(session, entry)) weeks.delete(date);"],
    ["cache = void 0;\n\t\t\tfor (const flight of flights) flight.controller.abort();",
      "weeks.clear();\n\t\t\tfor (const flight of flights) flight.controller.abort();"],
    // Let a stalled statistics section fail independently of a successful one.
    ["async function json(flight, url, short = false)", "async function json(flight, url, metadataSignal)"],
    ["const signal = short ? AbortSignal.any([flight.controller.signal, AbortSignal.timeout(2e3)]) : flight.controller.signal;",
      "const signal = AbortSignal.any(metadataSignal ? [flight.controller.signal, metadataSignal, AbortSignal.timeout(2000)] : [flight.controller.signal, AbortSignal.timeout(5000)]);"],
    // Keep enrichment parallel for populated weeks and release it when there are no rows to decorate.
    ["let metadataGrant;\n\t\tasync function metadata()", "const metadataStop = new AbortController();\n\t\tasync function metadata()"],
    ["metadataGrant = result;", "flight.metadataGrant = result;"],
    ["!snapshot || metadataGrant?.ok && !options.metadata.isCurrent(metadataGrant)", "!snapshot"],
    ["const deadline = new AbortController(), timer = setTimeout(() => deadline.abort(), 2e3);",
      "const deadline = metadataStop, timer = setTimeout(() => deadline.abort(), 2e3);"],
    ['"http://agent-services.api.tiiny") + path, true);', '"http://agent-services.api.tiiny") + path, metadataStop.signal);'],
    ["const [weekly, applications, meta] = await Promise.allSettled([",
      "const enrichment = metadata().catch(() => undefined);\n\t\t\tconst [weekly, applications] = await Promise.allSettled(["],
    ["})),\n\t\t\t\tmetadata()\n\t\t\t]);", "}))\n\t\t\t]);"],
    ['const app = meta.status === "fulfilled" ? object$6(meta.value)?.app : void 0;',
      'const app = applications.status === "fulfilled" && applications.value.rows.length ? object$6(await enrichment)?.app : undefined;\n\t\t\tif (!current(flight)) throw new Error("Dashboard authorization retired.");'],
    ["return snapshot;\n\t\t} finally {\n\t\t\tclearTimeout(timeout);", "return snapshot;\n\t\t} finally {\n\t\t\tmetadataStop.abort();\n\t\t\tclearTimeout(timeout);"],
    // Dashboard and Store refer to the same publisher-hosted icons.
    ['url.protocol === "https:" && ["files.tiinycdn.com", "tiiny-agent-store-preview-public.tiiny.cloud"].includes(url.hostname) && !url.port',
      'publicAgentAssetOrigin(url)'],
    ["\ttry {\n\t\tconst bounded = AbortSignal.any([signal, AbortSignal.timeout(2e3)]);\n\t\tconst response = await request(url.href, {",
      `	const bundled = publicAgentAssetOrigin(url) ? await module.linuxDashboardArtwork(value) : undefined;
	if (!current()) return;
	if (bundled && /^\\/aibox-app\\/blobs\\/desktop-releases\\/[0-9a-f]{64}\\//.test(url.pathname)) return bundled;
	const image = signal.aborted ? undefined : await readRemoteDashboardArtwork(url, request, signal, current);
	return current() ? image ?? bundled : undefined;
}
async function readRemoteDashboardArtwork(url, request, signal, current) {
	try {
		const bounded = AbortSignal.any([signal, AbortSignal.timeout(2e3)]);
		const response = await request(url.href, {`],
    ["const decorate = async (agent, index) => {",
      "const artworkSignal = AbortSignal.any([flight.controller.signal, AbortSignal.timeout(1000)]);\n\t\t\tconst decorate = async (agent, index) => {"],
    ["index < 20 ? await readDashboardArtwork(remote, request, flight.controller.signal, () => current(flight))",
      "index < 20 ? await readDashboardArtwork(remote, request, artworkSignal, () => current(flight))"],
  ];
  for (const [before, after] of edits) {
    if (source.split(before).length !== 2) throw Error("Unrecognized Model Store or Dashboard reader");
    source = source.replace(before, () => after);
  }
  return source;
}

function adaptDashboardNavigation(source) {
  const edits = [
    ["u(r(e,i.revision)),p(!0)", "u(r(e,i.revision)),p(!1)"],
    // Keep one slot for the newly selected week while a cancelled IPC read finishes.
    ["function p(t=!1){if(!a||o)return;if(l){c=!0,u({...i,pending:!0});return}",
      `let draining;
      function p(t=!1){
        if(!a||o)return;
        if(l){
          if(draining||!l.controller.signal.aborted){l.refresh=t;c=true;u({...i,pending:true});return}
          draining=l;
        }`],
    ['!v&&(0,N.jsxs)(`div`,{className:`dashboard-chart-footer`,children:[(0,N.jsxs)',
      '(0,N.jsxs)(`div`,{className:`dashboard-chart-footer`,children:[!v&&(0,N.jsxs)'],
    ['className:`dashboard-skeleton-footer`,children:[(0,N.jsx)(`i`,{}),(0,N.jsx)(`i`,{})]',
      'className:`dashboard-skeleton-footer`,children:[(0,N.jsx)(`i`,{}),(0,N.jsx)(`button`,{type:`button`,className:`dashboard-refresh dashboard-refresh-footer`,"aria-label":$.text(`refreshAll`),onClick:r,children:$.text(`refresh`)})]'],
    ["n.read().pending||(t.current?.refresh(),n.refresh())", "if(!n.read().pending)t.current?.refresh();n.refresh()"],
    ["m={controller:new AbortController,generation:++s}", "m={controller:new AbortController,generation:++s,refresh:t}"],
    ['refresh(){o||!a||i.pending||(l?[i.week.state,i.agents.state].some(e=>e===`failed`||e===`stale`)&&(++s,l.controller.abort(),c=!0,u({...i,pending:!0})):p(!0))}',
      `refresh(){
        if(o||!a||i.pending&&l?.refresh)return;
        if(l&&!l.controller.signal.aborted){++s;l.controller.abort()}
        p(true);
      }`],
    ["l===m&&(l=void 0,c&&a&&!o&&p(!0))", `if(draining===m){
        draining=undefined;
        if(c&&l?.controller.signal.aborted)p(l.refresh);
      }else if(l===m){
        l=undefined;
        if(c)p(m.refresh);
      }`],
  ];
  for (const [before,after] of edits) {
    if (source.split(before).length !== 2) throw Error("Unrecognized Dashboard week navigation");
    source = source.replace(before,after);
  }
  return source;
}

module.exports = {adaptWorkspaceReads, adaptDashboardNavigation};

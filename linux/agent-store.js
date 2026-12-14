// Adapt the TiinyOS 1.1.2 desktop catalog component.
const fs = require("node:fs");
const path = require("node:path");
const {createHash} = require("node:crypto");

// The desktop protocol serves bundled rasters under /assets/.
function bundledAssetPath(reference) {
  const match = /^\/assets\/tiiny-linux-([a-z0-9-]+)\.(png|webp)$/.exec(reference);
  if (match) return path.join(__dirname, match[2] === "png" ? "agent-icons" : "agent-previews", match[1] + "." + match[2]);
}

function catalogArtwork(reference) {
  if (!reference) return;
  const digest = createHash("sha256").update(reference).digest("hex");
  const asset = "/assets/tiiny-linux-catalog-" + digest + ".webp";
  if (fs.existsSync(bundledAssetPath(asset))) return asset;
}

async function bundledDashboardIcon(reference) {
  const asset = catalogArtwork(reference);
  if (!asset) return;
  try {
    const bytes = await fs.promises.readFile(bundledAssetPath(asset));
    if (bytes.length <= 393216 && bytes.toString("ascii", 0, 4) === "RIFF" && bytes.toString("ascii", 8, 12) === "WEBP")
      return "data:image/webp;base64," + bytes.toString("base64");
  } catch { /* The live catalog can still supply missing artwork. */ }
}

function adaptStoreArtwork(source, catalog) {
  const references = new Set();
  for (const app of catalog.app) {
    for (const ref of [app.icon, app.small_icon, ...(app.header_pictures ?? []),
      ...(app.platforms ?? []).map(p => p.auther_avator)]) {
      if (ref) references.add(ref);
    }
  }
  const assets = [...references].map(ref => [ref, catalogArtwork(ref)]).filter(([,asset]) => asset);
  // The image lease replaces the placeholder when the original is ready.
  const render = '):a?(0,l.jsx)(`span`,{"aria-hidden":`true`,className:`agent-artwork-fallback`';
  const open = 'disabled:!r,"aria-label":a.text(`openScreenshot`,{n:_+1})';
  if (source.split(render).length !== 2 || source.split(open).length !== 2) throw Error("Unrecognized TiinyOS catalog artwork");
  return source.replace(render, '):i&&linuxArtworkFiles.has(p)?(0,l.jsx)(`img`,{src:linuxArtworkFiles.get(p),alt:"",loading:"lazy",draggable:false}'+render)
    .replace(open, open.replace('!r','!r&&!linuxArtworkFiles.has(e.screenshots[_])')) +
    "\nconst linuxArtworkFiles=new Map(" + JSON.stringify(assets) + ");";
}

const agents = {
  "tiiny-meeting": ["TiinyMeeting"],
  "tiiny-studio": ["Tiiny Studio", "Create and edit media with models on your Tiiny Pocket.", "thezolon"],
  opencode: ["opencode"],
  pi: ["Pi"],
  goose: ["Goose"],
  cline: ["Cline"],
  "oh-my-pi": ["Oh My Pi", "A terminal coding agent for working on a codebase.", "can1357"],
  gauntlet: ["Gauntlet", "Run coding-agent reviews on a Git repository.", "maci0"],
  microagent: ["Microagent", "Work on code with a terminal agent.", "maci0"],
  tradingagents: ["TradingAgents", "Research financial markets with a team of agents.", "Tauric Research"],
  decepticon: ["Decepticon", "Run autonomous red-team engagements from the terminal against targets you are authorized to test.", "BitterSecurity"],
  zcode: ["ZCode", "Work with a coding agent in a desktop workspace.", "Z.ai"],
  "craft-anything": ["Craft Anything", "Create images and video with generative AI tools.", "Storytold"],
  learnharness: ["LearnHarness", "Learn through adaptive lessons and practice. A knowledge graph tracks what you understand across sessions.", "Amos Blomqvist"],
  genoffice: ["GenOffice", "Create documents, spreadsheets, and presentations.", "Genspark"],
  coopanion: ["Coopanion", "Work alongside a desktop AI companion.", "Pal AI Lab"],
  hermes: ["Hermes Agent", "A personal agent with memory and reusable skills.", "Nous Research"],
  memmy: ["Memmy CLI", "Work with a memory-enabled assistant from the terminal.", "MemTensor"],
};

// Tiiny's native adapter ignores ASCII spaces, hyphens, and case for these agents.
function linuxAdapterId(id) {
  return id.replaceAll(" ", "").replaceAll("-", "").toLowerCase();
}

function findStoreCard(cards, id, releases) {
  const exact = cards.find(card => card.id === id);
  if (exact) return exact;
  const key = linuxAdapterId(id);
  if (releases.some(release => linuxAdapterId(release.id) === key))
    return cards.find(card => linuxAdapterId(card.id) === key);
}

function linuxStorePlatform(app, version) {
  const linux = app?.platforms.filter(p => ["linux-x64", "linux-amd64", "linux-x86_64", "linux-x86-64"].includes(p.name));
  if (linux?.length === 1 && (version === undefined || linux[0].version === version)) return linux[0];
}

function linuxPromotions(slides) {
  const internalOrigin = "http://10.77.61.68:9999";
  const images = new Set(slides.map(slide => slide.image));
  return slides.map(slide => {
    if (!slide.image.startsWith(internalOrigin + "/aibox-app/blobs/") || /[?#]/.test(slide.image)) return slide;
    const path = slide.image.slice(internalOrigin.length);
    for (const origin of ["https://files.tiinycdn.com", "https://tiiny-agent-store-public.tiiny.cloud"]) {
      if (images.has(origin + path)) return {...slide, image:origin + path};
    }
    return slide;
  });
}

function linuxPromotionPort(source) {
  return {async acquire(reference, use, signal, ...options) {
    const cached = linuxPromotionFiles.get(reference);
    try {
      const lease = await source?.acquire(reference, use, signal, ...options);
      if (lease) return lease;
    } catch (error) { if (!cached) throw error; }
    if (cached && !signal.aborted) return {src:cached,release(){},updateVisibility(){}};
  }};
}

// Run inside the shipped renderer so refreshed icons use its normal artwork cache.
function LinuxStoreIcon({app, ...props}) {
  if (!app.linuxIcon) return X.jsx(G, props);
  const bundled = linuxArtwork(app);
  if (!props.reference || (linuxAdapterId(app.id) === "craftanything" &&
    (props.reference.endsWith("/735fede761bf4c6c776a9a772b1ef2982861e3e7cdbf45649191b695a5927559.png") ||
     props.reference.endsWith("/07220ca33032f512a0de7a6a04c6270ddb63242146191df35c18133034ed244e.png")))) return bundled;
  return X.jsx(G, {...props, fallback:undefined, placeholder:bundled});
}

// In the renderer, prefer a live listing that supports Linux.
function mergeLinuxAgents(apps, visible, releases, inventory, downloads, nativeOffer) {
  // Keep each publisher slot when its Linux launcher supplies the visible card.
  const result = apps.map(app => app.platforms.some(p => p.name === "web") || !visible || visible(app) ? app : null);
  const studio = apps.findIndex(app => app.id === "wa-tiinystudio" && app.name === "Tiiny Studio");
  if (result[studio] && releases.some(release => release.linuxAgent === "tiiny-studio"))
    result[studio] = {...result[studio], name:"Tiiny Studio (Web)"};
  for (const release of releases) {
    const match = findStoreCard(apps, release.id, releases);
    const index = apps.indexOf(match);
    const managed = inventory?.find(row => linuxAdapterId(row.catalogId) === linuxAdapterId(release.id));
    const offered = !match?.comingSoon && linuxStorePlatform(match);
    const savedTransfer = downloads?.some(task => task.linuxAgent === release.linuxAgent &&
      (task.phase === "paused" || task.phase === "cancelling"));
    if (managed && !managed.installing && !managed.incompleteRemoval && !savedTransfer &&
        offered?.version && offered.version !== (release.version ?? release.platforms?.[0]?.version) &&
        nativeOffer?.(match, offered.version)) {
      result[index] = {...match, linuxAgent:release.linuxAgent, linuxIcon:release.linuxIcon, catalogBacked:true, nativeLinuxOffer:true};
      continue;
    }
    if (release.catalogOnly) {
      const platform = offered?.version === release.version ? offered : undefined;
      const installedPlatform = release.installedDetails?.platforms[0];
      if (!platform && !(installedPlatform && (managed || savedTransfer))) continue;
      let details = match;
      if (!platform) details = {...release.installedDetails, ...match, platforms:[installedPlatform], comingSoon:false};
      else if (!platform.kind && installedPlatform?.kind && platform.downloadBytes === installedPlatform.downloadBytes)
        details = {...match, platforms:match.platforms.map(p => p === platform ? {...p, kind:installedPlatform.kind} : p)};
      const card = {...details, linuxAgent:release.linuxAgent, linuxIcon:release.linuxIcon, catalogBacked:!!match, catalogOnly:!!platform};
      if (release.transfer && (platform || installedPlatform).downloadBytes === release.transfer.archiveBytes)
        card.linuxDownloadBytes = release.transfer.totalBytes;
      if (index >= 0) result[index] = card;
      else result.push(card);
      continue;
    }
    if (result[index] && !managed) {
      // The square Store tile crops the published Craft Anything wordmark.
      if (release.linuxAgent === "craft-anything") result[index] = {...match, linuxIcon:release.linuxIcon};
      continue;
    }
    const listing = match ?? release.packagedDetails;
    const publisher = listing?.platforms?.[0];
    const sharedPublisher = publisher?.authors?.length && listing.platforms.every(p =>
      p.authors?.join(", ") === publisher.authors.join(", ") && p.authorAvatar === publisher.authorAvatar);
    const card = {
      defaultModels: [], runtimePlatform: "Linux",
      ...release, ...listing, linuxAgent: release.linuxAgent, linuxIcon: release.linuxIcon,
      screenshots: listing?.screenshots?.length ? listing.screenshots : release.screenshots,
      tags: listing?.tags?.length ? listing.tags : release.tags,
      catalogBacked: !!match, platforms: sharedPublisher
        ? release.platforms.map(p => ({...p, authors:publisher.authors, authorAvatar:publisher.authorAvatar}))
        : release.platforms,
      ...(managed && {comingSoon:false}),
    };
    if (index < 0) result.push(card);
    else result[index] = card;
  }
  return result.filter(Boolean);
}

function adaptStore(source, releases, promotions = []) {
  const bannerFiles = promotions.map(({image}) => [image,catalogArtwork(image)]).filter(([,file]) => file);
  const changes = [
    ["function Se({promotions:e,icons:t,artwork:n,active:r,reducedMotion:i,surface:a,resolveTarget:o,openTarget:s}){let c=",
      "function Se({promotions:slides,icons:t,artwork:source,active:r,reducedMotion:i,surface:a,resolveTarget:o,openTarget:s}){let n=Y.useMemo(()=>linuxPromotionPort(source),[source]),e=Y.useMemo(()=>linuxPromotions(slides),[slides]),c="],
    ["P=N&&e[(N.index+O-1)%O]?.image,F=N&&e[(N.index+1)%O]?.image,I=a===`desktop`,", "I=a===`desktop`,"],
    ["z=I&&O>1&&N,", `cachedBanner=r&&!R&&N?.index!==k&&linuxPromotionFiles.get(A),
      visibleIndex=cachedBanner?k:N?.index,
      P=e[(visibleIndex+O-1)%O]?.image,F=e[(visibleIndex+1)%O]?.image,
      z=I&&O>1&&visibleIndex!==undefined,`],
    ["H=xe(z?n:void 0,", "H=xe(M&&z?n:void 0,"],
    ["s=a?.lease.src??(o?.port===n?o?.src:void 0),c=r?", "s=a?.lease.src??(o?.port===n?o?.src:void 0)??linuxPromotionFiles.get(t),c=r?"],
    ["O<2||i||E?.request!==v)return;let e=I&&N?N.index:k", "O<2||i||E?.request!==v&&!cachedBanner)return;let e=I?(visibleIndex??k):k"],
    ["[M,m,g,O,i,E,v,I,N,k]", "[M,m,g,O,i,E,v,I,visibleIndex,cachedBanner,k]"],
    ["let re=I&&N&&o?.(e[N.index]?.link),ie=N&&(0,X.jsx)(`img`,{src:N.lease.src",
      "let re=I&&visibleIndex!==undefined&&o?.(e[visibleIndex]?.link),ie=(N||cachedBanner)&&(0,X.jsx)(`img`,{src:cachedBanner||N.lease.src"],
    ["function U(e){I&&N&&E?.request!==v||", "function U(e){if(!R&&linuxPromotionFiles.has(A)&&(N?.index!==k||E?.request!==v)){y(t=>({index:(t.index+O+e)%O}));return}I&&N&&E?.request!==v||"],
    ["onSidebarBack:_}){let v=", "onSidebarBack:_}){const linuxDownloads=useLinuxDownloads(Y),linuxInventory=useLinuxInventory(Y,linuxDownloads);let v="],
    ["installedBadge:o?.installedBadge", "installedBadge:app=>linuxInstalled(linuxInventory,app)?linuxInstalledBadge():o?.installedBadge?.(app)"],
    ["V.find(e=>e.id===b.catalogId)", "findStoreCard(V,b.catalogId,linuxReleases)"],
    ["let e=V.find(e=>e.id===p.catalogId&&!e.comingSoon);if(!e)return", "let e=findStoreCard(V,p.catalogId,linuxReleases);if(!e||e.comingSoon)return"],

    ["y.catalog.apps.filter(e=>e.platforms.some(e=>e.name===`web`)||!B||B(e))",
      "mergeLinuxAgents(y.catalog.apps,B,linuxReleases,linuxInventory,linuxDownloads,o?.nativeOffer)"],
    ["mergeLinuxAgents(y.catalog.apps,B,linuxReleases,linuxInventory,linuxDownloads,o?.nativeOffer):[],[y.catalog,t,B]", "mergeLinuxAgents(y.catalog.apps,B,linuxReleases,linuxInventory,linuxDownloads,o?.nativeOffer):t===`desktop`&&!y.retired?mergeLinuxAgents([],B,linuxReleases,linuxInventory,linuxDownloads):[],[y.catalog,y.retired,t,B,linuxInventory,linuxDownloads,o?.nativeOffer]"],
    ["nativeVisible:u,identityMeta:", `nativeVisible:u,nativeOffer:(app,version)=>{
      const native=o(app);
      if(native?.availability!=="available" || native.version && native.version!==version)return false;
      const task=me(t.state.snapshot.tasks,native.id);
      return native.canGet || native.canOpen || native.installed.status==="present" || nativeTransferActive(task);
    },identityMeta:`],
    ["(y.catalog||t===`web`)", "(y.catalog||V.length||t===`web`)"],
    [",ve=y.catalog&&", ',partialStore=_e&&t==="desktop"&&V.length>0&&["unavailable","timeout","busy"].includes(y.issue),ve=y.catalog&&'],
    [":_e?(0,X.jsxs)", ":_e&&!partialStore?(0,X.jsxs)"],
    ["children:ve}):(0,X.jsx)(O,{})", `children:ve}):partialStore?q?null:X.jsxs("div",{
      className:"agent-store-refresh agent-store-service-status",role:"status",children:[
        W.text("serviceUnavailable"),X.jsx(s,{variant:"secondary",onClick:v.refresh,children:"Retry"})]}):(0,X.jsx)(O,{})`],
    ["(0,X.jsx)(`span`,{children:W.text(`serviceHelp`)})", "(0,X.jsx)(`span`,{children:W.text(`serviceHelp`)}),t===`desktop`&&X.jsx(s,{variant:'secondary',onClick:v.refresh,children:'Retry'})"],
    ["ref:F,hidden:q,inert:q,children:[y.catalog?", "ref:F,hidden:q,inert:q,children:[y.catalog||V.length?"],
    // Device catalog refresh can take 30 seconds. Displayed cards remain usable.
    ["y.pending&&y.catalog&&", "t!==`desktop`&&y.pending&&y.catalog&&"],
    ["o?.community?.(H)", "(!H.linuxAgent||H.catalogBacked)&&o?.community?.(H)"],
    ["catalogCount:e.catalogLikes,icon:o", "catalogCount:e.catalogLikes,local:!!e.linuxAgent,icon:o"],
    ["catalogCount:H.catalogLikes,icon:n.detailHeart", "catalogCount:H.catalogLikes,local:!!H.linuxAgent,icon:n.detailHeart"],
    ["function Ce({agentId:e,counts:t,catalogCount:n,icon:r,surface:i})", "function Ce({agentId:e,counts:t,catalogCount:n,local,icon:r,surface:i})"],
    ["if(s===void 0)return null;let c=", "if(s===void 0&&!local)return null;const label=s===void 0?'Tiiny has no published like count for this agent':undefined;let c="],
    ["(0,X.jsxs)(`small`,{children:[c,s]}):(0,X.jsxs)(`span`,{children:[c,s]})", "(0,X.jsxs)(`small`,{title:label,'aria-label':label,children:[c,s??'—']}):(0,X.jsxs)(`span`,{title:label,'aria-label':label,children:[c,s??'—']})"],
    ["o.actions?.(H)", "o.actions?.(H,linuxInventory,linuxDownloads.find(task=>task.linuxAgent===H.linuxAgent))"],
    ["o.feedback?.(H)", "o.feedback?.(H,linuxInventory)"],
    ["actions:t=>u(t)?o(t)?a?.actions?.(t):l(t)?d(t):e.actions?.(t):null",
      "actions:(app,inventory,task)=>task?.phase==='paused'||task?.phase==='cancelling'||localActions(app,inventory)?linuxAction(app,inventory,task):u(app)?o(app)?linuxNativeActions(app,inventory,o(app),t.state,a?.actions?.(app)):l(app)?d(app):e.actions?.(app):null"],
    ["feedback:t=>o(t)||l(t)||r(t)?", "feedback:(t,inventory)=>localActions(t,inventory)?(t.catalogBacked?i(t):null):o(t)||l(t)||r(t)?"],
    ["function d(e){let r=n===null", "function localActions(app,inventory){return app.linuxAgent&&linuxOwnsActions(app,inventory,o(app),t?.state)}function d(e){let r=n===null"],
    ["identityMeta:(t,n)=>{let r=(", 'identityMeta:(t,n)=>{let r=t.linuxDownloadBytes?Q(t.linuxDownloadBytes):t.linuxAgent&&!t.catalogOnly&&!t.nativeLinuxOffer?(Q(n?.downloadBytes)??"Source installer"):('],
    ["(0,X.jsx)(ie,{app:H,surface:t,icons:n,artwork:P", "(!H.linuxAgent||H.screenshots.length>0)&&(0,X.jsx)(ie,{app:H,surface:t,icons:n,artwork:linuxPreviewPort(H,P)"],
    ["initialIndex:U.index,artwork:P", "initialIndex:U.index,artwork:linuxPreviewPort(H,P)"],
    ["(0,X.jsx)(G,{reference:e.icon??e.smallIcon,alternate:t===", "(0,X.jsx)(LinuxStoreIcon,{app:e,reference:e.icon??e.smallIcon,alternate:t==="],
    ["(0,X.jsx)(G,{reference:H.icon??H.smallIcon", "(0,X.jsx)(LinuxStoreIcon,{app:H,reference:H.icon??H.smallIcon"],
    ["(e.icon??e.smallIcon)&&(0,X.jsx)(G,{reference:e.icon??e.smallIcon", "(e.linuxIcon||e.icon||e.smallIcon)&&(0,X.jsx)(LinuxStoreIcon,{app:e,reference:e.icon??e.smallIcon"],
    ["(0,X.jsx)(G,{reference:a??i,use:`icon`,port:n,active:r,placeholder:o})",
      "e.linuxIcon&&!a?(0,X.jsx)(LinuxStoreIcon,{app:e,reference:i,use:`icon`,port:n,active:r}):(0,X.jsx)(G,{reference:a??i,use:`icon`,port:e.linuxAgent&&a?.startsWith('/assets/tiiny-linux-')?bundledPreviews:n,active:r,placeholder:e.linuxIcon?linuxArtwork(e):o})"],
  ];
  for (const [before, after] of changes) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS Agent Store component");
    source = source.replace(before, () => after);
  }
  return source + "\n" + useLinuxDownloads.toString() + "\n" + useLinuxInventory.toString() + "\n" + linuxInstalled.toString() + "\n" + linuxAction.toString() + "\n" + linuxOwnsActions.toString() + "\n" + linuxNativeActions.toString() + "\n" + nativeTransferActive.toString() + "\n" + nativeActionBusy.toString() +
    "\nfunction linuxInstalledBadge(){return X.jsx(pe,{})}" + "\n" + linuxAdapterId.toString() + "\n" + findStoreCard.toString() + "\n" + linuxStorePlatform.toString() + "\n" + mergeLinuxAgents.toString() +
    "\n" + LinuxStoreIcon.toString() + "\nfunction linuxArtwork(app){return X.jsx('span',{className:'agent-artwork',children:X.jsx('img',{src:app.linuxIcon,alt:'',draggable:false})})}" +
    "\nconst bundledPreviews={resume(){},async acquire(src,use,signal){if(!signal.aborted&&/^\\/assets\\/tiiny-linux-[a-z0-9-]+\\.webp$/.test(src))return {src,release(){},updateVisibility(){}}}};" +
    "\nfunction linuxPreviewPort(app,standard){return app.linuxAgent&&app.screenshots[0]?.startsWith('/assets/tiiny-linux-')?bundledPreviews:standard}" +
    "\n" + linuxPromotions.toString() + "\n" + linuxPromotionPort.toString() +
    "\nconst linuxPromotionFiles=new Map(" + JSON.stringify(bannerFiles) + ");\nconst linuxReleases=" + JSON.stringify(releases) + ";";
}

function isTerminalAgent(key) {
  return ["opencode", "pi", "oh-my-pi", "gauntlet", "microagent", "tradingagents", "decepticon", "memmy"].includes(key);
}

// curl separates progress lines with carriage returns. Pipe reads can split a line.
function trackLinuxDownload(stream, publish, resumeProgress) {
  let partial = "", status, phase, awaitingResumeProgress = false;
  let lastPercent = resumeProgress;
  let offset = 0, size = 1, total = 1;
  stream.on("data", chunk => {
    const lines = (partial + chunk.toString()).split(/[\r\n]/);
    partial = lines.pop().slice(-256);
    for (const line of lines) {
      let next, percent;
      if (line === "tiiny-install-wait" && !phase) { next = "Waiting for another installation…"; phase = "queued"; percent = lastPercent; }
      else if (line === "tiiny-download-start" && (!phase || phase === "queued")) {
        next = resumeProgress === undefined ? "Downloading…" : "Resuming download…";
        phase = "downloading";
        percent = lastPercent;
      } else if (line === "tiiny-download-resume" && phase === "downloading") {
        awaitingResumeProgress = true;
        next = "Resuming download…";
        percent = lastPercent;
      } else if (phase === "downloading" && (line === "tiiny-download-restart" ||
          line === "tiiny-download-fresh-part" && lastPercent > Math.floor(offset * 100 / total))) {
        awaitingResumeProgress = false;
        percent = Math.floor(offset * 100 / total);
        next = "Restarting download…";
      } else if (line === "tiiny-download-verify" && (!phase || phase === "queued" || phase === "downloading")) { next = "Verifying…"; phase = "verifying"; }
      else if (line === "tiiny-download-install" && phase === "verifying") { next = "Installing…"; phase = "installing"; }
      else if (phase === "downloading") {
        const range = /^tiiny-download-range (\d+) (\d+) (\d+)$/.exec(line);
        if (range) {
          [offset, size, total] = range.slice(1).map(Number);
          awaitingResumeProgress = false;
          continue;
        }
        const match = /^[ #]*\s(\d{1,3})(?:\.\d+)?%\s*$/.exec(line);
        if (!match || Number(match[1]) > 100) continue;
        // curl can print 100% for the saved prefix before it receives the range headers.
        if (awaitingResumeProgress && Number(match[1]) === 100) continue;
        awaitingResumeProgress = false;
        percent = Math.floor((offset * 100 + size * Number(match[1])) / total);
        if (percent < lastPercent) continue;
        next = "Downloading " + percent + "%";
      } else continue;
      if (next !== status || percent !== lastPercent) {
        lastPercent = percent;
        status = next;
        publish(status, phase, percent);
      }
    }
  });
}

// agents.sh monitors this pipe until the Store authorizes verification.
function superviseLinuxDownload(child, publish, resumeProgress) {
  let cancellable = false, cancelled = false, canPause = false, pausing = false, lastPercent;
  child.stdin.on("error", error => {
    if (error.code !== "EPIPE") console.error("Agent download control:", error.message);
  });
  trackLinuxDownload(child.stderr, (label, phase, percent) => {
    if (cancelled || pausing) return;
    canPause = phase === "downloading";
    lastPercent = percent;
    if (phase === "queued" || phase === "downloading") cancellable = true;
    if (phase === "verifying") {
      cancellable = false;
      child.stdin.end("verify\n");
    }
    publish(label, phase, percent);
  }, resumeProgress);
  return {
    get cancellable() { return cancellable && child.exitCode === null && child.signalCode === null; },
    get cancelled() { return cancelled; },
    get pausing() { return pausing; },
    pause() {
      if (!canPause || !this.cancellable) return;
      pausing = true;
      cancellable = false;
      child.stdin.end("pause\n" + (lastPercent ?? "") + "\n");
      publish("Pausing…", "pausing", lastPercent);
    },
    cancel() {
      if (!cancellable || child.exitCode !== null || child.signalCode !== null) return;
      cancelled = true;
      cancellable = false;
      child.stdin.end("cancel\n");
      publish("Cancelling…", "cancelling");
    },
  };
}

// Keep at most one recent transfer per locally supported agent per desktop session.
function createLinuxDownloads(publish) {
  const tasks = new Map();
  let revision = 0;
  const snapshot = () => ({revision, tasks:[...tasks.values()]});
  function changed() {
    revision++;
    publish(snapshot());
  }
  return {
    snapshot,
    get: name => tasks.get(name),
    markRead(name, id) {
      const task = tasks.get(name);
      if (task?.id === id && task?.unread) {
        tasks.set(name, {...task, unread:false});
        changed();
      }
    },
    update(name, op, status, phase, progress) {
      op.progress = status;
      op.phase = phase;
      tasks.set(name, {id:op.id, agentId:linuxCatalogId(name), linuxAgent:name, label:agents[name][0],
        deviceId:op.deviceId, installIdentity:op.installIdentity,
        createdAt:op.createdAt, phase, status, progress, canCancel:phase === "paused" || !!op.transfer?.cancellable,
        canResume:phase === "paused", canPause:phase === "downloading" && !!op.transfer?.cancellable, unread:phase === "ready"});
      changed();
    },
    remove(name) {
      if (tasks.delete(name)) changed();
    },
  };
}

function linuxPreviousPull(task, status) {
  const updated = Date.parse(status?.updatedAt);
  if (!Number.isFinite(updated)) return false;
  const before = task.beforeGet;
  if (before) {
    if (before.updatedAt !== status.updatedAt || before.status !== status.status ||
        before.serviceId !== status.serviceId || before.version !== status.version) return false;
    if (["completed","cancelled","failed","error"].includes(status.status)) return true;
  }
  // Allow clock skew when age alone identifies a previous pull.
  return updated < task.view.createdAt - 5 * 60 * 1000;
}

function linuxStalePull(task, status, rows, found) {
  return !task.stream && !!rows && !found && (task.view.transferFailure === "download-failed" ||
    linuxPreviousPull(task, status));
}

// The controller owns the current scope, visibility and abort signal for both reads.
function adaptCatalogController(source) {
  const changes = [
    ["function g(i){if(!m()||!c||o)return;", `let readingFresh=false,displayPending=false,displayRead=0;
      function refreshDisplay(){
        if(!m()) return;
        if(!c || o && !readingFresh){ displayPending=true; return; }
        displayPending=false;
        if(!o){ g(false,true); return; }
        const flight=o, read=++displayRead;
        r.read(false,flight.signal).then(result=>{
          if(o!==flight || flight.signal.aborted || !m() || !c) return;
          if(!result.ok){ if(t(result.error)) p(); return; }
          if(read!==displayRead) return;
          const catalog=e(a.catalog,result.value);
          if(catalog!==a.catalog) h({...a,catalog});
        },()=>{});
      }
      function g(i,displayOnly=false){if(!m()||!c||o)return;readingFresh=i;`],
    ["r.read(i,s.signal).then(l,()=>l(n(`unavailable`)))", "r.read(i,s.signal).then(l,()=>l(n(`unavailable`))),i&&displayPending&&refreshDisplay()"],
    ["!i&&n.refresh&&g(!0)", "!i&&!displayOnly&&n.refresh&&g(!0),displayPending&&refreshDisplay()"],
    [":h({...a,pending:!1,issue:n.error})", `:displayPending?(displayPending=false,g(false,displayOnly)):h({...a,pending:!1,issue:n.error})`],
    ["start(){l||(l=!0,g(!1))}", "start(){l||(l=!0,r.subscribeVisibility&&window.addEventListener('tiiny-linux:catalog-changed',refreshDisplay),g(!1))}"],
    ["function p(){if(s)return;s=!0;", "function p(){if(s)return;s=!0;if(l&&r.subscribeVisibility)window.removeEventListener('tiiny-linux:catalog-changed',refreshDisplay);"],
    ["else if(l&&(!a.catalog||u||a.issue)){let e=!!a.catalog;u=!1,g(e)}",
     "else if(l&&(!a.catalog||u||a.issue)){let e=!!a.catalog;u=!1,g(e)}else if(l&&displayPending)refreshDisplay()"],
  ];
  for (const [before, after] of changes) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS catalog controller");
    source = source.replace(before, () => after);
  }
  return source;
}

// Keep the desktop's scoped display cache when the PC serves an offline catalog.
function adaptCatalogDisplay(source, catalogPath) {
  const response = "}).then((response) => options.pcServiceOrigin ? pcServiceResponse(response, endpoint, url) : response);";
  const owner = "\n\t\t}\n\t}, [operation]);\n\tfunction publishCatalog(catalog) {";
  const changes = [
    ["let nativeAccessLost = false;", "let nativeAccessLost = false; const checkedSessions = new WeakSet();"],
    ["const accessLost = !result.ok && agentCatalogAccessLost(result.error);", `const accessLost = !result.ok && agentCatalogAccessLost(result.error);
      const bound = flight.episode.authority.session;
      if (bound && result.ok) checkedSessions.delete(bound);
      if (bound && result.error === "unauthenticated" && !checkedSessions.has(bound)) {
        checkedSessions.add(bound);
        queueMicrotask(() => {
          if (current(flight.episode) && nativeAccessLost) options.entry.verifySession?.(bound);
        });
      }`],
    [response + owner, `}).then(response => {
      if (options.pcServiceOrigin && response.url === endpoint && !response.redirected &&
          response.headers.get("x-pc-service-response-source") === "pc-service") {
        const source = response.headers.get("x-tiiny-catalog-source");
        if (["publisher","snapshot","packaged"].includes(source)) flight.linuxCatalogSource = source;
      }
      return options.pcServiceOrigin ? pcServiceResponse(response, endpoint, url) : response;
    });` + owner.replace("function publishCatalog(catalog) {", `let displayFallback, lastLiveCatalog;
    function publishCatalog(catalog, fallback) {
      const order = ["packaged","snapshot","saved","publisher"];
      if (display && fallback && (!displayFallback || order.indexOf(fallback) < order.indexOf(displayFallback))) return;
      displayFallback = fallback;`)],
    ["display = nextDisplay;", "const replaced = !!display; display = nextDisplay;"],
    ["artworkTokens = next;\n\t\tnotifyArtwork();", "artworkTokens = next;\n\t\tnotifyArtwork();\n\t\tif (replaced) module.linuxCatalogChanged?.();"],
    ["catalogCache = cached;", "catalogCache = {...cached, catalog}; if (!flight.linuxCatalogSource) lastLiveCatalog = result.value;"],
    ["function clearDisplay() {", "function clearDisplay() { lastLiveCatalog = displayFallback = undefined;"],
    ["captureNativePublication() {", "matchesLinuxHistory(matches) { return !lastLiveCatalog || matches(lastLiveCatalog); },\n\t\tcaptureNativePublication() {"],
    ["if (!current(episode)) retire();\n\t\t\t\t\telse notifyMetadata();", `if (!current(episode)) retire();
        else {
          const original = episode;
          if (original.displayScope) {
            const loading = stored = options.displayCache.readCatalog(original.displayScope).then(saved => {
              if (saved && stored === loading && current(original) && !nativeAccessLost) {
                publishCatalog(saved, "saved");
              }
            }).catch(() => {});
          }
          notifyMetadata();
        }`],
    ["publishCatalog(catalog);", "publishCatalog(catalog, flight.linuxCatalogSource);"],
    ["if (original.displayScope) options.displayCache?.writeCatalog", "if (!flight.linuxCatalogSource && original.displayScope) options.displayCache?.writeCatalog"],
    ["if (!display && original.displayScope)", "if (!display && !nativeAccessLost && (original.displayScope || displayOnly))"],
    ["const loading = stored ??= options.displayCache.readCatalog(original.displayScope);\n\t\t\t\t\tconst saved = await loading;",
      `const bundled = linuxPackagedCatalog();
      if (!displayOnly || !bundled) await stored;`],
    ["if (stored === loading && !display && saved) {\n\t\t\t\t\t\tstored = Promise.resolve(void 0);\n\t\t\t\t\t\tpublishCatalog(saved);",
      'if (!display && !nativeAccessLost && bundled) { publishCatalog(bundled, "packaged");'],
    ["async readCatalog(signal, fresh, allowed) {", "async readCatalog(signal, fresh, allowed, displayOnly = false) {"],
    ["options.metadata.readCatalog(controller.signal, request.fresh, current)", "options.metadata.readCatalog(controller.signal, request.fresh, current, true)"],
    ["if (!result.ok) return result;\n\t\t\tif (grants.get(result) !== original)", `if (!result.ok) {
      if (displayOnly && display && !nativeAccessLost &&
          ["timeout", "unavailable", "busy", "invalid-response"].includes(result.error)) return {ok:true, value:display};
      return result;
    }
    if (grants.get(result) !== original)`],
    ["return display ? {\n\t\t\t\tok: true,\n\t\t\t\tvalue: display", `let catalog = display;
      if (fresh && !displayOnly) catalog = catalogCache?.result === result ? catalogCache.catalog : parseAgentCatalog(result.value);
      return catalog ? {ok: true, value: catalog`],
  ];
  for (const [before, after] of changes) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS catalog display cache");
    source = source.replace(before, () => after);
  }
  return source + `
function linuxPackagedCatalog() {
  try { return parseAgentCatalog(require(${JSON.stringify(catalogPath)})); }
  catch { return undefined; }
}
module.linuxPackagedCatalog = linuxPackagedCatalog;`;
}

// Allow the catalog GET to outlast nginx's 60 s upstream timeout and the 4 s publisher lookup.
const catalogTimeout = 70000;

function adaptStorePreload(source) {
  // Get can wait for catalog restoration, then a fresh catalog and inventory read.
  const limits = [
    ["const agentCatalog = createAgentCatalogBridge({\n\t\tinvoke: (channel, args, parse) => invoke(channel, args, parse, false, 31e3)",
      `const agentCatalog = createAgentCatalogBridge({\n\t\tinvoke: (channel, args, parse) => invoke(channel, args, parse, false, ${catalogTimeout + 1000})`],
    ['input.action === "delete" ? webAgentDeleteCommandTimeoutMs : 3e4)',
      `input.action === "delete" ? webAgentDeleteCommandTimeoutMs : input.action === "get" ? ${2 * catalogTimeout + 30000} : 3e4)`],
  ];
  for (const [before, after] of limits) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS Store preload");
    source = source.replace(before, after);
  }
  return source;
}

function prepareStorePreload(asar, main) {
  const setting = 'preload: (0, node_path.join)(__dirname, "../preload/index.js"),';
  const scope = setting + '\n\t\t\t\t\t\tcontextIsolation: true,';
  if (main.split(scope).length !== 2) throw Error("Unrecognized TiinyOS product window");
  const adapted = adaptStorePreload(fs.readFileSync(path.join(asar, "dist/preload/index.js"), "utf8"));
  const dest = path.join(path.dirname(asar), "linux-store-preload.js");
  const temp = dest + "." + require("node:crypto").randomUUID();
  try {
    fs.writeFileSync(temp, adapted, {flag:"wx",mode:0o600});
    fs.renameSync(temp, dest);
  } finally { fs.rmSync(temp, {force:true}); }
  return main.replace(scope, () => scope.replace("preload: ", 'preload: role === "workspace" ? ' + JSON.stringify(dest) + ' : '));
}
function adaptStoreGateway(source) {
  const limit = "webWorkspacePicker || webChatAttachment || webXValidate ? 12e4 : ";
  if (source.split(limit).length !== 2) throw Error("Unrecognized TiinyOS gateway operation timeout");
  source = source.replace(limit, limit +
    `record.path === "/api/services/apps/metadata" && record.kind === "bytes" && record.method === "GET" ? ${catalogTimeout} : `);
  const marker = "const failure = classifyHttpFailure(status, value);";
  if (source.split(marker).length !== 2) throw Error("Unrecognized TiinyOS gateway error handler");
  return source.replace(marker, `if ((status === 502 || status === 503) && operation.kind === "stream" &&
      operation.method === "POST" && operation.path === "/api/services/download/stream" &&
      response.url === request.url) {
    const source = response.headers.get("x-pc-service-response-source");
    if (status === 502 && source === "device-upstream" && value?.detail === "dependency failure: CloudUnavailable") {
      fail("gateway-unavailable", {httpStatus:status, gatewayCode:"DEVICE_DOWNLOAD_CLOUD_UNAVAILABLE"});
      return;
    }
    if (status === 503 && source === "pc-service" && ["DEVICE_UPSTREAM_CONNECT_FAILED","DEVICE_NOT_SELECTED"].includes(value?.error?.code)) {
      fail("gateway-unavailable", {httpStatus:status, gatewayCode:"DEVICE_DOWNLOAD_UNREACHABLE"});
      return;
    }
    if (source === "pc-service" && status === 503 && value?.error?.code === "DEVICE_PROXY_BUSY") {
      fail("gateway-unavailable", {httpStatus:status, gatewayCode:"DEVICE_DOWNLOAD_PROXY_BUSY"});
      return;
    }
    if (source === "pc-service" && status === 502 && value?.error?.code === "DEVICE_UPSTREAM_UNAVAILABLE") {
      fail("gateway-unavailable", {httpStatus:status, gatewayCode:"DEVICE_DOWNLOAD_START_UNCONFIRMED"});
      return;
    }
  }
  ` + marker);
}

function adaptWebDownloads(source) {
  const changes = [
    ['restoreWebAgentTransferCheckpoint(active, task, found);', 'if (found?.status === "updating") task.view.updating = true;\n\t\t\t\t\trestoreWebAgentTransferCheckpoint(active, task, found);'],
    ['await active.installedRead?.settled;\n\t\t\tif (!current()) return desktopFailure("cancelled");\n\t\t\tif (openingDownload)',
     'if (action !== "open" || openingDownload) await active.installedRead?.settled;\n\t\t\tif (!current()) return desktopFailure("cancelled");\n\t\t\tif (openingDownload)'],
    ['for (const task of recovering) {\n\t\t\tif (!current()) return;\n\t\t\tif (task.pending || task.read || task.stream) continue;',
     `void recoverSavedTransfers();
      async function recoverSavedTransfers() {
        const pending = recovering.map(task => ({task, view:task.view, revision:task.controlRevision}));
        for (const {task, view, revision} of pending) {
          if (!current()) return;
          if (active.tasks.get(view.catalogId) !== task || task.view !== view || task.controlRevision !== revision ||
              task.pending || task.read || task.stream || task.timer) continue;`],
    ['await recoverTransfer(active, task, services, active.controller.signal);\n\t\t\t} catch {\n\t\t\t\tscheduleRead(active, task);\n\t\t\t}\n\t\t}',
     `await recoverTransfer(active, task, services, active.controller.signal);
          } catch {
            if (current() && active.tasks.get(view.catalogId) === task) scheduleRead(active, task);
          }
        }
      }`],
    ['...changes,\n\t\t...task.holdPauseProgress', '...observedTransfer && task.view.transferFailure === "download-failed" ? {transferFailure:void 0} : {},\n\t\t...changes,\n\t\t...task.holdPauseProgress'],
    ['await electron.app.getApplicationInfoForProtocol("http://example.invalid/")', 'await module.linuxBrowserHandler()'],
    // The workspace reserves each agent request before Chromium injects its device credentials.
    ['` ${pcOrigin}/services/agent-services/ ${pcOrigin.replace', '` ${pcOrigin}/device-proxy/v1/services/agent-services/ ${pcOrigin}/services/agent-services/ ${pcOrigin.replace'],
    ['const prefixes = [prefix, ...options.statsOrigin', 'const guardedPrefix = guardedServiceUrl("agent-services", "/", options.origin);\n\tconst prefixes = [prefix, guardedPrefix, ...options.statsOrigin'],
    ['const routed = url.startsWith(prefix), suppliedDevice = headers.get("x-device-id");',
      'const guarded = url.startsWith(guardedPrefix), routed = guarded || url.startsWith(prefix), suppliedDevice = headers.get("x-device-id");\n\t\tif (guarded && !suppliedDevice) throw new Error("Missing agent request device.");'],
    ['if (instance?.status === "updating" && !task?.checkpoint',
     `const failedGet = task?.attemptedDownload && task.view.phase === "failed" && task.view.transferFailure === "download-failed" &&
          !task.checkpoint && !task.stream && !task.timer && !task.read;
        if (failedGet && task.getRejected && !instance) continue;
        const unidentifiedGet = failedGet && !task.installedServiceId && task.view.version === "latest";
        if (instance?.status === "updating" && !task?.checkpoint`],
    ['else if (!task && instance && active.tasks.size < 64)',
     'else if (instance && ((!task && active.tasks.size < 64) || (unidentifiedGet && ["downloading","paused","installing","starting"].includes(instance.status))))'],
    // A failed Get may never have received the service ID before inventory caught up.
    ['(!instance || instance.serviceId === task.installedServiceId)) {\n\t\t\t\t\tif (isReadyWebAgentInstance(instance))',
     `(!instance || instance.serviceId === task.installedServiceId ||
        (unidentifiedGet && isReadyWebAgentInstance(instance)))) {
          if (isReadyWebAgentInstance(instance))`],
    ['active.admitting = true;\n\t\t\tinventory.clearTimer(active);', `active.admitting = true;
      inventory.clearTimer(active);
      const statusProbe = new AbortController();
      let beforeGet;
      const observePrevious = () => {
        const signal = AbortSignal.any([active.controller.signal, statusProbe.signal]);
        transport.status(active.authority, appId, signal, current).then(value => { beforeGet = value; }, () => {});
      };`],
    ['const catalog = await options.readCatalog(active.controller.signal, true, current);',
      `const previouslyListed = active.installedCatalog?.has(appId);
        if (previouslyListed) observePrevious();
        const catalog = await options.readCatalog(active.controller.signal, true, current);`],
    ['if (current() && !catalog.ok && agentCatalogAccessLost(catalog.error)) deny(active, catalog.error);\n\t\t\t\tconst app = catalog.ok &&',
      `if (!current()) return desktopFailure("cancelled");
        if (!catalog.ok) {
          if (agentCatalogAccessLost(catalog.error)) { deny(active, catalog.error); return desktopFailure("not-allowed"); }
          return desktopFailure(catalog.error === "cancelled" ? "cancelled" : "service-unavailable");
        }
        const app =`],
    ['if (!app || !current()) return desktopFailure("not-allowed");\n\t\t\t\ttask = createWebAgentDownloadState',
      'if (!app) return desktopFailure("not-found");\n\t\t\t\ttask = createWebAgentDownloadState'],
    ['if (!services || !current()) return desktopFailure("unavailable");\n\t\t\t\tif (atWebAgentDownloadLimit(active))',
     'if (!current()) return desktopFailure(active.inventoryDenied && observeSession() === active ? "not-allowed" : "cancelled");\n        if (!services) return desktopFailure("unavailable");\n        if (atWebAgentDownloadLimit(active))'],
    ['task = createWebAgentDownloadState(app, appId, "latest");',
      'if (!previouslyListed) observePrevious();\n        task = createWebAgentDownloadState(app, appId, "latest");'],
    ['} else start(active, task, current);\n\t\t\t\treturn {', `} else {
          task.beforeGet = beforeGet;
          start(active, task, current);
        }
        return {`],
    ['active.admitting = false;', 'statusProbe.abort();\n\t\t\t\tactive.admitting = false;'],
    ["timeoutMs: agentCatalogLimits.requestMs,", `timeoutMs: options.pcServiceOrigin ? ${catalogTimeout} : agentCatalogLimits.requestMs,`],
    ['idleTimeoutMs: 3e4,\n\t\t\t\tmaxFrameUnits: 16384,',
      'idleTimeoutMs: pcServiceOrigin && action === "get" && !updateId ? 45e3 : 3e4,\n\t\t\t\tmaxFrameUnits: 16384,'],
    ['serviceUrl("agent-services", path, "http", options.pcServiceOrigin) : url;',
      'guardedServiceUrl("agent-services", path, options.pcServiceOrigin) : url;'],
    ['serviceUrl("agent-services", path, "http", options.pcServiceOrigin) : origin$2 + path;',
      'guardedServiceUrl("agent-services", path, options.pcServiceOrigin) : origin$2 + path;'],
    ['headers.set("Authorization", "Bearer " + authority.key);\n\t\t\t\treturn (options.fetch ?? fetch)(endpoint,',
      'headers.set("Authorization", "Bearer " + authority.key);\n\t\t\t\tif (options.pcServiceOrigin) headers.set("X-Device-Id", authority.id);\n\t\t\t\treturn (options.fetch ?? fetch)(endpoint,'],
    ['serviceUrl("agent-services", operation.path, "http", pcServiceOrigin) : url;',
      'guardedServiceUrl("agent-services", operation.path, pcServiceOrigin) : url;'],
    ['headers.set("Authorization", "Bearer " + authority.key);\n\t\t\t\treturn requestImpl(endpoint,',
      'headers.set("Authorization", "Bearer " + authority.key);\n\t\t\t\tif (pcServiceOrigin) headers.set("X-Device-Id", authority.id);\n\t\t\t\treturn requestImpl(endpoint,'],
    ['const pauseWon = outcome === "resume-conflict" || outcome === "paused";',
      `if (outcome === "start-unconfirmed") {
          if (task.view.phase === "downloading" || task.view.phase === "checking") {
            task.startUnconfirmed = true;
            update(active, task, {phase:"checking", speedBytesPerSecond:void 0});
          }
          return;
        }
        const failureReason = ["cloud-unavailable","device-unreachable","proxy-busy"].includes(outcome) ? outcome : undefined;
        if (failureReason || outcome === "get-rejected") {
          task.getRejected = true;
          clearTimeout(task.timer);
          task.timer = void 0;
          task.read?.abort();
          outcome = "failed";
        }
        const pauseWon = outcome === "resume-conflict" || outcome === "paused";`],
    ['task.transferInstalledAt = void 0;\n\t\t\ttask.controlsAllowed = true;\n\t\t\ttransfers.forget(active, task);',
      'task.transferInstalledAt = void 0;\n\t\t\ttask.controlsAllowed = false;\n\t\t\ttask.getRejected = false;\n\t\t\ttask.startUnconfirmed = false;\n\t\t\ttask.idleObserved = false;\n\t\t\ttransfers.forget(active, task);'],
    ['function scheduleRead(active, task, delayMs = webAgentActiveReadMs) {',
      'function scheduleRead(active, task, delayMs = webAgentActiveReadMs) {\n        if (task.getRejected && task.view.phase === "failed") return;'],
    [`if (task.checkpoint?.serviceId) {
					const services = await installed(active.controller.signal);
					if (task.stream !== controller || observeSession() !== active) return;
					const instance = services && findWebAgentInstalledService(task.view.catalogId, services);`,
     `if (task.checkpoint?.serviceId || action === "get") {
          const signal = AbortSignal.any([controller.signal, active.controller.signal, AbortSignal.timeout(2500)]);
          const services = await installed(signal, 0).catch(() => undefined);
          if (controller.signal.aborted || task.stream !== controller || observeSession() !== active || active.tasks.get(task.view.catalogId) !== task) return;
          const instance = services && findWebAgentInstalledService(task.view.catalogId, services);
          if (!services && task.checkpoint) {
            task.updateReadRequired = true;
            return;
          }
          const expectedId = task.checkpoint?.serviceId ?? task.installedServiceId;
          const expectedVersion = task.checkpoint?.targetVersion ?? task.view.version;
          const matches = instance && (!expectedId || instance.serviceId === expectedId) &&
            (instance.cloudVersion === expectedVersion || !task.checkpoint && expectedVersion === "latest");
          if (matches && isReadyWebAgentInstance(instance)) {
            publishInstalled(active, task, instance);
            return;
          }
          const transferring = instance && ["downloading","installing","paused","starting","updating"].includes(instance.status);
          if (transferring && task.checkpoint && matchesWebAgentUpdateInstance(task.checkpoint, instance)) {
            task.updateReadRequired = true;
            return;
          }
          if (transferring && matches && !task.checkpoint) {
            task.installedServiceId = instance.serviceId;
            task.controlsAllowed = false;
            update(active, task, {phase:"checking", version:instance.cloudVersion, transferFailure:void 0, speedBytesPerSecond:void 0});
            return;
          }
          if (failureReason) module.linuxDownloadFailure?.(task.view.catalogId, task.view.createdAt, failureReason);`],
    ['function matchesWebAgentUpdateInstance(checkpoint, instance) {',
     'function matchesWebAgentUpdateInstance(checkpoint, instance, allowCompleted = false) {'],
    ['instance.cloudVersion === checkpoint.previousVersion && (checkpoint.installedAt',
     '(instance.cloudVersion === checkpoint.previousVersion || instance.cloudVersion === checkpoint.targetVersion && (["downloading","installing","paused","starting","updating"].includes(instance.status) || allowCompleted && isReadyWebAgentInstance(instance))) && (checkpoint.installedAt'],
    ['const id = task.checkpoint?.serviceId, previous = task.previousView, version = task.view.version;',
     'const checkpoint = task.checkpoint, id = checkpoint.serviceId, previous = task.previousView, version = task.view.version;'],
    ['if (!completed && task.checkpoint && !matchesWebAgentUpdateInstance(task.checkpoint, instance))',
     'if (!matchesWebAgentUpdateInstance(checkpoint, instance, true))'],
    ['if (!current() || retained?.serviceId !== id) break;',
     'if (!current() || !matchesWebAgentUpdateInstance(checkpoint, retained, true)) break;'],
    ['const createdAt = task.checkpoint?.targetVersion === instance.cloudVersion',
     'const rolledBack = task.checkpoint && task.checkpoint.previousVersion === instance.cloudVersion && matchesWebAgentUpdateInstance(task.checkpoint, instance);\n\t\tconst previous = task.previousView;\n\t\tconst createdAt = task.checkpoint?.targetVersion === instance.cloudVersion'],
    ['installedAt: instance.installedAt,\n\t\t\tcreatedAt,\n\t\t\tdownloadedBytes: totalBytes,\n\t\t\ttotalBytes,',
     'installedAt: instance.installedAt,\n\t\t\tcreatedAt: rolledBack ? previous?.createdAt : createdAt,\n\t\t\tdownloadedBytes: rolledBack ? previous?.downloadedBytes : totalBytes,\n\t\t\ttotalBytes: rolledBack ? previous?.totalBytes : totalBytes,'],
    ['const current = () => !read.signal.aborted && task.controlRevision === controlRevision;',
      'const current = () => !read.signal.aborted && task.controlRevision === controlRevision && active.tasks.get(task.view.catalogId) === task;'],
    ['const resumeStream = task.resumeStream;', 'const resumeStream = task.resumeStream;\n        let unconfirmedStatus;'],
    ['const services = await installed(signal, delayMs === 0 ? 0 : sharedInventoryAgeMs);',
      `if (task.startUnconfirmed && !task.stream && !task.checkpoint)
          unconfirmedStatus = readStatus(active, task, signal).catch(() => undefined);
        const services = await installed(signal, delayMs === 0 ? 0 : sharedInventoryAgeMs);`],
    ['const status = observingPause ? pauseStatus : await readStatus(active, task, signal);',
      'const status = observingPause ? pauseStatus : await (unconfirmedStatus ?? readStatus(active, task, signal));'],
    ['if (more || !current()) scheduleRead(active, task);',
      'if (more || !current()) scheduleRead(active, task);\n        if (unconfirmedStatus) read.abort();'],
    ['async function applyStatus(active, task, status, current = () => true, services) {\n\t\tif (observeSession() !== active || !current() || active.tasks.get(task.view.catalogId) !== task) return false;',
      'async function applyStatus(active, task, status, isCurrent = () => true, services) {\n\t\tconst current = () => isCurrent() && active.tasks.get(task.view.catalogId) === task;\n\t\tif (observeSession() !== active || !current()) return false;'],
    ['if (task.view.phase === "failed" && (!status || status.status === "idle")) return false;',
      `if (task.getRejected && task.view.phase === "failed" && (!services || !findWebAgentInstalledService(task.view.catalogId, services))) return false;
       if (task.view.phase === "failed" && (!status || status.status === "idle")) return false;
       if (!services && (task.stream || task.startUnconfirmed) && task.attemptedDownload && !task.checkpoint && !task.resumeStream &&
           linuxPreviousPull(task, status)) return true;
       if (services && !findWebAgentInstalledService(task.view.catalogId, services)) {
         if (task.attemptedDownload && task.stream && !task.resumeStream && !task.checkpoint && linuxPreviousPull(task, status)) return true;
         if (task.view.phase === "failed" && task.view.transferFailure === "download-failed" &&
             (!matchesWebAgentDownloadStatus(status, task.view.version, task.installedServiceId) || linuxPreviousPull(task, status))) return false;
         if (task.startUnconfirmed && linuxPreviousPull(task, status)) status = {status:"idle"};
       }`],
    ['source.pullProgress,\n\t\tsource.progress', 'source.pullProgress,\n\t\tsource.percent,\n\t\tsource.progress'],
    ['function transferPercent(value) {', `function transferPercent(value) {
      if (typeof value === "string") value = value.trim().replace(/%$/, "");`],
    ['function progress(row, legacy = false) {', `function hasTransferPercent(row) {
      return row && ["overall_progress","overallProgress","pull_progress","pullProgress","progress","percent"].some(key => row[key] != null);
    }
    function progress(row, legacy = false) {`],
    ['const percent = legacy ?', 'let percent = (legacy || row.overall_progress == null) ?'],
    [': typeof row.overall_progress === "number" ? transferPercent(row.overall_progress) : void 0;',
     ': transferPercent(row.overall_progress);'],
    ['if (percent === void 0) return;\n\tconst downloadedBytes = count$1(row.pull_downloaded_bytes ?? row.downloaded_bytes',
     `let byteSource = row;
    for (const item of [row,data]) {
      if (!item) continue;
      const done = count$1(item.pull_downloaded_bytes ?? item.downloaded_bytes);
      const total = count$1(item.pull_total_bytes ?? item.total_bytes);
      if (done !== void 0 && total && done <= total) {
        byteSource = item;
        if (percent === void 0 && ![row,data].some(hasTransferPercent)) percent = 100 * done / total;
        break;
      }
    }
    if (percent === void 0) {
      if (legacy || !["idle","cancelled","completed","failed","error"].includes(row.status)) return;
      for (const item of [row,data]) {
        if (!item) continue;
        if (hasTransferPercent(item) || ["downloaded_bytes","total_bytes","pull_downloaded_bytes","pull_total_bytes"]
            .some(key => item[key] != null && count$1(item[key]) === void 0)) return;
        const done = item.pull_downloaded_bytes ?? item.downloaded_bytes;
        const total = item.pull_total_bytes ?? item.total_bytes;
        if (total && done > total) return;
      }
    }
    const downloadedBytes = count$1(byteSource.pull_downloaded_bytes ?? byteSource.downloaded_bytes`],
    ['function webAgentTransferFields({ percent, downloadedBytes, totalBytes, speedBytesPerSecond }) {\n\treturn {\n\t\tpercent,',
     'function webAgentTransferFields({ percent, downloadedBytes, totalBytes, speedBytesPerSecond }) {\n\treturn {\n\t\t...percent === void 0 ? {} : { percent },'],
    ['const totalBytes = count$1(row.pull_total_bytes ?? row.total_bytes ?? data?.pull_total_bytes ?? data?.total_bytes);',
     'const totalBytes = count$1(byteSource.pull_total_bytes ?? byteSource.total_bytes ?? data?.pull_total_bytes ?? data?.total_bytes);'],
    ['receivedFrame = true;', ''],
    ['const transfer = progress(row, true);', `const transfer = progress(row, true);
            if (!transfer && frame.type === "progress") {
              const rows = [row, record$9(row.data)].filter(Boolean);
              if (rows.some(hasTransferPercent)) return;
              if (rows.some(item => typeof item.phase === "string" && item.phase.length > 0 ||
                  ["downloaded_bytes","total_bytes","pull_downloaded_bytes","pull_total_bytes"].some(key => count$1(item[key]) !== void 0)))
                return {type:"event", value:null};
            }
            if (transfer) receivedFrame = true;`],
    ['client.stream(owner, operation, void 0, onProgress, signal)',
      'client.stream(owner, operation, void 0, value => value === null || onProgress(value), signal)'],
    ['if (action === "resume" && !updateId) {',
      `const checkingNewGet = pcServiceOrigin && action === "get" && !updateId && !receivedFrame && !signal.aborted && current();
        if (checkingNewGet && result.gatewayCode === "DEVICE_DOWNLOAD_UNREACHABLE") return "device-unreachable";
        if (checkingNewGet && result.gatewayCode === "DEVICE_DOWNLOAD_PROXY_BUSY") return "proxy-busy";
        if (checkingNewGet && (result.httpStatus === 504 || result.gatewayCode === "DEVICE_DOWNLOAD_START_UNCONFIRMED")) return "start-unconfirmed";
        if (checkingNewGet && result.httpStatus >= 500 && result.httpStatus < 600) return result.gatewayCode === "DEVICE_DOWNLOAD_CLOUD_UNAVAILABLE" ? "cloud-unavailable" : "failed";
        if (checkingNewGet && [400, 401, 403, 404, 422, 429].includes(result.httpStatus)) return "get-rejected";
        if (checkingNewGet && ["timeout", "network", "stream-interrupted", "invalid-response"].includes(result.error)) return "start-unconfirmed";
        if (action === "resume" && !updateId) {`],
    // Versionless completion may belong to the previous install. Confirm on a later
    // inventory poll.
    ['task.checkpoint = void 0;\n\t\t\tpublishInstalled(active, task, instance);',
      `if (task.legacyCompletion?.checkpoint !== checkpoint) {
            task.legacyCompletion = {checkpoint, observedAt:Date.now()};
            return true;
          }
          if (Date.now() - task.legacyCompletion.observedAt < webAgentActiveReadMs) return true;
          task.legacyCompletion = void 0;
          publishInstalled(active, task, instance);`],
    ['const progress = readWebAgentUpdateProgress(checkpoint, status);\n\t\tif (progress?.phase === "failed"',
      'task.legacyCompletion = void 0;\n\t\tconst progress = readWebAgentUpdateProgress(checkpoint, status);\n\t\tif (progress?.phase === "failed"'],
    ['return !!task.stream || !!task.queuedResume;', 'return !!task.updateReadRequired || !!task.stream || !!task.queuedResume;'],
    ['if (status.status !== "idle") task.idleObserved = false;',
      `if (status.status !== "idle") task.idleObserved = false;
        if (task.startUnconfirmed && ["running","in_progress","downloading","installing","pausing","paused","resuming","completed","cancelled","failed","error"].includes(status.status)) task.startUnconfirmed = false;`],
    ['if (task.controlsAllowed && !task.idleObserved) {',
      'if ((task.controlsAllowed || task.startUnconfirmed) && !task.idleObserved) {'],
    ['active.tasks.delete(task.view.catalogId);\n\t\t\t\trevision++;\n\t\t\t\toptions.publish(snapshot(active));\n\t\t\t\treturn false;\n\t\t\tcase "failed":',
      `if (task.startUnconfirmed) {
          task.startUnconfirmed = false;
          update(active, task, {phase:"failed", speedBytesPerSecond:void 0, transferFailure:"download-failed"});
          return false;
        }
        active.tasks.delete(task.view.catalogId);
        revision++;
        options.publish(snapshot(active));
        return false;
      case "failed":`],
    ['version: row.requested_version ?? void 0,', 'version: row.requested_version ?? void 0, updatedAt: typeof row.updated_at === "string" ? row.updated_at : undefined,'],
    ['if (task.stream && !status.version) return true;',
      `if (linuxStalePull(task, status, rows, found)) {
            transfers.forget(active, task);
            update(active, task, { phase: "failed", speedBytesPerSecond: void 0, transferFailure: "download-failed" });
            return false;
          }
          if (task.stream && !status.version) return true;`],
  ];
  for (const [before, after] of changes) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS agent download transport");
    source = source.replace(before, () => after);
  }
  return source + "\n" + linuxPreviousPull.toString() + "\n" + linuxStalePull.toString();
}

const publisherIds = new Map(Object.entries({
  "oh-my-pi":"ohMyPi", tradingagents:"tradingAgents", "craft-anything":"CraftAnything",
  learnharness:"LearnHarness", hermes:"HermesAgent",
}));
const linuxCatalogId = key => publisherIds.get(key) ?? key;
function readLinuxInventory(view) {
  const env = { ...process.env, XDG_DATA_HOME: process.env.TIINY_USER_XDG_DATA_HOME || "" };
  const args = [path.join(__dirname, "agents.sh"), view === "paused" ? "paused" : "inventory"];
  if (view === "details") args.push("--details");
  if (view === true) args.push("--actions");
  return new Promise(resolve => require("node:child_process").execFile("/bin/sh", args, { env, timeout:5000 }, (error, output) => {
    if (error) return resolve(undefined);
    const rows = output.trim().split("\n").map(row => row.split("\t")).filter(([key]) => Object.hasOwn(agents, key));
    resolve(view === "paused" ? new Map(rows.filter(([,id,time])=>/^[a-f0-9-]{36}$/.test(id) && /^\d{1,12}$/.test(time))
      .map(([name,id,time,percent])=>[name,{id,createdAt:Number(time)*1000,
        progress:/^(\d{1,2}|100)$/.test(percent) ? Number(percent) : undefined}])) :
      view === "details" ? new Map(rows.map(([name,action,identity])=>[name,{action,identity:identity || undefined}])) : new Map(rows));
  }));
}

function getReleases(packagedApps = []) {
  const catalog = require("./store-refresh").cached()?.agents ?? require("./agent-details.json");
  const rows = require("node:child_process").execFileSync("/bin/sh", [path.join(__dirname, "agents.sh"), "list", "--store"], {encoding:"utf8"});
  return rows.trim().split("\n").map(row => {
    const [key, version, archiveBytes, totalBytes] = row.split("\t");
    const [name, description, author] = agents[key];
    const linuxIcon = "/assets/tiiny-linux-" + key + ".png";
    const published = packagedApps.find(app => linuxAdapterId(app.id) === linuxAdapterId(linuxCatalogId(key)));
    const screenshots = published?.screenshots?.map(catalogArtwork).filter(Boolean) ?? [];
    if (["opencode", "pi", "goose", "cline", "tiiny-meeting"].includes(key)) {
      const app = published;
      const platform = linuxStorePlatform(app, version);
      return {id:key, linuxAgent:key, name, version, linuxIcon, catalogOnly:true,
        ...(totalBytes && {transfer:{archiveBytes:Number(archiveBytes), totalBytes:Number(totalBytes)}}),
        installedDetails:platform && {...app, screenshots, platforms:[{...platform, authorAvatar:catalogArtwork(platform.authorAvatar)}]}};
    }
    const details = catalog[key];
    const current = details?.version === version ? details : undefined;
    return {id: linuxCatalogId(key), linuxAgent: key, name, author,
      packagedDetails: published && {screenshots,
        platforms:published.platforms.map(p => ({authors:p.authors, authorAvatar:catalogArtwork(p.authorAvatar)})),
        ...Object.fromEntries([
        "id", "name", "description", "categories", "tags", "runtimePlatform", "catalogLikes", "defaultModels",
        "modelTypes", "modelTypesOmitted", "recommendedModels", "minimumVersions", "comingSoon",
      ].filter(field => published[field] !== undefined).map(field => [field, published[field]]))},
      modelTypes: current?.modelTypes ?? ["Text Generation"],
      description: current?.description || description, screenshots:(current?.previews || []).map(file => "/assets/tiiny-linux-" + file + ".webp"), tags: current ? [current.type] : [],
      linuxIcon,
      platforms: [{name:"linux-x86-64", kind:isTerminalAgent(key) ? "cli" : "desktop", version, authors:[author], ...current?.platform}]};
  });
}

function linuxInstalled(inventory, app) {
  return !!app.linuxAgent && inventory?.some(entry => (!entry.installing || entry.canUninstall) && !entry.incompleteRemoval && linuxAdapterId(entry.catalogId) === linuxAdapterId(app.id));
}

function nativeTransferActive(task) {
  return task && !["ready", "failed", "cancelled", "downloaded", "retired"].includes(task.phase);
}

function nativeActionBusy(native, state, task) {
  return native.checking || native.recoveryRequired || state.pending.includes("entry:" + native.id) ||
    task && (task.pending || state.pending.includes("task:" + task.id) || nativeTransferActive(task));
}

function linuxOwnsActions(app, inventory, native, state) {
  if (!native) return true;
  const local = inventory?.find(entry => linuxAdapterId(entry.catalogId) === linuxAdapterId(app.id));
  if (local?.installing || local?.removing || local?.opening) return true;
  const task = me(state.snapshot.tasks, native.id);
  if (nativeActionBusy(native, state, task) || native.canOpen || native.installed.status === "present") return false;
  if (local) return !(app.nativeLinuxOffer && native.canGet);
  if (native.canGet) return false;
  return !task || task.phase === "cancelled";
}

function linuxNativeActions(app, inventory, native, state, actions) {
  if (!linuxInstalled(inventory, app) || nativeActionBusy(native, state, me(state.snapshot.tasks, native.id))) return actions;
  if (app.nativeLinuxOffer && native.canGet && !native.canOpen && native.installed.status !== "present")
    return X.jsxs(X.Fragment, {children:[actions, linuxAction(app, inventory, undefined, true)]});
  if (!inventory.some(row => row.canUninstall && linuxAdapterId(row.catalogId) === linuxAdapterId(app.id))) return actions;
  return X.jsxs(X.Fragment, {children:[actions, X.jsx(s, {variant:"secondary", "data-action":"uninstall",
    "data-linux-agent":app.linuxAgent, children:"Uninstall launcher copy"})]});
}

// These components run inside the vendor renderer with its React and button imports.
function linuxAction(app, inventory, task, launcherCopy = false) {
  if (inventory === null) {
    return X.jsxs("div", {className:"web-agent-operation native-agent-operation", children:[
      X.jsx(s, {variant:"secondary", className:"native-agent-get", onClick:() => window.dispatchEvent(new Event("tiiny-linux-inventory-changed")), children:"Retry"}),
      X.jsx("p", {className:"native-agent-download-failure", role:"status", children:"Couldn’t check installation."}),
    ]});
  }
  const entry = inventory?.find(entry => linuxAdapterId(entry.catalogId) === linuxAdapterId(app.id));
  const installed = linuxInstalled(inventory, app);
  const busy = entry?.installing || entry?.removing || entry?.opening;
  if (task?.phase === "cancelling" && !busy)
    return X.jsx(s, {variant:"secondary",disabled:true,"aria-busy":true,children:task.status});
  if (entry?.incompleteRemoval) {
    if (!entry.canUninstall) return X.jsx("p", {className:"native-agent-download-failure", role:"status",
      children:"Uninstall paused. The installation files or configured data paths have changed."});
    return X.jsx(s, {variant:"secondary", disabled:busy, "data-linux-agent":app.linuxAgent,
      "data-action":"uninstall", children:entry.removing ? "Uninstalling…" : "Finish uninstall"});
  }
  const failure = !busy && task?.phase === "failed" && (!installed || entry?.updateAvailable) && task.status;
  const open = X.jsx(s, { variant: "secondary", className: "native-agent-get", disabled: !inventory || busy, "aria-busy": busy || undefined,
    style: entry?.installing || launcherCopy ? {width:"auto", minWidth:80} : undefined,
    "data-linux-agent": app.linuxAgent, "data-action": installed ? "run" : "install",
    children: entry?.opening ? "Opening…" : entry?.installing ? entry.progress || "Installing…" : installed ? (launcherCopy ? "Open launcher copy" : "Open") : failure ? "Retry" : "Get" });
  const uninstall = installed && entry.canUninstall && X.jsx(s, {variant:"secondary", disabled:busy,
    "data-linux-agent":app.linuxAgent, "data-action":"uninstall", children:entry.removing ? "Uninstalling…" : launcherCopy ? "Uninstall launcher copy" : "Uninstall"});
  const transferId = task?.canResume ? task.id : entry?.downloadId;
  if (task?.id === transferId && transferId && (task.canPause || task.canResume)) {
    const binding = {"data-linux-agent":app.linuxAgent,"data-linux-download-id":transferId};
    const blocked = !!(task.canResume && (entry?.opening || entry?.removing));
    return X.jsxs("div", {className:"web-agent-download",children:[
      task.canResume && installed && open,
      X.jsx("span", {...binding,"data-linux-control":task.canResume ? "resume" : "pause",
        children:X.jsx(j,{task,controller:{control(){}},size:32,pending:blocked})}),
      (task.progress === undefined || task.canResume && task.status !== "Paused") && X.jsx("span",{role:"status",children:task.status}),
      X.jsx("span", {...binding,"data-linux-control":"cancel",children:X.jsx(N,{kind:"stop",label:A.text("cancel"),disabled:blocked})}),
      task.canResume && uninstall,
    ]});
  }
  if (transferId) return X.jsxs(X.Fragment, {children: [open, X.jsx(s, {
    variant:"secondary", "data-linux-agent":app.linuxAgent, "data-action":"cancel",
    "data-download-id":transferId, children:"Cancel",
  })]});
  if (installed && entry.canUninstall === false && !busy)
    return X.jsxs(X.Fragment, {children:[open, X.jsx(_e, {})]});
  const controls = !installed || !entry.canUninstall ? open : X.jsxs(X.Fragment, {children: [open, !launcherCopy && entry.updateAvailable && (app.catalogOnly || app.linuxAgent === "oh-my-pi") && X.jsx(s, {
    variant:"secondary", disabled:busy, "data-linux-agent":app.linuxAgent, "data-action":"install", children:"Update",
  }), uninstall]});
  return failure ? X.jsxs("div", {className:"web-agent-operation native-agent-operation", children:[controls,
    X.jsx("p", {className:"native-agent-download-failure", role:"status", children:failure})]}) : controls;
}

function useLinuxDownloads(react) {
  const [tasks, setTasks] = react.useState([]);
  react.useEffect(() => {
    let active = true, revision = -1;
    function accept(snapshot) {
      if (active && snapshot && snapshot.revision > revision) {
        revision = snapshot.revision;
        setTasks(snapshot.tasks);
      }
    }
    const update = event => accept(event.detail);
    window.addEventListener("tiiny-linux-downloads", update);
    window.tiinyLinuxDownloads?.().then(accept, () => {});
    return () => { active = false; window.removeEventListener("tiiny-linux-downloads", update); };
  }, []);
  return tasks;
}

function useLinuxInventory(react, downloads, scope) {
  const [installed, setInstalled] = react.useState();
  react.useEffect(() => {
    let active = true;
    let generation = 0;
    const refresh = async () => {
      const id = ++generation;
      let result;
      try { result = await window.tiinyLinuxInventory(); }
      catch { /* A failed IPC read has the same meaning as an unavailable inventory. */ }
      if (active && id === generation) {
        if (Array.isArray(result)) setInstalled(result);
        else setInstalled(previous => previous ?? null);
      }
    };
    refresh();
    window.addEventListener("focus", refresh);
    window.addEventListener("tiiny-linux-inventory-changed", refresh);
    return () => {
      active = false;
      window.removeEventListener("focus", refresh);
      window.removeEventListener("tiiny-linux-inventory-changed", refresh);
    };
  }, [scope]);
  return react.useMemo(() => !downloads || !installed ? installed : installed.map(row => {
    const task = row.installing && downloads.find(task => task.id === row.operationId);
    return task ? {...row, progress:task.status, downloadId:task.canCancel ? task.id : undefined} : row;
  }), [installed, downloads]);
}

function useLinuxSidebar(entries, inventory, scope) {
  const installed = useLinuxInventory(J, undefined, scope);
  if (inventory === "ready" && !installed) inventory = installed === null ? "unavailable" : "loading";
  return {inventory, linuxInventoryFailed:!!scope && installed === null, entries:[...entries, ...(installed || []).filter(local => (!local.installing || local.canUninstall) && !local.incompleteRemoval &&
    !entries.some(entry => linuxAdapterId(entry.catalogId) === linuxAdapterId(local.catalogId)))]};
}

function linuxDownloadStatus(task, pending) {
  if (!task || (pending && pending !== "get" && pending !== "update") || task.controllable ||
      !["checking", "downloading"].includes(task.phase) || task.percent || task.downloadedBytes) return;
  if (task === IC) return "Checking catalog…";
  if (task.updating) return task.phase === "checking" ? "Checking update on device…" : "Requesting update…";
  return task.phase === "checking" ? "Checking download on device…" : "Requesting download…";
}

function linuxDownloadFailure(task, pending) {
  if (pending || task?.phase !== "failed" || task.transferFailure !== "download-failed") return;
  const reason = window.tiinyLinuxDownloadFailure?.(task.catalogId, task.createdAt);
  if (reason === "device-unreachable") return "Reconnect your Tiiny and try Get again. The download request could not be sent.";
  if (reason === "proxy-busy") return "Tiiny PC Service is busy. Try Get again in a moment.";
  if (reason === "cloud-unavailable") return "The Tiiny download service is unavailable to this device. Try again later.";
}

function adaptSidebarPreferences(source) {
  const changes = [
    ["if (hidden.some((id) => !orderedIds.has(id))) return;\n\t\treturn {\n\t\t\torder,\n\t\t\thidden\n\t\t};",
     "if (hidden.some((id) => !orderedIds.has(id))) return;\n\t\treturn { order:[...new Set(order.map(module.linuxCatalogId))], hidden:[...new Set(hidden.map(module.linuxCatalogId))] };"],
    ["eligibility: (scope) => {", "eligibility: async (scope) => {\nconst local = await module.linuxInstalledIds();"],
    ["new Set([...web ?? [], ...native ?? []])", "new Set([...web ?? [], ...native ?? [], ...local ?? []])"],
    ["complete: (!agentDownloads", "complete: !!local && (!agentDownloads"],
    ["const installed = eligibility();", 'const installed = await eligibility();\nif (!current()) return desktopFailure("not-allowed");'],
    ["() => inventoryFailure(eligibility())", "async () => inventoryFailure(await eligibility())"],
    ["const failure = inventoryFailure?.();", 'const failure = await inventoryFailure?.();\nif (!current()) return desktopFailure("not-allowed");'],
  ];
  for (const [before, after] of changes) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS My Agents preferences");
    source = source.replace(before, () => after);
  }
  return source;
}

// Display projections omit package identity. Match the current raw offer before installing.
function matchesLinuxOffer(raw, packaged, id) {
  const linux = p => ["linux-x64", "linux-amd64", "linux-x86_64", "linux-x86-64"].includes(p?.name);
  const sameId = value => typeof value === "string" && value.toLowerCase() === id;
  const rowsFor = rows => Array.isArray(rows) ? rows.filter(row => sameId(row?.app_id) || sameId(row?.catalog_app_id)) : [];
  const direct = row => row.app_id === id && (row.catalog_app_id === undefined || row.catalog_app_id === id);
  const listing = catalog => {
    const rows = rowsFor(catalog?.app);
    if (rows.length !== 1 || !direct(rows[0]) || rows[0].coming_soon === true || !Array.isArray(rows[0].platforms)) return;
    const platforms = rows[0].platforms?.filter(linux);
    if (platforms?.length === 1) return platforms[0];
  };
  const expected = listing(packaged), offered = listing(raw);
  const bodies = rowsFor(raw?.integration_body);
  if (!expected || !offered || bodies.length !== 1 || !direct(bodies[0]) || !Array.isArray(bodies[0].platforms) ||
      bodies[0].platforms.some(linux)) return false;
  const mac = bodies[0].platforms.filter(p => p?.name === "darwin-arm64");
  if (mac.length !== 1 || !mac[0].integration || typeof mac[0].integration !== "object" ||
      ("enabled" in mac[0].integration && mac[0].integration.enabled !== true)) return false;
  if (id === "tiiny-meeting" && (mac[0].artifact?.sha256 !== expected.sha256sum ||
      mac[0].integration.bundle_sha256 !== "3a82ea6cf9610dff9820762fa1d192d6c0a5a5f167835c39a0e06e9452bc8e72" ||
      mac[0].integration.config?.bootstrap?.app_id !== id)) return false;
  return ["app_version", "blob", "blob_url", "sha256sum", "app_size"].every(field =>
    expected[field] != null && expected[field] === offered[field]);
}

function adaptCliModel(source) {
  const marker = "const observedDocuments = /* @__PURE__ */ new WeakMap();\n\tlet subscribed, closed = false;";
  if (source.split(marker).length !== 2) throw Error("Unrecognized TiinyOS native agent session");
  // Use the desktop's transactional profile writer for Cline's Linux settings paths.
  const grantFailure = "if (response.status !== 201 || response.redirected || !response.body) {";
  if (source.split(grantFailure).length !== 2) throw Error("Unrecognized TiinyOS model grant response");
  source = source.replace(grantFailure, grantFailure + `
    if (response.status === 401 && !response.redirected) options.onUnauthorized?.();`);
  const cline = [
    ['function runningCline() {', 'function runningCline(platform = "darwin") {'],
    ['process.platform !== "darwin" || user === void 0', 'process.platform !== platform || user === void 0'],
    ['async function settingsDirectory(home, current) {', 'async function settingsDirectory(home, current, parts) {'],
    ['for (const part of [\n\t\t".cline",', 'for (const part of parts ?? [\n\t\t".cline",'],
    ['settingsDirectory(options.home, canWrite);', 'settingsDirectory(options.home, canWrite, options.linuxParts);'],
    ['providers: (0, node_path.join)(dir, "providers.json")', 'providers: (0, node_path.join)(dir, options.linuxProviderName ?? "providers.json")'],
  ];
  for (const [before, after] of cline) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS Cline profile writer");
    source = source.replace(before, after);
  }
  return source.replace(marker, marker + `
    function linuxWorkspace(frame) {
      if (!frame || closed || options.readWorkspaceFrame() !== frame) return;
      const doc = options.native.captureDocument(frame);
      const capture = () => captureResourceAuthority(options.entry, options.services);
      const authority = capture(), target = options.entry.read().targetGeneration;
      const current = () => {
        const state = options.entry.read();
        return !closed && !!doc && options.metadata.nativeCatalogStatus?.() !== "access-lost" &&
          options.readWorkspaceFrame() === frame && options.native.isCurrentDocumentCapability(doc) &&
          state.page === "workspace" && state.phase === "idle" && !state.deviceDisconnected && state.target?.id === authority.id &&
          state.targetGeneration === target && sameResourceAuthority(authority, capture());
      };
      if (authority && current()) return {current, authority};
    }
    module.linuxDownloadDevice = frame => linuxWorkspace(frame)?.authority.id;
    module.linuxInstallOffer = async (frame, matches, signal) => {
      const session = linuxWorkspace(frame);
      if (!session) return false;
      const result = await options.metadata.read(signal, false, session.current);
      const published = options.metadata.capturePublication();
      return !signal.aborted && result.ok && session.current() && published?.grant === result && options.metadata.isLatest(published) && matches(result.value) && options.metadata.matchesLinuxHistory(matches);
    };
    module.linuxVersionWarning = (name, frame, packaged) => {
      const session = linuxWorkspace(frame);
      const normalize = id => String(id).toLowerCase().replace(/[- ]/g, "");
      const raw = options.metadata.capturePublication()?.grant?.value;
      const lookup = catalog => catalog?.apps.find(app => normalize(app.id) === normalize(module.linuxCatalogId(name)));
      const app = lookup(raw && parseAgentCatalog(raw)) ?? lookup(parseAgentCatalog(packaged));
      const version = app?.minimumVersions;
      if (!version) return;
      const failure = nativeAgentVersionFailure({minServiceVersion:version.service, minTiinyosVersion:version.app},
        session && options.versions?.(session.authority) || {});
      if (failure === "version-unavailable") return "Tiiny could not verify the connected device and desktop versions. Reconnect and try again.";
      if (failure) return ["This agent requires", version.app && "TiinyOS " + version.app,
        version.service && "device service " + version.service].filter(Boolean).join(" ") + " or later.";
    };
    module.linuxMeetingHandoff = async (frame, matches, write) => {
      const session = linuxWorkspace(frame);
      if (!session || !(await module.linuxInstallOffer(frame, matches, AbortSignal.timeout(8000))) || !session.current()) return false;
      write({appId:"tiiny-meeting",version:1,deviceId:session.authority.id,apiKey:session.authority.key,pcId:options.pcId,
        tiinyOsVersion:electron.app.getVersion(),handoffId:require("node:crypto").randomUUID(),
        createdAt:Date.now(), expiresAt:Date.now() + 7*86400000});
      return true;
    };
    module.linuxClineOpen = async (frame, home, providerFile, focused, finish, alreadyOpen) => {
      const workspace = linuxWorkspace(frame);
      if (!workspace) return false;
      const path = require("node:path");
      const dir = path.dirname(providerFile), name = path.basename(providerFile);
      if (!path.isAbsolute(providerFile) || name === "models.json") return false;
      const relative = path.relative(home, dir);
      const base = relative === ".." || relative.startsWith("../") ? path.parse(dir).root : home;
      const canWrite = () => {
        if (!workspace.current() || !focused()) return false;
        if (runningCline("linux")?.length !== 0) throw Error("cline-busy");
        return true;
      };
      if (!workspace.current() || !focused()) return false;
      const receipt = await issueNativeAgentPcModelGrant({authority:workspace.authority,pcServiceOrigin:options.pcServiceOrigin}, "cline");
      if (!receipt?.connection || !workspace.current() || !focused()) return false;
      if (alreadyOpen?.(receipt.connection)) return true;
      if (!canWrite()) return false;
      const result = await configureClineProfileFiles({...receipt.connection, now:new Date(), home:base,
        linuxParts:path.relative(base, dir).split("/").filter(Boolean), linuxProviderName:name,
        canWrite, finish:() => canWrite() && finish()});
      return result === "configured" && workspace.current() && focused();
    };
    module.linuxCliModel = async (id, frame) => {
      if (!["pi","oh-my-pi","opencode","gauntlet","microagent","tradingagents","decepticon","learnharness","genoffice","craft-anything","hermes","goose"].includes(id)) return;
      const session = linuxWorkspace(frame);
      if (!session) return;
      const {current, authority} = session;
      const receipt = await issueNativeAgentPcModelGrant({authority, pcServiceOrigin:options.pcServiceOrigin,
        onUnauthorized() {
          if (current() && authority.session) options.entry.verifySession?.(authority.session);
        }
      }, id);
      if (current()) return receipt?.connection;
    };`);
}

// Render launcher tasks with the same row, progress ring, and controls as native downloads.
function linuxRecentDownload({task, onView, inventory}) {
  const blocked = !!(task.canResume && inventory?.some(row => row.linuxAgent === task.linuxAgent && (row.opening || row.removing)));
  const view = onView && (() => onView(task.agentId));
  const done = task.phase === "ready" || task.phase === "failed";
  const stop = task.canCancel || task.phase === "cancelling";
  const leading = done ? Y.jsx(b, {completed:task.phase === "ready", fallback:task.label[0]}) :
    Y.jsx("span", {"data-linux-download-id":task.id, "data-linux-agent":task.linuxAgent,
      "data-linux-control":task.canResume ? "resume" : "pause",
      children:Y.jsx(ZC, {task, controller:{control(){}}, pending:blocked})});
  const action = stop ? Y.jsx("span", {"data-linux-agent":task.linuxAgent, "data-linux-download-id":task.id,
    children:Y.jsx(WC, {kind:"stop", label:Yi.text("cancel"), disabled:blocked || !task.canCancel})}) :
    Y.jsx(h, {type:"button", className:"recent-download-jump", "aria-label":Yi.text("view"), disabled:!view,
      onClick:view, children:Y.jsx(f, {"aria-hidden":true})});
  return Y.jsx(qC, {"data-native-agent-task":task.id, "data-phase":task.phase, highlighted:task.phase === "downloading",
    title:task.label, subtitle:Y.jsx("span", {role:"status", children:task.status}),
    onView:view, viewInTitle:stop, leading, action});
}

function restoreLinuxDownloads(saved, inventory, live) {
  return saved.flatMap(record => {
    if (live.some(task => task.linuxAgent === record.id)) return [];
    const row = inventory?.find(entry => entry.linuxAgent === record.id);
    if (!row?.installIdentity || row.installIdentity !== record.version) return [];
    return [{id:"restored:linux:" + record.id, linuxAgent:record.id, agentId:row.catalogId,
      label:row.label, phase:"ready", status:"Installed", unread:true, createdAt:record.createdAt}];
  });
}

function linuxDownloadHistory(saved, inventory, live, seen, open, deviceId) {
  const keep = saved.filter(record => !live.some(task => task.linuxAgent === record.id) &&
    (!inventory || inventory.some(row => row.linuxAgent === record.id && row.installIdentity === record.version)) &&
    !seen.has("native:restored:linux:" + record.id) && !(open && inventory));
  for (const task of live) {
    if (task.phase === "ready" && task.unread && task.deviceId === deviceId && task.installIdentity &&
        !open && !seen.has("native:" + task.id) && (!inventory || inventory.some(row =>
          row.linuxAgent === task.linuxAgent && row.installIdentity === task.installIdentity)))
      keep.push({id:task.linuxAgent, version:task.installIdentity, createdAt:task.createdAt});
  }
  return keep;
}

function adaptSidebar(source, catalog) {
  const icons = catalog.app.map(app => [app.app_id, catalogArtwork(app.small_icon) ?? catalogArtwork(app.icon)])
    .filter(([, icon]) => icon);
  const marker = '{entries:[...c??Jw,...l??Jw],inventory:f?`loading`:d?`ready`:`unavailable`}';
  const loading = "R=t===`loading`||t===`ready`&&!L&&!!i";
  const selected = 'Ht&&Vt.entries.some(e=>e.catalogId===Ht)?Ht:void 0';
  const artwork = "children:(0,Y.jsx)(tt,{reference:e.iconReference,alternate:e.alternateIconReference,port:F";
  const progress = "function zC(e,t,n=!0){let r=";
  const button = "function VC({task:e,pending:t,ready:n,size:r=32,showTooltip:i=!0,installingAsTransfer:a=!1,onCommand:o}){";
  const cancel = "k&&(0,Y.jsx)(WC,{label:jC.text(`cancelDownload`)";
  if (source.split(marker).length !== 2 || source.split(loading).length !== 2 || source.split(selected).length !== 2 || source.split(artwork).length !== 3 ||
      source.split(progress).length !== 2 || source.split(cancel).length !== 2 || source.split(button).length !== 2)
    throw Error("Unrecognized TiinyOS My Agents component");
  const recent = [
    ['function qw({entries:e,inventory:t=', 'function qw({entries:e,linuxInventoryFailed,inventory:t='],
    ['onBrowse:d,rowFocus:f}){let[p,m]', 'onBrowse:d,rowFocus:f}){const sidebarIcon=e=>e.linuxIcon??(!n||!e.iconReference?linuxSidebarIcons.get(e.catalogId):undefined);let[p,m]'],
    ['L&&t===`ready`&&!e.length&&d&&', 'L&&!R&&linuxInventoryFailed&&!e.length&&(0,Y.jsx)(`button`,{type:`button`,className:`workspace-nav-row my-agents-browse`,onClick:()=>window.dispatchEvent(new Event("tiiny-linux-inventory-changed")),children:Uw.text(`retry`)}),L&&t===`ready`&&!e.length&&d&&'],
    ['Uw=y({sidebar:`Sidebar`','Uw=y({retry:`Retry`,sidebar:`Sidebar`'],
    // Inventory and Get replies can arrive in either order.
    ['function g(e){u=e;let t=e.snapshot;', `function g(e){
      const feedback=e.feedback, snapshot=e.snapshot;
      if(feedback?.catalogId && snapshot && snapshot.inventoryStatus!=="denied"){
        const task=snapshot.tasks.find(task=>task.catalogId===feedback.catalogId);
        const getError=["download-failed","get-unconfirmed","catalog-unavailable","device-unavailable","offer-unavailable"].includes(feedback.kind);
        if(getError && task && !task.transferFailure &&
            (xC(task.phase) || ["installing","pausing","paused","resuming"].includes(task.phase) ||
             (task.phase==="downloading" && (task.controllable || task.percent>0 || task.downloadedBytes>0))))
          e={...e,feedback:void 0};
      }
      u=e;let t=e.snapshot;`],
    ['h()&&n===`get`?g({...u,feedback:{kind:`download-failed`}}):y()', 'h()&&n===`get`?g({...u,feedback:{kind:`get-unconfirmed`,catalogId:e}}):y()'],
    ['feedback:{kind:t.transferFailure,label:at(t.catalogId,t.label)}', 'feedback:{kind:t.transferFailure,catalogId:t.catalogId,label:at(t.catalogId,t.label),detail:linuxDownloadFailure(t)}'],
    ['r===`download-failed`&&t.label?h({message:zw.text(`downloadFailedForAgent`,{name:t.label})',
      'r===`download-failed`&&(t.detail||t.label)?h({message:t.detail?(t.label?t.label+": ":"")+t.detail:zw.text(`downloadFailedForAgent`,{name:t.label})'],
    ['kind:u.snapshot?.inventoryStatus===`denied`?`access-denied`:`download-failed`',
      'catalogId:e,kind:u.snapshot?.inventoryStatus===`denied`?`access-denied`:a.error===`unavailable`?`device-unavailable`:a.error===`service-unavailable`?`catalog-unavailable`:a.error===`not-found`?`offer-unavailable`:a.error===`outcome-unknown`?`get-unconfirmed`:`download-failed`'],
    ['"download-failed":`Download failed. Please try again.`',
      '"catalog-unavailable":`Couldn’t check the agent catalog. Try Get again.`,"device-unavailable":`Couldn’t check which agents are installed. Check your Tiiny connection and try Get again.`,"offer-unavailable":`The current catalog no longer offers this download.`,"get-unconfirmed":`Tiiny hasn’t confirmed this request. Check Recent downloads before trying again.`,"download-failed":`Download failed. Please try again.`'],
    ["native:Cw(i.native)", "native:Cw(i.native),linux:Cw(i.linux)"],
    ["native:t.native.slice(0,mw)", "native:t.native.slice(0,mw),linux:t.linux?.slice(0,mw)"],
    ["pe=[...le,...de]", 'linuxTransfers=useLinuxDownloads(J),linuxDownloads=J.useMemo(()=>linuxTransfers.filter(task=>!task.deviceId||task.deviceId===_?.deviceId),[linuxTransfers,_?.deviceId]),linuxInventory=useLinuxInventory(J),linuxSaved=_?.active?j.linux??[]:[],pe=[...le,...de,...linuxDownloads,...restoreLinuxDownloads(linuxSaved,linuxInventory,linuxDownloads)]'],
    ["native:ue===_.scope?", "linux:linuxDownloadHistory(linuxSaved,linuxInventory,linuxDownloads,Ae,O,_.deviceId),native:ue===_.scope?"],
    ['if(O&&se&&ce)for(let e of se.tasks)', 'if(O)for(const task of linuxDownloads)if(task.unread)window.tiinyLinuxDownloadRead(task.linuxAgent,task.id);if(O&&se&&ce)for(let e of se.tasks)'],
    ['ce.markRead(e.id)},[O,se,ce]', 'ce.markRead(e.id)},[O,se,ce,linuxDownloads]'],
    ["...pe.flatMap(e=>{let t=G.get(e.agentId)", "...pe.flatMap(e=>{if(e.linuxAgent)return [];let t=G.get(e.agentId)"],
    ["!pe.some(t=>t.agentId===e.id)", "!pe.some(t=>!t.linuxAgent&&t.agentId===e.id)"],
    ["if(r.kind===`native`)return", 'if(r.kind===`native`&&r.task.linuxAgent)return Y.jsx(linuxRecentDownload,{task:r.task,onView:l,inventory:linuxInventory},"linux:"+r.id);if(r.kind===`native`)return'],
  ];
  for (const [before, after] of recent) {
    if (source.split(before).length !== 2) throw Error("Unrecognized TiinyOS recent downloads panel");
    source = source.replace(before, after);
  }
  return source.replace(marker, 'useLinuxSidebar([...c??Jw,...l??Jw],f?`loading`:d?`ready`:`unavailable`,e)')
    .replace(progress, 'function zC(e,t,n=!0){const message=linuxDownloadFailure(e,t)??linuxDownloadStatus(e,t);if(message)return message;let r=')
    .replace(button, button + 'const message=linuxDownloadStatus(e,t);if(message)return (0,Y.jsx)("span",{className:"web-agent-download-button",role:"status","aria-label":message,children:(0,Y.jsx)(linuxRequestSpinner,{size:r*.55,thickness:1.5})});')
    .replace(cancel, 'linuxDownloadStatus(k,o)&&(0,Y.jsx)("span",{"aria-hidden":true,children:linuxDownloadStatus(k,o)}),!o&&e?.phase==="failed"&&e.transferFailure==="download-failed"&&(0,Y.jsx)("span",{role:"status",children:linuxDownloadFailure(e,o)??zw.text("download-failed")}),'+ cancel)
    .replace(selected, 'Ht?Vt.entries.find(e=>e.catalogId===Ht||e.linuxAgent&&linuxAdapterId(e.catalogId)===linuxAdapterId(Ht))?.catalogId:void 0')
    .replace(loading, "R=t===`loading`&&(!e.length||!L)||t===`ready`&&!L&&!!i")
    .replaceAll(artwork, "children:sidebarIcon(e)?(0,Y.jsx)('img',{src:sidebarIcon(e),width:24,height:24,alt:''}):(0,Y.jsx)(tt,{reference:e.iconReference,alternate:e.alternateIconReference,port:F") +
    "\nconst linuxSidebarIcons=new Map(" + JSON.stringify(icons) + ");" +
    "\nconst linuxRequestSpinner=a;\n" + linuxAdapterId.toString() + "\n" + useLinuxDownloads.toString() + "\n" + useLinuxInventory.toString() + "\n" + useLinuxSidebar.toString() + "\n" + linuxDownloadStatus.toString() + "\n" + linuxDownloadFailure.toString() + "\n" + linuxRecentDownload.toString() + "\n" + restoreLinuxDownloads.toString() + "\n" + linuxDownloadHistory.toString();
}

module.exports = {adaptStoreArtwork, bundledDashboardIcon, bundledAssetPath, createLinuxDownloads, matchesLinuxOffer, readLinuxInventory, linuxCatalogId, linuxInstalled, findStoreCard, mergeLinuxAgents, agents, isTerminalAgent, adaptStore, adaptSidebar, adaptSidebarPreferences, adaptCliModel, adaptCatalogDisplay, adaptCatalogController, adaptWebDownloads, adaptStoreGateway, adaptStorePreload, prepareStorePreload, linuxStalePull, getReleases, trackLinuxDownload, superviseLinuxDownload};
